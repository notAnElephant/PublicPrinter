import asyncio
import io
import logging
import PIL.Image
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from contextlib import asynccontextmanager
from printer_driver import ThermalPrinter

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Queue for print jobs
print_queue = asyncio.Queue()

# Printer instance
printer = ThermalPrinter(name="MX10", debug=True)

async def process_print_queue():
    """Background task to process print jobs one by one."""
    logger.info("Printer worker started.")
    while True:
        try:
            # Wait for a job
            job = await print_queue.get()
            logger.info(f"Processing job. Queue size: {print_queue.qsize()}")
            
            job_type = job.get("type")
            name = job.get("name", "MX10")
            contrast = job.get("contrast", 1)

            try:
                printer.name = name
                printer.contrast = contrast
                
                print_data = printer.request_status()
                
                if job_type == "text":
                    image = printer.render_text_to_image(job["content"])
                    print_data += printer.render_image(image)
                elif job_type == "image":
                    image = job["content"]
                    print_data += printer.render_image(image)
                
                print_data += printer.blank_paper(printer.feed_lines)
                await printer.print_data(print_data)
                logger.info("Job printed successfully.")
            except Exception as e:
                logger.error(f"Error printing job: {e}")
            finally:
                print_queue.task_done()
                
            # thorough disconnect/cleanup sleep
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
    if print_queue.qsize() > 20:
        raise HTTPException(status_code=503, detail="Queue is full, please try again later.")
        
    await print_queue.put({
        "type": "text",
        "content": request.text,
        "name": request.name,
        "contrast": request.contrast
    })
    return {
        "status": "queued", 
        "message": "Text added to print queue", 
        "queue_position": print_queue.qsize()
    }

@app.post("/print/image")
async def print_image(
        file: UploadFile = File(...),
        name: str = Form("MX10"),
        contrast: int = Form(1)
):
    if print_queue.qsize() > 20:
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

    await print_queue.put({
        "type": "image",
        "content": image,
        "name": name,
        "contrast": contrast
    })
    return {
        "status": "queued", 
        "message": "Image added to print queue", 
        "queue_position": print_queue.qsize()
    }

@app.get("/status")
async def get_status():
    return {
        "status": "online",
        "queue_size": print_queue.qsize(),
        "printer_name": printer.name
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)