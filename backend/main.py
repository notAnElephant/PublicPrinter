import asyncio
import io
import logging
import os
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from math import ceil
from time import monotonic
from typing import Annotated
from uuid import UUID, uuid4
import PIL.Image
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.types import ASGIApp, Receive, Scope, Send
from printer_driver import ThermalPrinter

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Queue for print jobs
print_queue = asyncio.Queue(maxsize=20)
job_statuses = {}
finished_jobs = deque()
finished_job_limit = 100

# Printer instance
printer = ThermalPrinter(name=os.getenv("PRINT_PRINTER_NAME", "MX10"), debug=True)
dry_run = os.getenv("PRINT_DRY_RUN") == "1"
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


class PrintSubmissionLimits:
    def __init__(self, app: ASGIApp):
        self.app = app
        self.submissions: OrderedDict[str, deque[float]] = OrderedDict()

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
        now = monotonic()
        cutoff = now - SUBMISSION_WINDOW_SECONDS
        while self.submissions and next(iter(self.submissions.values()))[-1] <= cutoff:
            self.submissions.popitem(last=False)

        # Use the server-resolved address for anonymous visitors.
        client = scope.get("client")
        host = client[0] if client else ""
        attempts = self.submissions.setdefault(host, deque())
        while attempts and attempts[0] <= cutoff:
            attempts.popleft()
        if len(attempts) >= SUBMISSION_LIMIT:
            retry_after = ceil(attempts[0] - cutoff)
            response = JSONResponse(
                {"detail": "Too many print submissions. Try again shortly."},
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )
            await response(scope, receive, send)
            return
        attempts.append(now)
        self.submissions.move_to_end(host)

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


def enqueue_print(job):
    job_id = uuid4()
    try:
        print_queue.put_nowait((job_id, job))
    except asyncio.QueueFull as exc:
        raise HTTPException(
            status_code=503, detail="Queue is full, please try again later."
        ) from exc
    job_statuses[job_id] = "queued"
    return {
        "job_id": job_id,
        "status": "queued",
        "queue_position": print_queue.qsize(),
        "message": f"{job['type'].capitalize()} added to print queue",
    }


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
            # Wait for a job.
            job_id, job = await print_queue.get()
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
    return enqueue_print({
        "type": "text",
        "content": request.text,
        "contrast": request.contrast
    })

@app.post("/print/image")
async def print_image(
        file: UploadFile = File(...),
        contrast: Annotated[int, Form(ge=0, le=2)] = 1,
):
    if print_queue.full():
        raise HTTPException(status_code=503, detail="Queue is full, please try again later.")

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
            # Keep only the print-sized image in the queue.
            image = printer.resize_for_print(uploaded_image).convert("RGB")
    except PIL.Image.DecompressionBombError as exc:
        raise HTTPException(status_code=413, detail="Images can have at most 4 million pixels.") from exc
    except (OSError, ValueError, SyntaxError) as exc:
        raise HTTPException(status_code=400, detail="Invalid image file") from exc

    return enqueue_print({
        "type": "image",
        "content": image,
        "contrast": contrast
    })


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
        "last_printer_result": last_printer_result,
        "queue_size": print_queue.qsize(),
        "printer_name": printer.name
    }

def run():
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)


if __name__ == "__main__":
    run()
