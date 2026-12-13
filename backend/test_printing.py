import asyncio
import io
import json
from collections import deque
from contextlib import ExitStack
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from PIL import Image

import main


class PrintingTest(IsolatedAsyncioTestCase):
    def setUp(self):
        patches = self.enterContext(ExitStack())
        patches.enter_context(patch.object(main.app, "middleware_stack", None))
        patches.enter_context(patch.multiple(
            main,
            print_queue=asyncio.Queue(maxsize=2),
            job_statuses={},
            finished_jobs=deque(),
            dry_run=True,
            last_printer_result=None,
        ))

    async def request(self, path, method="GET", body=b"", content_type=None, client=("192.0.2.1", 40000)):
        headers = []
        if content_type:
            headers.append((b"content-type", content_type.encode()))
        messages = []

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            messages.append(message)

        await main.app({
            "type": "http", "http_version": "1.1", "method": method,
            "path": path, "headers": headers, "query_string": b"", "scheme": "http", "client": client,
        }, receive, send)
        return messages[0]["status"], dict(messages[0]["headers"]), messages[1]["body"]

    async def submit_text(self, text, **request_options):
        body = json.dumps({"text": text}).encode()
        return await self.request("/print/text", "POST", body, "application/json", **request_options)

    async def submit_image(self, size=(32, 32), **request_options):
        with io.BytesIO() as image:
            Image.new("RGB", size).save(image, format="PNG")
            upload = image.getvalue()
        body = (
            b'--test\r\nContent-Disposition: form-data; name="file"; filename="cat.png"\r\n'
            b'Content-Type: image/png\r\n\r\n' + upload + b'\r\n--test--\r\n'
        )
        return await self.request("/print/image", "POST", body, "multipart/form-data; boundary=test", **request_options)

    async def job_status(self, job_id):
        code, _, body = await self.request(f"/print/jobs/{job_id}")
        self.assertEqual(code, 200)
        return json.loads(body)

    async def test_submissions_queue_immediately_and_respect_length_limits(self):
        async with main.app.router.lifespan_context(main.app):
            self.assertEqual((await self.request("/owner"))[0], 404)
            for response in (await self.submit_text("Public print"), await self.submit_image()):
                code, _, body = response
                self.assertEqual(code, 200)
                job = json.loads(body)
                self.assertEqual(job["status"], "queued")
                await asyncio.wait_for(main.print_queue.join(), timeout=1)
                self.assertEqual((await self.job_status(job["job_id"]))["status"], "rendered")
            self.assertEqual((await self.submit_text("x" * (main.MAX_TEXT_LENGTH + 1)))[0], 422)
            self.assertEqual((await self.submit_text("x\n" * main.MAX_TEXT_LINES))[0], 422)
            self.assertEqual((await self.submit_image((384, main.MAX_PRINTED_IMAGE_HEIGHT + 1)))[0], 413)

    async def test_rate_limit_per_address_across_text_and_images(self):
        with patch.object(main, "monotonic", return_value=1000) as clock:
            async with main.app.router.lifespan_context(main.app):
                self.assertEqual((await self.submit_text("First print"))[0], 200)
                await asyncio.wait_for(main.print_queue.join(), timeout=1)

                clock.return_value += 10
                for _ in range(main.SUBMISSION_LIMIT - 1):
                    self.assertEqual((await self.submit_text("Repeat print"))[0], 200)
                    await asyncio.wait_for(main.print_queue.join(), timeout=1)

                code, headers, _ = await self.submit_image(client=("192.0.2.1", 50000))
                self.assertEqual(code, 429)
                self.assertEqual(headers[b"retry-after"], b"50")
                self.assertEqual((await self.submit_image(client=("192.0.2.2", 40000)))[0], 200)
                await asyncio.wait_for(main.print_queue.join(), timeout=1)

                clock.return_value += 50
                self.assertEqual((await self.submit_image())[0], 200)
                code, headers, _ = await self.submit_text("Still limited")
                self.assertEqual(code, 429)
                self.assertEqual(headers[b"retry-after"], b"10")
                await asyncio.wait_for(main.print_queue.join(), timeout=1)

    async def test_printer_failure_is_reported(self):
        transfer = AsyncMock(side_effect=RuntimeError("Simulated Bluetooth disconnect"))
        with patch.object(main, "dry_run", False), patch.object(main.printer, "print_data", transfer):
            async with main.app.router.lifespan_context(main.app):
                code, _, body = await self.submit_text("Example print")
                job = json.loads(body)
                self.assertEqual(code, 200)
                self.assertEqual(job["status"], "queued")
                await asyncio.wait_for(main.print_queue.join(), timeout=1)
                self.assertEqual((await self.job_status(job["job_id"]))["status"], "failed")
                self.assertEqual(main.last_printer_result, "failed")
                transfer.assert_awaited_once()
