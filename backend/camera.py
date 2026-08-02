import asyncio
import base64
import datetime
import json
import os
import sys
import uuid
from typing import Any, Dict, List, Optional

import cv2
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field, HttpUrl

router = APIRouter()

STORE_PATH = os.path.join(os.path.dirname(__file__), 'camera_store.json')
_store_lock = asyncio.Lock()

SUPPORTED_TYPES = {'rtsp', 'usb', 'ip'}
DEFAULT_WIDTH = 640
DEFAULT_HEIGHT = 360
DEFAULT_FPS = 10


def _default_store() -> Dict[str, Any]:
    return {'cameras': []}


def _ensure_store() -> None:
    if not os.path.exists(STORE_PATH):
        with open(STORE_PATH, 'w', encoding='utf-8') as f:
            json.dump(_default_store(), f, indent=2, default=str)


def _read_store() -> Dict[str, Any]:
    _ensure_store()
    with open(STORE_PATH, 'r', encoding='utf-8') as f:
        return json.load(f)


def _write_store(store: Dict[str, Any]) -> None:
    with open(STORE_PATH, 'w', encoding='utf-8') as f:
        json.dump(store, f, indent=2, default=str)


async def load_store() -> Dict[str, Any]:
    async with _store_lock:
        return await asyncio.to_thread(_read_store)


async def save_store(store: Dict[str, Any]) -> None:
    async with _store_lock:
        await asyncio.to_thread(_write_store, store)


class CameraBase(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    source: str = Field(..., min_length=1)
    camera_type: str = Field(..., description='rtsp, usb, or ip')
    enabled: bool = True
    fps: int = Field(DEFAULT_FPS, ge=1, le=60)
    width: int = Field(DEFAULT_WIDTH, ge=1, le=3840)
    height: int = Field(DEFAULT_HEIGHT, ge=1, le=2160)
    recording_enabled: bool = False
    description: Optional[str] = None


class CameraCreate(CameraBase):
    pass


class CameraUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=100)
    source: Optional[str] = Field(None, min_length=1)
    camera_type: Optional[str] = Field(None, description='rtsp, usb, or ip')
    enabled: Optional[bool]
    fps: Optional[int] = Field(None, ge=1, le=60)
    width: Optional[int] = Field(None, ge=1, le=3840)
    height: Optional[int] = Field(None, ge=1, le=2160)
    recording_enabled: Optional[bool]
    description: Optional[str] = None


class CameraOut(CameraBase):
    id: str
    created_at: datetime.datetime
    updated_at: datetime.datetime
    online: bool = False
    status: str = 'unknown'
    last_health_check: Optional[datetime.datetime] = None
    actual_fps: Optional[float] = None
    actual_resolution: Optional[Dict[str, int]] = None


def _find_camera(cameras: List[Dict[str, Any]], camera_id: str) -> Optional[Dict[str, Any]]:
    return next((c for c in cameras if c['id'] == camera_id), None)


def _validate_camera_type(camera_type: str) -> str:
    normalized = camera_type.lower()
    if normalized not in SUPPORTED_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'Unsupported camera_type: {camera_type}')
    return normalized


def _build_camera(camera_data: CameraCreate) -> Dict[str, Any]:
    now = datetime.datetime.utcnow().isoformat()
    return {
        'id': str(uuid.uuid4()),
        'name': camera_data.name,
        'source': camera_data.source,
        'camera_type': _validate_camera_type(camera_data.camera_type),
        'enabled': camera_data.enabled,
        'fps': camera_data.fps,
        'width': camera_data.width,
        'height': camera_data.height,
        'recording_enabled': camera_data.recording_enabled,
        'description': camera_data.description,
        'created_at': now,
        'updated_at': now,
        'last_health_check': None,
    }


def _format_camera(camera: Dict[str, Any], probe: Optional[Dict[str, Any]] = None) -> CameraOut:
    base = {
        'id': camera['id'],
        'name': camera['name'],
        'source': camera['source'],
        'camera_type': camera['camera_type'],
        'enabled': camera.get('enabled', True),
        'fps': camera.get('fps', DEFAULT_FPS),
        'width': camera.get('width', DEFAULT_WIDTH),
        'height': camera.get('height', DEFAULT_HEIGHT),
        'recording_enabled': camera.get('recording_enabled', False),
        'description': camera.get('description'),
        'created_at': datetime.datetime.fromisoformat(camera['created_at']),
        'updated_at': datetime.datetime.fromisoformat(camera['updated_at']),
        'last_health_check': datetime.datetime.fromisoformat(camera['last_health_check']) if camera.get('last_health_check') else None,
        'online': False,
        'status': 'unknown',
        'actual_fps': None,
        'actual_resolution': None,
    }
    if probe:
        base.update(probe)
    return CameraOut(**base)


