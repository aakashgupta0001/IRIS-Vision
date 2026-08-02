import asyncio
import base64
import datetime
import sys

import cv2

from camera import load_store

QUALITY_PRESETS = {
    'low': {'width': 320, 'height': 180, 'fps': 5, 'jpeg_quality': 50},
    'medium': {'width': 640, 'height': 360, 'fps': 10, 'jpeg_quality': 70},
    'high': {'width': 1280, 'height': 720, 'fps': 15, 'jpeg_quality': 80},
    'native': None
}
DEFAULT_QUALITY = 'medium'
MAX_BUFFER = 10

# Media Foundation (the default Windows backend) returns False for the first
# few cap.read() calls while the sensor starts streaming, and occasionally
# drops a frame during normal operation. Without a warm-up / failure budget the
# capture loop used to reopen the device on the very first failed read, which
# thrashes the driver and turns a transient hiccup into a permanent failure.
WARMUP_READS = 20          # frames to read+discard right after opening
MAX_CONSECUTIVE_FAILURES = 30   # failed reads before we reopen the device


def _open_capture(source):
    # On Windows, cv2.VideoCapture(<int index>) with no backend hint reports
    # isOpened() == True but then fails to deliver frames via cap.read() until
    # Media Foundation finishes initialising — which often never happens within
    # a short read loop. The result is a webcam LED that stays on while every
    # read returns False, so the broadcaster reports online but never emits a
    # frame and the live feed stays black. Pinning integer device indices to
    # CAP_DSHOW (DirectShow) produces real frames immediately. RTSP/HTTP
    # sources keep OpenCV's default (FFmpeg) backend.
    is_integer_device = isinstance(source, str) and source.strip().lstrip('-').isdigit()
    try:
        src = int(source) if is_integer_device else source
    except Exception:
        src = source
    if is_integer_device and sys.platform.startswith('win'):
        return cv2.VideoCapture(src, cv2.CAP_DSHOW)
    return cv2.VideoCapture(src)


def _warmup_capture(cap):
    """Read and discard a few frames so the camera starts producing real data.

    Returns True if at least one frame could be read during warm-up.
    """
    if cap is None:
        return False
    got_any = False
    for _ in range(WARMUP_READS):
        ok, frame = cap.read()
        if ok and frame is not None:
            got_any = True
            break
    return got_any


def _prepare_frame(frame, width, height):
    if frame is None:
        return None
    if frame.shape[1] != width or frame.shape[0] != height:
        return cv2.resize(frame, (width, height))
    return frame


