import asyncio
import io
import json
from collections import deque
from contextlib import ExitStack
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from PIL import Image

import main


class ModerationTest(IsolatedAsyncioTestCase):
    token = "test-token-for-local-moderation-only"

    def setUp(self):
        patches = self.enterContext(ExitStack())
        patches.enter_context(patch.object(main.app, "middleware_stack", None))
        patches.enter_context(patch.multiple(
            main,
            print_queue=asyncio.Queue(maxsize=2),
            pending_jobs={},
            print_ready=asyncio.Event(),
            job_statuses={},
            finished_jobs=deque(),
            approval_required=True,
            printing_paused=True,
            dry_run=True,
            owner_token=self.token,
            last_printer_result=None,
        ))

    async def request(self, path, method="GET", body=b"", content_type=None, token=None):
        headers = []
        if content_type:
            headers.append((b"content-type", content_type.encode()))
        if token:
            headers.append((b"authorization", f"Bearer {token}".encode()))
        messages = []

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            messages.append(message)

        await main.app({
            "type": "http", "http_version": "1.1", "method": method,
            "path": path, "headers": headers, "query_string": b"", "scheme": "http",
        }, receive, send)
        return messages[0]["status"], dict(messages[0]["headers"]), messages[1]["body"]

    async def owner(self, path, method="GET"):
        return await self.request(f"/owner{path}", method, token=self.token)

    async def submit_text(self, text):
        body = json.dumps({"text": text}).encode()
        return await self.request("/print/text", "POST", body, "application/json")

    async def submit_image(self):
        with io.BytesIO() as image:
            Image.new("RGB", (32, 32)).save(image, format="PNG")
            upload = image.getvalue()
        body = (
            b'--test\r\nContent-Disposition: form-data; name="file"; filename="cat.png"\r\n'
            b'Content-Type: image/png\r\n\r\n' + upload + b'\r\n--test--\r\n'
        )
        return await self.request("/print/image", "POST", body, "multipart/form-data; boundary=test")

    async def job_status(self, job_id):
        code, _, body = await self.request(f"/print/jobs/{job_id}")
        self.assertEqual(code, 200)
        return json.loads(body)

    async def test_public_pause_approval_and_rejection(self):
        async with main.app.router.lifespan_context(main.app):
            code, headers, body = await self.request("/owner")
            self.assertEqual(code, 200)
            self.assertIn(b"Owner token", body)
            self.assertEqual(headers[b"cache-control"], b"no-store")
            self.assertEqual((await self.submit_text("Public print"))[0], 503)
            self.assertEqual((await self.request("/owner/resume", "POST", token="wrong"))[0], 401)
            self.assertEqual((await self.owner("/resume", "POST"))[0], 200)

            _, _, text_body = await self.submit_text("Public print")
            _, _, image_body = await self.submit_image()
            text_id = json.loads(text_body)["job_id"]
            image_id = json.loads(image_body)["job_id"]
            self.assertEqual(await self.job_status(text_id), {"job_id": text_id, "status": "pending_approval"})
            self.assertTrue(main.print_queue.empty())
            self.assertEqual((await self.submit_text("Queue is full"))[0], 503)

            self.assertEqual((await self.request("/owner/jobs"))[0], 401)
            self.assertEqual((await self.request(f"/owner/jobs/{image_id}/image"))[0], 401)
            self.assertEqual((await self.request(f"/owner/jobs/{text_id}/approve", "POST"))[0], 401)
            _, headers, body = await self.owner("/jobs")
            self.assertEqual(headers[b"cache-control"], b"no-store")
            self.assertEqual(json.loads(body)["jobs"][0]["text"], "Public print")
            code, headers, preview = await self.owner(f"/jobs/{image_id}/image")
            self.assertEqual(code, 200)
            self.assertEqual(headers[b"content-type"], b"image/png")
            self.assertTrue(preview.startswith(b"\x89PNG"))

            self.assertEqual((await self.owner("/pause", "POST"))[0], 200)
            self.assertEqual((await self.owner(f"/jobs/{text_id}/approve", "POST"))[0], 200)
            self.assertEqual((await self.owner(f"/jobs/{text_id}/approve", "POST"))[0], 404)
            self.assertEqual((await self.owner(f"/jobs/{image_id}/reject", "POST"))[0], 200)
            self.assertEqual((await self.owner(f"/jobs/{image_id}/image"))[0], 404)
            self.assertEqual((await self.job_status(image_id))["status"], "rejected")
            await asyncio.sleep(0)
            self.assertEqual((await self.job_status(text_id))["status"], "queued")

            self.assertEqual((await self.owner("/resume", "POST"))[0], 200)
            await asyncio.wait_for(main.print_queue.join(), timeout=1)
            self.assertEqual((await self.job_status(text_id))["status"], "rendered")
            _, _, body = await self.submit_image()
            approved_image_id = json.loads(body)["job_id"]
            self.assertEqual((await self.owner(f"/jobs/{approved_image_id}/approve", "POST"))[0], 200)
            await asyncio.wait_for(main.print_queue.join(), timeout=1)
            self.assertEqual((await self.job_status(approved_image_id))["status"], "rendered")

    async def test_public_mode_without_owner_token_refuses_startup(self):
        with patch.object(main, "owner_token", ""):
            with self.assertRaisesRegex(RuntimeError, "PRINT_OWNER_TOKEN"):
                async with main.app.router.lifespan_context(main.app):
                    self.fail("Public mode started without owner authentication")

    async def test_private_mode_queues_directly_and_records_printer_failure(self):
        transfer = AsyncMock(side_effect=RuntimeError("Simulated Bluetooth disconnect"))
        with patch.multiple(main, approval_required=False, printing_paused=False, dry_run=False, owner_token=""):
            with patch.object(main.printer, "print_data", transfer):
                async with main.app.router.lifespan_context(main.app):
                    self.assertEqual((await self.request("/owner/jobs"))[0], 404)
                    code, _, body = await self.submit_text("Private print")
                    job = json.loads(body)
                    self.assertEqual(code, 200)
                    self.assertEqual(job["status"], "queued")
                    await asyncio.wait_for(main.print_queue.join(), timeout=1)
                    self.assertEqual((await self.job_status(job["job_id"]))["status"], "failed")
                    self.assertEqual(main.last_printer_result, "failed")
                    transfer.assert_awaited_once()
