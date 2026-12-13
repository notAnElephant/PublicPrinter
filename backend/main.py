import asyncio
import io
import logging
import os
from collections import deque
from contextlib import asynccontextmanager
from hmac import compare_digest
from math import ceil
from pathlib import Path
from re import fullmatch
from time import monotonic
from typing import Annotated
from uuid import UUID, uuid4
import PIL.Image
from fastapi import Depends, FastAPI, UploadFile, File, Form, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from starlette.types import ASGIApp, Receive, Scope, Send
from printer_driver import ThermalPrinter

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Queue for print jobs
print_queue = asyncio.Queue(maxsize=20)
pending_jobs = {}
print_ready = asyncio.Event()
job_statuses = {}
finished_jobs = deque()
finished_job_limit = 100

# Printer instance
printer = ThermalPrinter(name=os.getenv("PRINT_PRINTER_NAME", "MX10"), debug=True)
dry_run = os.getenv("PRINT_DRY_RUN") == "1"
approval_required = os.getenv("PRINT_REQUIRE_APPROVAL") == "1"
owner_token = os.getenv("PRINT_OWNER_TOKEN", "")
printing_paused = approval_required
last_printer_result = None

MAX_TEXT_LENGTH = 1000
MAX_TEXT_LINES = 20
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 4_000_000
MAX_PRINTED_IMAGE_HEIGHT = 1200
MIN_TEXT_PRINT_AND_FEED_LINES = 220
SUBMISSION_LIMIT = 6
SUBMISSION_WINDOW_SECONDS = 60
BODY_LIMITS = {"/print/text": 16 * 1024, "/print/image": MAX_UPLOAD_BYTES + 16 * 1024}
owner_bearer = HTTPBearer(auto_error=False)
owner_page = Path(__file__).with_name("moderation.html")


class PrintSubmissionLimits:
    def __init__(self, app: ASGIApp):
        self.app = app
        self.submissions: deque[float] = deque()

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        root_path = scope.get("root_path", "").rstrip("/")
        path = scope["path"]
        if root_path and path.startswith(root_path + "/"):
            path = path[len(root_path):]
        limit = BODY_LIMITS.get(path)
        if limit is None:
            await self.app(scope, receive, send)
            return
        if printing_paused:
            response = JSONResponse({"detail": "Printing is paused."}, status_code=503)
            await response(scope, receive, send)
            return

        now = monotonic()
        while self.submissions and now - self.submissions[0] >= SUBMISSION_WINDOW_SECONDS:
            self.submissions.popleft()
        if len(self.submissions) >= SUBMISSION_LIMIT:
            retry_after = ceil(SUBMISSION_WINDOW_SECONDS - (now - self.submissions[0]))
            response = JSONResponse(
                {"detail": "Too many print submissions. Try again shortly."},
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )
            await response(scope, receive, send)
            return
        self.submissions.append(now)

        # Bound the actual body before FastAPI parses JSON or multipart data.
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > limit:
                response = JSONResponse({"detail": "Print submission is too large."}, status_code=413)
                await response(scope, receive, send)
                return
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        buffered_body = bytes(body)
        body.clear()

        async def receive_body():
            nonlocal buffered_body
            if buffered_body is None:
                return await receive()
            message = {"type": "http.request", "body": buffered_body}
            buffered_body = None
            return message

        await self.app(scope, receive_body, send)


def ensure_can_submit():
    if printing_paused:
        raise HTTPException(status_code=503, detail="Printing is paused.")
    if print_queue.qsize() + len(pending_jobs) >= print_queue.maxsize:
        raise HTTPException(status_code=503, detail="Queue is full, please try again later.")


def enqueue_print(job_id, job):
    try:
        print_queue.put_nowait((job_id, job))
    except asyncio.QueueFull as exc:
        raise HTTPException(
            status_code=503, detail="Queue is full, please try again later."
        ) from exc
    job_statuses[job_id] = "queued"
    if not printing_paused:
        print_ready.set()
    return {"job_id": job_id, "status": "queued", "queue_position": print_queue.qsize()}


