# Raspberry Pi Setup Guide (Backend & Streaming)

This guide covers the installation and configuration of the thermal printer backend and the live camera stream on a Raspberry Pi 3B.

## 1. System Prerequisites

Update your system and install necessary system dependencies:

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3-pip python3-venv ffmpeg git
```

## 2. Backend API Setup

### Environment Setup
The examples use the Pi account `oliver` and deploy the backend to `/home/oliver/PublicPrinter/backend`. If you use another account, adjust the deployment root, service paths, and service user together.

1. Clone the repository to `/home/oliver/PublicPrinter`, or upload the backend with PyCharm. In PyCharm, set the connection root to `/home/oliver`. The repository's mapping uploads `backend` to `/PublicPrinter/backend` relative to that root. In Deployment Options, exclude `.venv` and `__pycache__` from uploads so the Pi keeps its own Python environment.
2. On the Pi, create the virtual environment:
   ```bash
   cd /home/oliver/PublicPrinter/backend
   python3 -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   ```

### Local development without the printer

From `backend`, run `PRINT_DRY_RUN=1 python main.py` with the virtual environment active.
The worker queues and renders text and image jobs and logs the byte count without scanning for a Bluetooth device or printing. `GET /status` shows whether dry run is enabled.
Run `python main.py` to use the real printer. `main.py` is the canonical entry point.

### Print job status

Text and image submissions return a `job_id`. Poll `GET /print/jobs/{job_id}` for `queued`, `sending`, `sent`, `rendered` (dry run), or `failed`. `sent` means the Bluetooth transfer finished. The printer does not confirm that the paper came out. `/status` exposes the result of the last attempted Bluetooth transfer, if any.

Run one backend worker. The queue and the 100 most recent finished job statuses live in memory and reset on restart.

### Moderating public submissions

Before exposing the printer to public submissions, set `PRINT_REQUIRE_APPROVAL=1` and `PRINT_OWNER_TOKEN` on the backend. Generate the token with `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`. For systemd, put both values in a protected environment file and reference it with `EnvironmentFile=` in the service. Only the owner needs the token.

Open `/owner` on the backend and unlock the page with the token. Use HTTPS or access the page through a private connection such as an SSH tunnel. The owner page uses its own backend URL, so it can also be opened as `/api/owner` when that prefix is proxied to FastAPI. If the public proxy only routes print and status requests, use the backend directly over the private connection for moderation.

Public mode starts paused on every backend restart. Select **Resume printing** to accept submissions. Select **Refresh submissions** to see pending jobs. Read the text or open the image preview before selecting **Approve** or **Reject**. Approval places the same job ID in the print queue. A rejection is visible to the submitter. Pending and queued jobs share 20 slots and reset with the backend.

**Pause printing** stops accepting new work and holds queued jobs until you resume. You can still review or approve pending submissions while paused. A transfer already in progress may finish. Set only `PRINT_OWNER_TOKEN` if you want the pause control with immediate printing on a private setup.

Run the moderation checks from `backend` with `.venv/bin/python -m unittest -v test_moderation`. The tests use the in-process API and simulate a failed printer transfer.

### Printer and submission limits

Set `PRINT_PRINTER_NAME` in the backend environment to change the Bluetooth target from `MX10`. Older clients can still submit a printer name in their requests, but the backend ignores it.

The backend accepts up to six submission attempts per rolling minute across both print endpoints, including invalid requests. The limit is shared by all clients and resets when the backend restarts. A `429` response includes `Retry-After`.

Text is limited to 1,000 characters and 20 lines. Images are limited to 5 MiB, 4 million source pixels, and 1,200 printed rows after resizing. Contrast accepts values from 0 to 2.

Short text jobs feed extra paper to target at least 220 combined rows of print and feed, with a minimum feed of 112 rows. Check the starting values on the MX10 before relying on them for tear-off.

### Printing from the Pi terminal

With the backend running, use `curl` to submit to the same queue as the web app. Use the dry-run backend to try these commands without a printer.

```bash
python3 -c 'import json, sys; print(json.dumps({"text": sys.argv[1]}))' 'Hello, cat printer!' |
  curl --fail --silent --show-error --header 'Content-Type: application/json' \
    --data-binary @- http://127.0.0.1:8000/print/text

curl --fail --silent --show-error --form 'file=@./cat.png' \
  http://127.0.0.1:8000/print/image
```

Copy the `job_id` from either response to check the result.

```bash
JOB_ID='paste-job-id-here'
curl --fail --silent --show-error "http://127.0.0.1:8000/print/jobs/$JOB_ID"
```

### Running as a Service
To ensure the backend starts on boot:
1. Create a service file: `sudo nano /etc/systemd/system/printer-backend.service`
2. Paste the following (adjust paths):
   ```ini
   [Unit]
   Description=Thermal Printer FastAPI Backend
   After=network.target

   [Service]
   User=oliver
   WorkingDirectory=/home/oliver/PublicPrinter/backend
   ExecStart=/home/oliver/PublicPrinter/backend/.venv/bin/python main.py
   Restart=always

   [Install]
   WantedBy=multi-user.target
   ```
3. Enable and start:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable printer-backend
   sudo systemctl restart printer-backend
   ```
4. Verify the service and its API on the Pi:
   ```bash
   systemctl is-active printer-backend
   curl --fail http://127.0.0.1:8000/status
   ```

## 3. Twitch Live Stream Setup

The Pi 3B requires hardware acceleration (`h264_v4l2m2m`) to stream 720p video without crashing.

### Create the Stream Service
1. Create a service file: `sudo nano /etc/systemd/system/stream-cam.service`
2. Paste the following (Replace `YOUR_STREAM_KEY` with your Twitch key):
   ```ini
   [Unit]
   Description=Twitch Streamer (Hardware Accelerated)
   After=network-online.target

   [Service]
   User=oliver
   ExecStart=/usr/bin/ffmpeg -f v4l2 -input_format mjpeg -video_size 1280x720 -framerate 24 -i /dev/video0 \
       -c:v h264_v4l2m2m -b:v 2000k -pix_fmt yuv420p -g 48 \
       -an -f flv rtmp://live.twitch.tv/app/YOUR_STREAM_KEY
   Restart=always
   RestartSec=10

   [Install]
   WantedBy=multi-user.target
   ```
3. Enable and start:
   ```bash
   sudo systemctl enable stream-cam
   sudo systemctl start stream-cam
   ```

## 4. Cloudflare Tunnel (Safe Public Access)

Instead of Port Forwarding, use Cloudflare to expose your Pi safely.

1. Install `cloudflared` (arm64 version for 64-bit OS):
   ```bash
   curl -L --output cloudflared.deb https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-arm64.deb
   sudo dpkg -i cloudflared.deb
   ```
2. Authenticate: `cloudflared tunnel login`
3. Create a tunnel: `cloudflared tunnel create printer-tunnel`
4. Route the tunnel to your domain:
   * **API:** Point your subdomain (e.g., `api.yoursite.com`) to `http://localhost:8000`.

## 5. Bluetooth Printer Notes

Ensure the service user has permissions to access Bluetooth:
```bash
sudo usermod -aG bluetooth oliver
```
The backend handles connection automatically via the `bleak` library using the printer name (default: `MX10`).

