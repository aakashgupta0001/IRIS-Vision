# IRIS Vision — Backend

FastAPI + python-socketio scaffold that emits test frames, fps, detections, and alerts for frontend development.

Run:

```bash
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
python main.py
```

Or with uvicorn:

```bash
uvicorn main:sio_app --reload --host 0.0.0.0 --port 8000
```

## Fire model training

The supplied `archive (4)` image/XML dataset is converted and trained with:

```bash
python prepare_fire_dataset.py
python train_fire_model.py
```

This fine-tunes the lightweight YOLOv8 nano model. Start the backend with
`VISION_MODEL_PATH=runs/fire/v1/weights/best.pt` to use the trained fire model.

Socket.IO endpoint: same host (uses `/socket.io/`) — frontend's `socket.io-client` should connect to `VITE_API_BASE_URL`.