def submit_print(job):
    ensure_can_submit()
    job_id = uuid4()
    if approval_required:
        pending_jobs[job_id] = job
        job_statuses[job_id] = "pending_approval"
        return {"job_id": job_id, "status": "pending_approval", "message": "Waiting for owner approval"}

    return {**enqueue_print(job_id, job), "message": f"{job['type'].capitalize()} added to print queue"}


def finish_job(job_id, status):
    job_statuses[job_id] = status
    finished_jobs.append(job_id)
    if len(finished_jobs) > finished_job_limit:
        del job_statuses[finished_jobs.popleft()]

async def process_print_queue():
    """Background task to process print jobs one by one."""
    global last_printer_result
    logger.info("Printer worker started.")
    if dry_run:
        logger.info("Dry run enabled. Print jobs will be rendered without Bluetooth.")
    while True:
        try:
            # Wait for a job and for printing to be enabled.
            await print_ready.wait()
            job_id, job = print_queue.get_nowait()
            if print_queue.empty():
                print_ready.clear()
            logger.info(f"Processing job. Queue size: {print_queue.qsize()}")
            
            try:
                job_type = job["type"]
                printer.contrast = job["contrast"]
                
                print_data = printer.request_status()
                
                image = job["content"]
                feed_lines = printer.feed_lines
                if job_type == "text":
                    image = printer.render_text_to_image(image)
                    _, printed_height = printer.printed_image_size(image)
                    feed_lines = max(feed_lines, MIN_TEXT_PRINT_AND_FEED_LINES - printed_height)
                print_data += printer.render_image(image)
                print_data += printer.blank_paper(feed_lines)
                if dry_run:
                    logger.info("Dry run: rendered %s job (%d bytes).", job_type, len(print_data))
                    finish_job(job_id, "rendered")
                else:
                    job_statuses[job_id] = "sending"
                    try:
                        await printer.print_data(print_data)
                    except Exception:
                        last_printer_result = "failed"
                        raise
                    last_printer_result = "sent"
                    finish_job(job_id, "sent")
                    logger.info("Print data sent to the printer.")
            except asyncio.CancelledError:
                finish_job(job_id, "failed")
                raise
            except Exception:
                finish_job(job_id, "failed")
                logger.exception("Error processing print job %s", job_id)
            finally:
                print_queue.task_done()
                
            # thorough disconnect/cleanup sleep
            if not dry_run:
                await asyncio.sleep(2)
            
        except asyncio.CancelledError:
            logger.info("Printer worker cancelled.")
            break
        except Exception as e:
            logger.error(f"Critical worker error: {e}")
            await asyncio.sleep(5)  # Backoff on critical failure

@asynccontextmanager
async def lifespan(app: FastAPI):
    if (approval_required or owner_token) and not fullmatch(r"[A-Za-z0-9_-]{32,}", owner_token):
        raise RuntimeError("Set PRINT_OWNER_TOKEN to a URL-safe token of at least 32 characters.")
    # Startup: Start the worker
    worker_task = asyncio.create_task(process_print_queue())
    try:
        yield
    finally:
        # Shutdown: Cancel the worker
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass

app = FastAPI(lifespan=lifespan)
app.add_middleware(PrintSubmissionLimits)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class TextPrintRequest(BaseModel):
    text: str = Field(max_length=MAX_TEXT_LENGTH)
    contrast: int = Field(default=1, ge=0, le=2)

@app.post("/print/text")
async def print_text(request: TextPrintRequest):
    if not request.text.strip():
        raise HTTPException(status_code=422, detail="Enter text to print.")
    if request.text.count("\n") >= MAX_TEXT_LINES:
        raise HTTPException(status_code=422, detail=f"Text can have at most {MAX_TEXT_LINES} lines.")
    return submit_print({
        "type": "text",
        "content": request.text,
        "contrast": request.contrast
    })

