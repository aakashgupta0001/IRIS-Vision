import asyncio
import os
import datetime
import random

import socketio
from fastapi import FastAPI, Body, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from auth import router as auth_router, validate_socket_token
from capture import MultiCameraBroadcaster
from camera import router as camera_router
from facerec import router as facerec_router
from clips import ClipRecorder, router as clips_router
from sensor_fusion import KalmanSensorFusion


app = FastAPI()

camera_broadcaster = None

origins = [
    'http://localhost:5173',
    'http://127.0.0.1:5173',
    'http://localhost:3000',
    'http://127.0.0.1:3000',
    'http://localhost:8000',
    'http://127.0.0.1:8000'
]

# engineio validates the request Origin itself, before FastAPI's CORSMiddleware
# ever runs. Left at its default (None), it restricts requests to same-origin
# only, which rejects every connection from the frontend dev server (5173) to
# the backend (8000) with "not an accepted origin" — the live video/audio/
# detections stream never reaches the browser.
#
# cors_allowed_origins=[] is a special case (see python-engineio's
# _cors_headers/handle_request) that disables engineio's OWN origin check and
# response header entirely, so the outer CORSMiddleware below is the single
# source of truth for CORS. Passing the real origins list here instead would
# make BOTH layers add an Access-Control-Allow-Origin header to the same
# response; browsers reject a duplicated header outright ("contains multiple
# values ... but only one is allowed"), which breaks the connection just as
# badly as the original same-origin restriction.
sio = socketio.AsyncServer(async_mode='asgi', cors_allowed_origins=[])

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=['*'],
    allow_headers=['*'],
)

app.include_router(auth_router, prefix='/auth', tags=['auth'])
app.include_router(camera_router, prefix='/cameras', tags=['cameras'])
app.include_router(facerec_router, prefix='/faces', tags=['faces'])
app.include_router(clips_router, prefix='/clips', tags=['clips'])

@app.post('/cameras/{camera_id}/quality')
async def set_camera_quality(camera_id: str, payload: dict = Body(...)):
    quality = payload.get('quality')
    if quality not in ('low', 'medium', 'high', 'native'):
        raise HTTPException(status_code=400, detail='Invalid quality selection')
    global camera_broadcaster
    if camera_broadcaster is None:
        raise HTTPException(status_code=503, detail='Camera broadcaster not initialized')
    camera_broadcaster.set_camera_quality(camera_id, quality)
    return {'camera_id': camera_id, 'quality': quality}

# mount Socket.IO alongside FastAPI app
# Keep CORS outermost so error responses (including login validation errors)
# also include the browser CORS headers.
sio_app = CORSMiddleware(
    socketio.ASGIApp(sio, other_asgi_app=app),
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=['*'],
    allow_headers=['*'],
)
# store last detection for quick HTTP smoke tests
last_detection = None


@app.get('/health')
async def health():
    return {'status': 'ok', 'time': datetime.datetime.utcnow().isoformat()}


@app.get('/last_detection')
async def get_last_detection():
    return {'last_detection': last_detection}


@sio.event
async def connect(sid, environ, auth):
    token = None
    if isinstance(auth, dict):
        token = auth.get('token')
    # Allow anonymous connections in dev when auth is disabled
    from auth import DISABLE_AUTH
    if not token and DISABLE_AUTH:
        print('socket connect allowed anonymously (auth disabled)', sid)
        return
    if not token:
        print('socket connect rejected: missing token', sid)
        raise ConnectionRefusedError('Authentication required')
    try:
        user = await validate_socket_token(token)
        print('client authenticated', sid, 'user=', user['username'])
    except Exception as exc:
        # If auth is disabled, permit connection as anonymous
        if globals().get('DISABLE_AUTH') or os.getenv('DISABLE_AUTH','0') == '1':
            print('socket connect allowed anonymously after auth failure (auth disabled)', sid, exc)
            return
        print('socket connect auth failed', sid, exc)
        raise ConnectionRefusedError('Authentication failed')


@sio.event
async def disconnect(sid):
    print('client disconnected', sid)


