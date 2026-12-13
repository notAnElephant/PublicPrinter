import asyncio
import io
import logging
import os
from collections import deque
from uuid import UUID, uuid4
import PIL.Image
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from contextlib import asynccontextmanager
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
printer = ThermalPrinter(name="MX10", debug=True)
dry_run = os.getenv("PRINT_DRY_RUN") == "1"
last_printer_result = None


def enqueue_print(job):
    job_id = uuid4()
    try:
        print_queue.put_nowait((job_id, job))
    except asyncio.QueueFull as exc:
        raise HTTPException(
            status_code=503, detail="Queue is full, please try again later."
        ) from exc
    job_statuses[job_id] = "queued"
    return {"job_id": job_id, "status": "queued", "queue_position": print_queue.qsize()}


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
            # Wait for a job
            job_id, job = await print_queue.get()
            logger.info(f"Processing job. Queue size: {print_queue.qsize()}")
            
            try:
                job_type = job["type"]
                printer.name = job["name"]
                printer.contrast = job["contrast"]
                
                print_data = printer.request_status()
                
                if job_type == "text":
                    image = printer.render_text_to_image(job["content"])
                    print_data += printer.render_image(image)
                elif job_type == "image":
                    image = job["content"]
                    print_data += printer.render_image(image)
                
                print_data += printer.blank_paper(printer.feed_lines)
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
    yield
    # Shutdown: Cancel the worker
    worker_task.cancel()
    try:
        await worker_task
    except asyncio.CancelledError:
        pass

app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class TextPrintRequest(BaseModel):
    text: str
    name: str = "MX10"
    contrast: int = 1

@app.post("/print/text")
async def print_text(request: TextPrintRequest):
    response = enqueue_print({
        "type": "text",
        "content": request.text,
        "name": request.name,
        "contrast": request.contrast
    })
    return {**response, "message": "Text added to print queue"}

@app.post("/print/image")
async def print_image(
        file: UploadFile = File(...),
        name: str = Form("MX10"),
        contrast: int = Form(1)
):
    if print_queue.full():
        raise HTTPException(status_code=503, detail="Queue is full, please try again later.")

    contents = await file.read()
    try:
        image = PIL.Image.open(io.BytesIO(contents))
        # Verify it's an image before queueing
        image.verify() 
        # Re-open because verify() can close the file pointer
        image = PIL.Image.open(io.BytesIO(contents))
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid image file")

    response = enqueue_print({
        "type": "image",
        "content": image,
        "name": name,
        "contrast": contrast
    })
    return {**response, "message": "Image added to print queue"}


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
