import asyncio
import io

import PIL.Image
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from printer_driver import ThermalPrinter

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

printer = ThermalPrinter(name="MX10", debug=True)
print_lock = asyncio.Lock()


class TextPrintRequest(BaseModel):
    text: str
    name: str = "MX10"
    contrast: int = 1


@app.post("/print/text")
async def print_text(request: TextPrintRequest):
    async with print_lock:
        try:
            printer.name = request.name
            printer.contrast = request.contrast
            image = printer.render_text_to_image(request.text)
            print_data = printer.request_status()
            print_data += printer.render_image(image)
            print_data += printer.blank_paper(printer.feed_lines)
            await printer.print_data(print_data)
            return {"status": "success", "message": "Text sent to printer"}
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))


@app.post("/print/image")
async def print_image(
        file: UploadFile = File(...),
        name: str = Form("MX10"),
        contrast: int = Form(1)
):
    async with print_lock:
        try:
            printer.name = name
            printer.contrast = contrast

            contents = await file.read()
            image = PIL.Image.open(io.BytesIO(contents))

            print_data = printer.request_status()
            print_data += printer.render_image(image)
            print_data += printer.blank_paper(printer.feed_lines)
            await printer.print_data(print_data)
            return {"status": "success", "message": "Image sent to printer"}
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))


@app.get("/status")
async def get_status():
    return {
        "status": "online",
        "busy": print_lock.locked(),
        "printer_name": printer.name
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