@app.post("/print/image")
async def print_image(
        file: UploadFile = File(...),
        contrast: Annotated[int, Form(ge=0, le=2)] = 1,
):
    ensure_can_submit()

    contents = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(contents) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Image uploads can be at most 5 MiB.")
    try:
        with PIL.Image.open(io.BytesIO(contents)) as uploaded_image:
            if uploaded_image.width * uploaded_image.height > MAX_IMAGE_PIXELS:
                raise HTTPException(status_code=413, detail="Images can have at most 4 million pixels.")
            _, print_height = printer.printed_image_size(uploaded_image)
            if print_height > MAX_PRINTED_IMAGE_HEIGHT:
                raise HTTPException(status_code=413, detail="This image would print too tall.")
            uploaded_image.verify()
        with PIL.Image.open(io.BytesIO(contents)) as uploaded_image:
            # Keep only the print-sized image while the job waits for review.
            image = printer.resize_for_print(uploaded_image).convert("RGB")
    except PIL.Image.DecompressionBombError as exc:
        raise HTTPException(status_code=413, detail="Images can have at most 4 million pixels.") from exc
    except (OSError, ValueError, SyntaxError) as exc:
        raise HTTPException(status_code=400, detail="Invalid image file") from exc

    return submit_print({
        "type": "image",
        "content": image,
        "contrast": contrast
    })


async def require_owner(
    response: Response,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(owner_bearer)],
):
    if not owner_token:
        raise HTTPException(status_code=404, detail="Owner controls are disabled.")
    if not credentials or not compare_digest(credentials.credentials.encode(), owner_token.encode()):
        raise HTTPException(
            status_code=401,
            detail="Enter a valid owner token.",
            headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
        )
    response.headers["Cache-Control"] = "no-store"


@app.get("/owner", include_in_schema=False)
async def show_owner_page():
    if not owner_token:
        raise HTTPException(status_code=404, detail="Owner controls are disabled.")
    return FileResponse(owner_page, media_type="text/html", headers={
        "Cache-Control": "no-store",
        "Content-Security-Policy": (
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "img-src blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        ),
    })


@app.get("/owner/jobs", dependencies=[Depends(require_owner)])
async def list_pending_jobs():
    jobs = []
    for job_id, job in pending_jobs.items():
        item = {"job_id": job_id, "type": job["type"], "contrast": job["contrast"]}
        if job["type"] == "text":
            item["text"] = job["content"]
        jobs.append(item)
    return {"paused": printing_paused, "approval_required": approval_required, "jobs": jobs}


def get_pending_job(job_id):
    job = pending_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job is no longer waiting for approval.")
    return job


@app.get("/owner/jobs/{job_id}/image", dependencies=[Depends(require_owner)])
async def preview_pending_image(job_id: UUID):
    job = get_pending_job(job_id)
    if job["type"] != "image":
        raise HTTPException(status_code=404, detail="This job is not an image.")
    with io.BytesIO() as preview:
        job["content"].save(preview, format="PNG")
        return Response(preview.getvalue(), media_type="image/png", headers={"Cache-Control": "no-store"})


@app.post("/owner/jobs/{job_id}/approve", dependencies=[Depends(require_owner)])
async def approve_print(job_id: UUID):
    job = get_pending_job(job_id)
    response = enqueue_print(job_id, job)
    del pending_jobs[job_id]
    return response


@app.post("/owner/jobs/{job_id}/reject", dependencies=[Depends(require_owner)])
async def reject_print(job_id: UUID):
    get_pending_job(job_id)
    del pending_jobs[job_id]
    finish_job(job_id, "rejected")
    return {"job_id": job_id, "status": "rejected"}


@app.post("/owner/pause", dependencies=[Depends(require_owner)])
async def pause_printing():
    global printing_paused
    printing_paused = True
    print_ready.clear()
    return {"paused": printing_paused}


@app.post("/owner/resume", dependencies=[Depends(require_owner)])
async def resume_printing():
    global printing_paused
    printing_paused = False
    if not print_queue.empty():
        print_ready.set()
    return {"paused": printing_paused}


@app.get("/print/jobs/{job_id}")
async def get_print_job(job_id: UUID, response: Response):
    status = job_statuses.get(job_id)
    if status is None:
        raise HTTPException(status_code=404, detail="Print job not found")
    response.headers["Cache-Control"] = "no-store"
    return {"job_id": job_id, "status": status}

@app.get("/status")
async def get_status():
    return {
        "status": "online",
        "dry_run": dry_run,
        "paused": printing_paused,
        "approval_required": approval_required,
        "last_printer_result": last_printer_result,
        "queue_size": print_queue.qsize(),
        "printer_name": printer.name
    }

def run():
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)


if __name__ == "__main__":
    run()
