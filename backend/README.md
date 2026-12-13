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
1. Clone the repository and navigate to the backend folder.
2. Create a virtual environment:
   ```bash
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

### Running as a Service
To ensure the backend starts on boot:
1. Create a service file: `sudo nano /etc/systemd/system/printer-backend.service`
2. Paste the following (adjust paths):
   ```ini
   [Unit]
   Description=Thermal Printer FastAPI Backend
   After=network.target

   [Service]
   User=pi
   WorkingDirectory=/home/pi/StandalonePrintScript/backend
   ExecStart=/home/pi/StandalonePrintScript/backend/.venv/bin/python main.py
   Restart=always

   [Install]
   WantedBy=multi-user.target
   ```
3. Enable and start:
   ```bash
   sudo systemctl enable printer-backend
   sudo systemctl start printer-backend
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
   User=pi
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

Ensure the `pi` user has permissions to access Bluetooth:
```bash
sudo usermod -aG bluetooth pi
```
The backend handles connection automatically via the `bleak` library using the printer name (default: `MX10`).