def _open_capture(source: str):
    """Open a video source with the OpenCV backend most likely to actually
    stream frames on this platform.

    On Windows, ``cv2.VideoCapture(<index>)`` with no backend hint reports
    ``isOpened() == True`` but then fails to deliver frames via ``cap.read()``
    until Media Foundation finishes initialising — which often never happens
    within a short read loop. The probe and snapshot endpoints then report the
    camera as offline and the live feed stays black even though the webcam LED
    is on. Pinning the backend to ``CAP_DSHOW`` (DirectShow) for integer device
    indices produces real frames immediately. RTSP/HTTP sources are left to
    OpenCV's default (FFmpeg) backend.
    """
    is_integer_device = isinstance(source, str) and source.strip().lstrip('-').isdigit()
    try:
        src = int(source) if is_integer_device else source
    except Exception:
        src = source
    if is_integer_device and sys.platform.startswith('win'):
        return cv2.VideoCapture(src, cv2.CAP_DSHOW)
    return cv2.VideoCapture(src)


def _get_broadcaster(request: Request):
    return getattr(request.app.state, 'camera_broadcaster', None)


def _live_probe(camera_id: str, request: Request) -> Optional[Dict[str, Any]]:
    """Probe status/resolution from an already-open capture task instead of
    opening a second cv2.VideoCapture on the same device (see MultiCameraBroadcaster
    .get_live_snapshot for why that can crash the process).
    """
    broadcaster = _get_broadcaster(request)
    if broadcaster is None:
        return None
    snap = broadcaster.get_live_snapshot(camera_id)
    if snap is None:
        return None
    return {
        'online': True,
        'status': 'online',
        'actual_fps': snap['fps'],
        'actual_resolution': {'width': snap['width'], 'height': snap['height']}
        if snap['width'] and snap['height'] else None,
    }


def _probe_camera(camera: Dict[str, Any]) -> Dict[str, Any]:
    cap = _open_capture(camera['source'])
    if not cap or not cap.isOpened():
        return {'online': False, 'status': 'offline', 'actual_fps': None, 'actual_resolution': None}
    try:
        # Tolerate the initial dropped frames produced by Media Foundation.
        frame = None
        ret = False
        for _ in range(20):
            ret, frame = cap.read()
            if ret and frame is not None:
                break
        if not ret or frame is None:
            return {'online': False, 'status': 'offline', 'actual_fps': None, 'actual_resolution': None}
        actual_width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or camera.get('width') or DEFAULT_WIDTH)
        actual_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or camera.get('height') or DEFAULT_HEIGHT)
        actual_fps = float(cap.get(cv2.CAP_PROP_FPS) or camera.get('fps') or DEFAULT_FPS)
        return {
            'online': True,
            'status': 'online',
            'actual_fps': actual_fps,
            'actual_resolution': {'width': actual_width, 'height': actual_height}
        }
    finally:
        try:
            cap.release()
        except Exception:
            pass


@router.get('/', response_model=List[CameraOut])
async def list_cameras(request: Request, probe: bool = False):
    store = await load_store()
    if probe:
        return [
            _format_camera(camera, _live_probe(camera['id'], request) or _probe_camera(camera))
            for camera in store['cameras']
        ]
    return [_format_camera(camera) for camera in store['cameras']]


@router.get('/{camera_id}', response_model=CameraOut)
async def get_camera(camera_id: str, request: Request, probe: bool = False):
    store = await load_store()
    camera = _find_camera(store['cameras'], camera_id)
    if not camera:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Camera not found')
    if not probe:
        return _format_camera(camera)
    return _format_camera(camera, _live_probe(camera_id, request) or _probe_camera(camera))


