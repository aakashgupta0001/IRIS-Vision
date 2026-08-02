import asyncio
import datetime
import json
import os
import time
import uuid
from collections import deque
from typing import Any, Dict, List, Optional

import cv2
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from pydantic import BaseModel

from auth import get_current_active_user

router = APIRouter()

CLIPS_DIR = os.path.join(os.path.dirname(__file__), 'clips')
STORE_PATH = os.path.join(os.path.dirname(__file__), 'clip_store.json')
_store_lock = asyncio.Lock()

os.makedirs(CLIPS_DIR, exist_ok=True)

PRE_SECONDS = 5.0
POST_SECONDS = 5.0
# Minimum time between clips triggered for the same camera, so one sustained
# event (e.g. a person lingering near a weapon detection) creates one clip
# instead of dozens of overlapping ones.
COOLDOWN_SECONDS = 20.0
# Safety cap on how many buffered frames we keep per camera even if fps is
# misreported, so a runaway buffer can't exhaust memory.
MAX_BUFFERED_FRAMES = 300


def _default_store() -> Dict[str, Any]:
    return {'clips': []}


def _ensure_store() -> None:
    if not os.path.exists(STORE_PATH):
        with open(STORE_PATH, 'w', encoding='utf-8') as f:
            json.dump(_default_store(), f, indent=2, default=str)


def _read_store() -> Dict[str, Any]:
    _ensure_store()
    with open(STORE_PATH, 'r', encoding='utf-8') as f:
        store = json.load(f)
    store.setdefault('clips', [])
    return store


def _write_store(store: Dict[str, Any]) -> None:
    with open(STORE_PATH, 'w', encoding='utf-8') as f:
        json.dump(store, f, indent=2, default=str)


async def load_store() -> Dict[str, Any]:
    async with _store_lock:
        return await asyncio.to_thread(_read_store)


async def save_store(store: Dict[str, Any]) -> None:
    async with _store_lock:
        await asyncio.to_thread(_write_store, store)


class ClipOut(BaseModel):
    id: str
    camera_id: Optional[str] = None
    reason: str
    created_at: datetime.datetime
    duration_seconds: float
    width: int
    height: int
    fps: float
    filename: str


def _write_video(path: str, frames: List[Any], width: int, height: int, fps: float) -> bool:
    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    writer = cv2.VideoWriter(path, fourcc, max(fps, 1.0), (width, height))
    if not writer.isOpened():
        return False
    try:
        for frame in frames:
            if frame.shape[1] != width or frame.shape[0] != height:
                frame = cv2.resize(frame, (width, height))
            writer.write(frame)
        return True
    finally:
        writer.release()


class ClipRecorder:
    """Buffers recent frames per camera and writes a short clip around a
    suspicious-activity trigger (pre-roll + post-roll), independent of the
    single-slot frame queue used for detection.
    """

    def __init__(self, sio):
        self.sio = sio
        self._buffers: Dict[str, deque] = {}
        self._last_trigger: Dict[str, float] = {}
        self._active: set = set()

    def add_frame(self, camera_id: Optional[str], frame, fps: float) -> None:
        if not camera_id or frame is None:
            return
        buf = self._buffers.setdefault(camera_id, deque(maxlen=MAX_BUFFERED_FRAMES))
        now = time.monotonic()
        buf.append((now, frame.copy()))

    def trigger(self, camera_id: Optional[str], reason: str) -> bool:
        """Start recording a clip for camera_id if it isn't already recording
        and isn't within its cooldown window. Returns True if a recording
        was started.
        """
        if not camera_id or camera_id not in self._buffers:
            return False
        now = time.monotonic()
        if camera_id in self._active:
            return False
        if now - self._last_trigger.get(camera_id, 0.0) < COOLDOWN_SECONDS:
            return False
        self._last_trigger[camera_id] = now
        self._active.add(camera_id)
        asyncio.create_task(self._record(camera_id, reason))
        return True

    async def _record(self, camera_id: str, reason: str) -> None:
        try:
            start = time.monotonic()
            await asyncio.sleep(POST_SECONDS)
            buf = self._buffers.get(camera_id)
            if not buf:
                return
            cutoff = start - PRE_SECONDS
            filtered = [(ts, frame) for ts, frame in buf if ts >= cutoff]
            if not filtered:
                return
            frames = [frame for _, frame in filtered]

            height, width = frames[0].shape[:2]
            duration = max(filtered[-1][0] - filtered[0][0], 0.5)
            fps = max(round(len(frames) / duration, 2), 1.0)

            clip_id = str(uuid.uuid4())
            filename = f'{clip_id}.mp4'
            path = os.path.join(CLIPS_DIR, filename)

            loop = asyncio.get_running_loop()
            ok = await loop.run_in_executor(None, _write_video, path, frames, width, height, fps)
            if not ok:
                return

            record = {
                'id': clip_id,
                'camera_id': camera_id,
                'reason': reason,
                'created_at': datetime.datetime.utcnow().isoformat(),
                'duration_seconds': round(duration, 2),
                'width': width,
                'height': height,
                'fps': fps,
                'filename': filename,
            }
            store = await load_store()
            store['clips'].append(record)
            await save_store(store)
            await self.sio.emit('clip_created', {**record, 'created_at': record['created_at'] + 'Z'})
            await self.sio.emit('alert', {
                'time': record['created_at'] + 'Z',
                'message': f"Clip recorded ({reason.replace('_', ' ')}) on camera {camera_id}",
                'camera_id': camera_id,
                'clip_id': clip_id,
            })
        finally:
            self._active.discard(camera_id)


def _format_clip(clip: Dict[str, Any]) -> ClipOut:
    return ClipOut(
        id=clip['id'],
        camera_id=clip.get('camera_id'),
        reason=clip.get('reason', 'suspicious_activity'),
        created_at=datetime.datetime.fromisoformat(clip['created_at']),
        duration_seconds=clip.get('duration_seconds', 0.0),
        width=clip.get('width', 0),
        height=clip.get('height', 0),
        fps=clip.get('fps', 0.0),
        filename=clip['filename'],
    )


@router.get('/', response_model=List[ClipOut])
async def list_clips(camera_id: Optional[str] = None, current_user: Dict[str, Any] = Depends(get_current_active_user)):
    store = await load_store()
    clips = store['clips']
    if camera_id:
        clips = [c for c in clips if c.get('camera_id') == camera_id]
    return [_format_clip(c) for c in reversed(clips)]


@router.get('/{clip_id}/file')
async def get_clip_file(clip_id: str, current_user: Dict[str, Any] = Depends(get_current_active_user)):
    store = await load_store()
    clip = next((c for c in store['clips'] if c['id'] == clip_id), None)
    if not clip:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Clip not found')
    path = os.path.join(CLIPS_DIR, clip['filename'])
    if not os.path.exists(path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Clip file missing on disk')
    return FileResponse(path, media_type='video/mp4', filename=clip['filename'])


@router.delete('/{clip_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_clip(clip_id: str, current_user: Dict[str, Any] = Depends(get_current_active_user)):
    store = await load_store()
    clip = next((c for c in store['clips'] if c['id'] == clip_id), None)
    if not clip:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Clip not found')
    path = os.path.join(CLIPS_DIR, clip['filename'])
    if os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass
    store['clips'] = [c for c in store['clips'] if c['id'] != clip_id]
    await save_store(store)