async def synthetic_events_loop():
    """Keep emitting detections and occasional alerts to simulate analytics."""
    while True:
        detections = {
            'counts': {
                'person': random.randint(0,4),
                'car': random.randint(0,2),
                'bike': random.randint(0,2),
                'bag': random.randint(0,1)
            },
            'threat': round(random.random(), 2)
        }
        print('emitting detections ->', detections)
        # update last_detection for HTTP checks
        global last_detection
        last_detection = detections
        await sio.emit('detections', detections)
        if random.random() < 0.05:
            await sio.emit('alert', {'time': datetime.datetime.utcnow().isoformat(), 'message': 'Simulated test alert'})
        await asyncio.sleep(1.0)


@app.on_event('startup')
async def _startup():
    print('startup: beginning backend startup')

    # Rebuild registrations made before the SFace embedding model was added.
    # This keeps existing users working without requiring manual re-enrollment.
    try:
        from facerec import upgrade_stored_face_encodings, SFACE_AVAILABLE
        if SFACE_AVAILABLE:
            upgraded = await asyncio.get_running_loop().run_in_executor(None, upgrade_stored_face_encodings)
            print(f'face recognition: upgraded {upgraded} registered face encoding(s)')
        else:
            print('face recognition: SFace models unavailable; using legacy fallback')
    except Exception as exc:
        print('face recognition: encoding upgrade skipped', exc)

    # start real camera/RTSP broadcaster if available
    source = os.getenv('CAMERA_SOURCE', os.getenv('RTSP_URL', '0'))
    # convert numeric strings to int
    try:
        if isinstance(source, str) and source.isdigit():
            source_val = int(source)
        else:
            source_val = source
    except Exception:
        source_val = source

    print('startup: camera source=', source_val)
    # fps and size can be configured via env
    fps = int(os.getenv('CAMERA_FPS', '10'))
    width = int(os.getenv('CAMERA_WIDTH', '640'))
    height = int(os.getenv('CAMERA_HEIGHT', '360'))
    print(f'startup: capture params fps={fps} width={width} height={height}')

    # create a small frame queue for detector; keep only the newest pending frame to minimize latency
    frame_queue = asyncio.Queue(maxsize=1)
    # buffers per-camera frames independently of frame_queue so a short clip
    # (pre-roll + post-roll) can be written when a detector flags suspicious activity
    clip_recorder = ClipRecorder(sio)
    # start multi-camera broadcaster
    global camera_broadcaster
    camera_broadcaster = MultiCameraBroadcaster(sio, frame_queue=frame_queue, clip_recorder=clip_recorder)
    # Exposed via app.state (not a cross-module import) so camera.py's REST
    # endpoints can reuse an already-streaming camera's latest frame instead of
    # opening a second, competing cv2.VideoCapture on the same device.
    app.state.camera_broadcaster = camera_broadcaster
    asyncio.create_task(camera_broadcaster.start())

    fusion = KalmanSensorFusion()

    def emit_fusion(fusion_state):
        asyncio.create_task(sio.emit('fusion_status', fusion_state))

    def update_last_detection(detections):
        global last_detection
        last_detection = detections
        print('main updated last_detection ->', last_detection)
        fused = fusion.update_detections(detections)
        emit_fusion(fused)

    def update_audio_status(audio_status):
        fused = fusion.update_audio(audio_status)
        emit_fusion(fused)

    # start detector loop
    detector_started = False
    try:
        from detector import detection_loop
        vision_model = os.getenv('VISION_MODEL_PATH', 'yolov8n')
        asyncio.create_task(detection_loop(sio, frame_queue, model_name=vision_model, detection_callback=update_last_detection, clip_recorder=clip_recorder))
        detector_started = True
    except Exception as exc:
        print('detector module not available; skipping', exc)

    # start audio capture loop if available
    try:
        from audio import audio_loop, train_audio_classifier
        # Train/load before opening the microphone so the first audible event
        # is classified with the labeled WAV dataset, rather than a heuristic.
        audio_model = await asyncio.get_running_loop().run_in_executor(None, train_audio_classifier)
        if audio_model is None:
            print('audio: no usable labeled WAV dataset/model; live audio will report unknown_sound')
        asyncio.create_task(audio_loop(sio, audio_callback=update_audio_status))
    except Exception as exc:
        print('audio module not available; skipping', exc)

    # if the detector cannot start, fall back to synthetic analytics
    if not detector_started:
        print('startup: detector missing, starting synthetic analytics fallback')
        asyncio.create_task(synthetic_events_loop())


if __name__ == '__main__':
    import uvicorn
    uvicorn.run('main:sio_app', host='0.0.0.0', port=8000, log_level='info')