@router.post('/', response_model=CameraOut, status_code=status.HTTP_201_CREATED)
async def add_camera(camera_data: CameraCreate):
    store = await load_store()
    # Prevent duplicate sources. Two store entries pointing at the same physical
    # device (e.g. two "webcam 0") make the backend open that device multiple
    # times concurrently, which on Windows causes Media Foundation streaming to
    # fail (MF_E_HW_MFT_FAILED_START_STREAMING) so no frames are ever produced.
    normalized_source = str(camera_data.source).strip()
    for existing in store['cameras']:
        if str(existing.get('source', '')).strip() == normalized_source:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"A camera with source '{normalized_source}' already exists (id={existing['id']}). "
                       "Use a different source, or edit the existing camera."
            )
    camera = _build_camera(camera_data)
    store['cameras'].append(camera)
    await save_store(store)
    return _format_camera(camera)


@router.put('/{camera_id}', response_model=CameraOut)
async def update_camera(camera_id: str, update: CameraUpdate):
    store = await load_store()
    camera = _find_camera(store['cameras'], camera_id)
    if not camera:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Camera not found')
    # Reject changing the source to one already used by another camera (see add_camera).
    if update.source is not None:
        normalized_source = str(update.source).strip()
        for existing in store['cameras']:
            if existing['id'] == camera_id:
                continue
            if str(existing.get('source', '')).strip() == normalized_source:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Another camera already uses source '{normalized_source}'."
                )
    if update.camera_type is not None:
        camera['camera_type'] = _validate_camera_type(update.camera_type)
    for field in ['name', 'source', 'enabled', 'fps', 'width', 'height', 'recording_enabled', 'description']:
        value = getattr(update, field)
        if value is not None:
            camera[field] = value
    camera['updated_at'] = datetime.datetime.utcnow().isoformat()
    await save_store(store)
    return _format_camera(camera)


@router.delete('/{camera_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_camera(camera_id: str):
    store = await load_store()
    camera = _find_camera(store['cameras'], camera_id)
    if not camera:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Camera not found')
    store['cameras'] = [c for c in store['cameras'] if c['id'] != camera_id]
    await save_store(store)


@router.post('/{camera_id}/enable', response_model=CameraOut)
async def enable_camera(camera_id: str):
    store = await load_store()
    camera = _find_camera(store['cameras'], camera_id)
    if not camera:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Camera not found')
    camera['enabled'] = True
    camera['updated_at'] = datetime.datetime.utcnow().isoformat()
    await save_store(store)
    return _format_camera(camera)


@router.post('/{camera_id}/disable', response_model=CameraOut)
async def disable_camera(camera_id: str):
    store = await load_store()
    camera = _find_camera(store['cameras'], camera_id)
    if not camera:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Camera not found')
    camera['enabled'] = False
    camera['updated_at'] = datetime.datetime.utcnow().isoformat()
    await save_store(store)
    return _format_camera(camera)


@router.get('/{camera_id}/health')
async def camera_health(camera_id: str, request: Request):
    store = await load_store()
    camera = _find_camera(store['cameras'], camera_id)
    if not camera:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Camera not found')
    probe = _live_probe(camera_id, request) or _probe_camera(camera)
    camera['last_health_check'] = datetime.datetime.utcnow().isoformat()
    camera['updated_at'] = datetime.datetime.utcnow().isoformat()
    await save_store(store)
    return {
        'id': camera_id,
        'online': probe['online'],
        'status': probe['status'],
        'actual_fps': probe['actual_fps'],
        'actual_resolution': probe['actual_resolution'],
        'last_health_check': camera['last_health_check']
    }


@router.post('/{camera_id}/snapshot')
async def camera_snapshot(camera_id: str, request: Request):
    store = await load_store()
    camera = _find_camera(store['cameras'], camera_id)
    if not camera:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Camera not found')

    live = _get_broadcaster(request) and _get_broadcaster(request).get_live_snapshot(camera_id)
    if live is not None:
        return {'snapshot': live['b64']}

    cap = _open_capture(camera['source'])
    if not cap or not cap.isOpened():
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail='Camera unavailable')
    try:
        # Read a few times so the sensor starts streaming (MSMF drops initial frames).
        frame = None
        for _ in range(20):
            ret, frame = cap.read()
            if ret and frame is not None:
                break
        if not ret or frame is None:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail='Unable to capture snapshot')
        ret2, jpeg = cv2.imencode('.jpg', frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        if not ret2:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail='Snapshot encoding failed')
        data = base64.b64encode(jpeg.tobytes()).decode('ascii')
        return {'snapshot': 'data:image/jpeg;base64,' + data}
    finally:
        try:
            cap.release()
        except Exception:
            pass
