# IRIS Vision

IRIS Vision is a real-time, browser-based video intelligence dashboard. It combines a React interface with a FastAPI and Socket.IO backend to manage cameras, surface live detections and alerts, record clips, and support face-recognition and audio-analysis workflows.

> This repository contains the application source. Local datasets, model weights, credentials, virtual environments, generated stores, and recordings are intentionally excluded from Git.

## Features

- Live multi-camera monitoring dashboard
- Real-time Socket.IO updates for frames, detections, FPS, and alerts
- Camera registration, enable/disable controls, health checks, snapshots, and quality selection
- Object-detection pipeline with Ultralytics/YOLO support
- Alert-oriented video clip recording and clip management
- User registration, login, JWT sessions, password-change/reset, and email verification flows
- Face enrollment, recognition, attendance history, and SFace compatibility handling
- Audio classification and sensor-fusion utilities
- Charts and timelines for monitoring activity

## Architecture

```text
Browser (React + Vite)
        |
        | HTTP REST + Socket.IO polling
        v
FastAPI + python-socketio (port 8000)
        |
        +-- Authentication and JWT validation
        +-- Camera capture and broadcasting
        +-- Detection, face recognition, audio, and sensor fusion
        +-- Clip recording and local persistence
```

The frontend uses `VITE_API_BASE_URL` to locate the backend and defaults to `http://127.0.0.1:8000`. Socket.IO shares that same origin through the `/socket.io/` endpoint.

## Repository layout

```text
.
├── backend/                 # FastAPI, Socket.IO, analytics, and camera services
│   ├── main.py              # Application startup, health endpoints, Socket.IO events
│   ├── auth.py              # JWT authentication routes and middleware helpers
│   ├── camera.py            # Camera management API
│   ├── capture.py           # Multi-camera frame capture/broadcasting
│   ├── detector.py          # Detection pipeline helpers
│   ├── facerec.py           # Face enrollment, recognition, attendance
│   ├── clips.py             # Alert clip recording and retrieval
│   ├── audio.py             # Audio analysis utilities
│   └── requirements.txt     # Python dependencies
├── frontend/                # React/Vite dashboard
│   └── src/
│       ├── components/      # Dashboard, cameras, live feed, clips, auth, charts
│       └── hooks/           # Authentication and Socket.IO hooks
├── video-anomaly-detection.ipynb
└── violence-detection-and-classification.ipynb
```

## Prerequisites

- Python 3.10 or newer
- Node.js 18 or newer, with npm
- A camera available to the backend if testing live capture

## Quick start

Open two terminals from the repository root.

### 1. Start the backend

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python main.py
```

Alternatively, run the ASGI app with auto-reload:

```powershell
cd backend
uvicorn main:sio_app --reload --host 0.0.0.0 --port 8000
```

Confirm the service is running at `http://127.0.0.1:8000/health`.

### 2. Start the frontend

```powershell
cd frontend
npm install
npm run dev
```

Open the local URL printed by Vite (normally `http://localhost:5173`).

## Configuration

Set backend environment variables before starting the API when needed:

| Variable | Default | Purpose |
| --- | --- | --- |
| `AUTH_SECRET_KEY` | Development-only built-in value | JWT signing key. Set a strong, unique value for any shared or production environment. |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `60` | JWT lifetime in minutes. |
| `DISABLE_AUTH` | `0` | Set to `1` only for local development to permit anonymous access. |
| `VISION_MODEL_PATH` | Detector default | Path to a trained YOLO model such as `runs/fire/v1/weights/best.pt`. |
| `VITE_API_BASE_URL` | `http://127.0.0.1:8000` | Frontend backend/API origin. Configure this in the frontend environment. |

Example frontend environment file (`frontend/.env.local`):

```env
VITE_API_BASE_URL=http://127.0.0.1:8000
```

Never commit `.env` files, secrets, camera credentials, or JWT signing keys.

## API overview

The backend exposes REST routes under these prefixes:

| Area | Base path | Examples |
| --- | --- | --- |
| System | `/health` | Health status and `/last_detection` |
| Authentication | `/auth` | `register`, `login`, `users/me`, password and session endpoints |
| Cameras | `/cameras` | List, create, update, delete, enable/disable, snapshot, health |
| Faces | `/faces` | Enroll/list/delete faces and attendance history |
| Clips | `/clips` | List, stream, and delete recorded clips |

Interactive API documentation is available at `http://127.0.0.1:8000/docs` while the backend is running.

## Real-time events

The backend broadcasts events through Socket.IO. The frontend connects with its JWT in the Socket.IO `auth` payload when authentication is enabled.

Common emitted events include:

- `detections` — current object counts and threat score
- `alert` — simulated or pipeline-generated alert messages
- camera/video and analytics events consumed by the dashboard components

For local resilience, the browser client uses Socket.IO polling and reconnects automatically. In production, configure the frontend origin in the backend CORS allowlist and use HTTPS.

## Training a fire detector

Place the image/XML training dataset locally (it is not committed), then run:

```powershell
cd backend
python prepare_fire_dataset.py
python train_fire_model.py
```

To run with the resulting weights, point `VISION_MODEL_PATH` at the generated model file before starting the backend.

## Build the frontend

```powershell
cd frontend
npm run build
npm run preview
```

## Security notes

- Use a strong `AUTH_SECRET_KEY`; the built-in fallback is only suitable for local development.
- Keep `DISABLE_AUTH=0` outside local experimentation.
- Store camera URLs, passwords, tokens, and recordings outside the repository.
- Review CORS origins before deployment; the current list is designed for local Vite and API development.

## Development notes

The project deliberately ignores Python environments, `node_modules`, local app stores, clip data, downloaded model files, and datasets. Recreate dependencies with `requirements.txt` and `package-lock.json`, and provide model assets through your deployment or artifact-storage process.