def _encode_jpeg(frame, quality):
    ret, jpeg = cv2.imencode('.jpg', frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ret:
        return None
    return jpeg.tobytes()


class CameraCaptureTask:
    def __init__(self, camera: dict, sio, quality: str = DEFAULT_QUALITY, frame_queue: asyncio.Queue | None = None, clip_recorder=None):
        self.camera = camera
        self.sio = sio
        self.quality = quality
        self.frame_queue = frame_queue
        self.clip_recorder = clip_recorder
        self._stop = False
        self._task = None
        self._status = 'initializing'
        self._last_emit = None
        # Cached most-recent frame so REST endpoints (snapshot/probe/health) can
        # reuse it instead of opening a second cv2.VideoCapture on the same
        # device — DirectShow (CAP_DSHOW) does not tolerate a device being
        # opened concurrently by two capture handles and can crash the whole
        # process with an access violation when that happens.
        self.last_frame_b64 = None
        self.last_frame_at = None
        self.last_width = None
        self.last_height = None
        self.last_fps = None

    @property
    def status(self):
        return self._status

    def start(self):
        self._task = asyncio.create_task(self._run())

    async def stop(self):
        self._stop = True
        if self._task:
            await self._task

    def set_quality(self, quality: str):
        if quality in QUALITY_PRESETS:
            self.quality = quality

    def update_camera(self, camera: dict):
        self.camera = camera

    def _get_quality_params(self):
        preset = QUALITY_PRESETS.get(self.quality)
        if preset is None:
            return self.camera.get('width', 640), self.camera.get('height', 360), self.camera.get('fps', 10), 80
        return preset['width'], preset['height'], preset['fps'], preset['jpeg_quality']

    async def _run(self):
        source = self.camera.get('source')
        camera_id = self.camera['id']
        name = self.camera.get('name', camera_id)
        loop = asyncio.get_running_loop()
        cap = await loop.run_in_executor(None, _open_capture, source)
        if not cap or not cap.isOpened():
            self._status = 'offline'
            await self._emit_status('offline')
            return

        # warm up so the first emitted frame is real data, not a black/dropped frame
        await loop.run_in_executor(None, _warmup_capture, cap)

        self._status = 'online'
        await self._emit_status('online')
        consecutive_failures = 0
        try:
            while not self._stop and self.camera.get('enabled', True):
                width, height, fps, jpeg_quality = self._get_quality_params()
                ret, frame = await loop.run_in_executor(None, cap.read)
                if not ret or frame is None:
                    # Transient drops are normal; only reopen after a sustained failure.
                    consecutive_failures += 1
                    if consecutive_failures < MAX_CONSECUTIVE_FAILURES:
                        self._status = 'degraded'
                        await self._emit_status('degraded')
                        await asyncio.sleep(0.1)
                        continue
                    # Sustained failure -> reopen the device and warm it up again.
                    self._status = 'reconnecting'
                    await self._emit_status('reconnecting')
                    await asyncio.sleep(1.0)
                    try:
                        cap.release()
                    except Exception:
                        pass
                    cap = await loop.run_in_executor(None, _open_capture, source)
                    if cap and cap.isOpened():
                        await loop.run_in_executor(None, _warmup_capture, cap)
                    consecutive_failures = 0
                    continue

                consecutive_failures = 0
                frame = await loop.run_in_executor(None, _prepare_frame, frame, width, height)
                # Only buffer frames for automatic clip recording when the camera's
                # "Enable recording" toggle is on, matching the Camera Manager UI.
                if self.clip_recorder is not None and self.camera.get('recording_enabled', False):
                    self.clip_recorder.add_frame(camera_id, frame, fps)
                jpeg_bytes = await loop.run_in_executor(None, _encode_jpeg, frame, jpeg_quality)
                if jpeg_bytes is None:
                    await asyncio.sleep(max(0.05, 1.0 / max(fps, 1)))
                    continue

                payload = {
                    'camera_id': camera_id,
                    'name': name,
                    'timestamp': datetime.datetime.utcnow().isoformat() + 'Z',
                    'b64': 'data:image/jpeg;base64,' + base64.b64encode(jpeg_bytes).decode('ascii'),
                    'width': width,
                    'height': height,
                    'fps': fps,
                    'quality': self.quality,
                    'status': 'online'
                }
                self.last_frame_b64 = payload['b64']
                self.last_frame_at = payload['timestamp']
                self.last_width = width
                self.last_height = height
                self.last_fps = fps
                await self.sio.emit('camera_frame', payload)
                await self.sio.emit('camera_fps', {'camera_id': camera_id, 'fps': fps})
                self._last_emit = datetime.datetime.utcnow()

                if self.frame_queue is not None:
                    try:
                        self.frame_queue.put_nowait((camera_id, frame))
                    except asyncio.QueueFull:
                        try:
                            self.frame_queue.get_nowait()
                            self.frame_queue.put_nowait((camera_id, frame))
                        except Exception:
                            pass

                await asyncio.sleep(max(0.0, 1.0 / max(fps, 1)))
        finally:
            try:
                cap.release()
            except Exception:
                pass
            self.last_frame_b64 = None
            self.last_frame_at = None
            await self._emit_status('offline')

    async def _emit_status(self, status: str):
        await self.sio.emit('camera_status', {
            'camera_id': self.camera['id'],
            'name': self.camera.get('name', self.camera['id']),
            'status': status,
            'last_seen': datetime.datetime.utcnow().isoformat() + 'Z',
            'quality': self.quality
        })


class MultiCameraBroadcaster:
    def __init__(self, sio, refresh_interval: float = 8.0, frame_queue: asyncio.Queue | None = None, clip_recorder=None):
        self.sio = sio
        self.refresh_interval = refresh_interval
        self.tasks = {}
        self.quality_overrides = {}
        self.frame_queue = frame_queue
        self.clip_recorder = clip_recorder

    def get_live_snapshot(self, camera_id: str):
        """Return the most recently captured frame for a camera that already has
        an active capture task, or None if it isn't currently streaming.

        REST endpoints (snapshot/probe/health) must use this instead of opening
        their own cv2.VideoCapture on the same device: DirectShow (CAP_DSHOW)
        can crash the whole process with an access violation when a device is
        opened concurrently by two capture handles.
        """
        task = self.tasks.get(camera_id)
        if task is None or task.status != 'online' or task.last_frame_b64 is None:
            return None
        return {
            'b64': task.last_frame_b64,
            'timestamp': task.last_frame_at,
            'width': task.last_width,
            'height': task.last_height,
            'fps': task.last_fps,
        }

    async def start(self):
        while True:
            store = await load_store()
            cameras = [c for c in store.get('cameras', []) if c.get('enabled', True)]
            active_ids = {c['id'] for c in cameras}

            for camera_id in list(self.tasks):
                if camera_id not in active_ids:
                    await self.tasks[camera_id].stop()
                    del self.tasks[camera_id]

            for camera in cameras:
                camera_id = camera['id']
                quality = self.quality_overrides.get(camera_id, DEFAULT_QUALITY)
                if camera_id not in self.tasks:
                    task = CameraCaptureTask(camera, self.sio, quality=quality, frame_queue=self.frame_queue, clip_recorder=self.clip_recorder)
                    task.start()
                    self.tasks[camera_id] = task
                else:
                    self.tasks[camera_id].update_camera(camera)
                    self.tasks[camera_id].set_quality(quality)

            await asyncio.sleep(self.refresh_interval)

    def set_camera_quality(self, camera_id: str, quality: str):
        self.quality_overrides[camera_id] = quality
        if camera_id in self.tasks:
            self.tasks[camera_id].set_quality(quality)
