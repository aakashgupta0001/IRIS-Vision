import asyncio
import datetime
import os
from pathlib import Path
import time
import numpy as np

# Keep Ultralytics configuration inside the project.  This avoids a Windows
# profile-permission failure that otherwise prevents YOLO from loading at all.
os.environ.setdefault('YOLO_CONFIG_DIR', str(Path(__file__).with_name('.ultralytics')))

try:
    from ultralytics import YOLO
    ULTRALYTICS_AVAILABLE = True
except Exception:
    ULTRALYTICS_AVAILABLE = False

DETECTION_LABEL_MAP = {
    'person': 'person',
    'bicycle': 'bicycle',
    'motorcycle': 'motorcycle',
    'car': 'vehicle',
    'truck': 'vehicle',
    'bus': 'vehicle',
    'train': 'vehicle',
    'boat': 'vehicle',
    'airplane': 'vehicle',
    'bird': 'animal',
    'cat': 'animal',
    'dog': 'animal',
    'horse': 'animal',
    'sheep': 'animal',
    'cow': 'animal',
    'elephant': 'animal',
    'bear': 'animal',
    'zebra': 'animal',
    'giraffe': 'animal',
    'backpack': 'bag',
    'handbag': 'bag',
    'suitcase': 'bag',
    'knife': 'weapon',
    'gun': 'weapon',
    'fire': 'fire',
    'smoke': 'smoke',
    'flame': 'fire',
    'molotov': 'fire'
}

DEFAULT_CONFIDENCE_THRESHOLD = 0.3


def normalize_label(label: str) -> str:
    key = label.lower().strip()
    return DETECTION_LABEL_MAP.get(key, key)


def merge_counts(counts: dict, label: str):
    counts[label] = counts.get(label, 0) + 1
    return counts


def _maybe_trigger_clip(clip_recorder, camera_id, detections: dict, face_alerts: list):
    """Start a clip recording when a detection looks like suspicious activity.

    Cooldown/dedup is handled inside ClipRecorder.trigger, so it's safe to
    call this on every frame.
    """
    if clip_recorder is None or camera_id is None:
        return
    for alert in face_alerts:
        if alert.get('type') == 'watchlist_detected':
            if clip_recorder.trigger(camera_id, f"watchlist: {alert.get('name', 'unknown')}"):
                return
    for det in detections.get('raw_detections', []) or []:
        if det.get('label') in SUSPICIOUS_LABELS:
            if clip_recorder.trigger(camera_id, f"{det['label']}_detected"):
                return
    if detections.get('threat', 0.0) >= HIGH_THREAT_SCORE:
        clip_recorder.trigger(camera_id, 'high_threat_score')


SUSPICIOUS_LABELS = {'weapon', 'fire', 'smoke'}
HIGH_THREAT_SCORE = 0.7


async def detection_loop(sio, frame_queue: asyncio.Queue, model_name: str = 'yolov8n', detection_callback=None, clip_recorder=None):
    """Consume frames from frame_queue, run YOLO inference, and emit 'detections'.

    If ultralytics is not installed, emits empty detections periodically.
    """
    model = None
    if ULTRALYTICS_AVAILABLE:
        try:
            # Use the model shipped with the application. Loading a model can take
            # several seconds, so keep it off the event loop; otherwise the API and
            # Socket.IO handshake appear to be disconnected during startup.
            model_path = Path(__file__).with_name(f'{model_name}.pt')
            model_source = str(model_path) if model_path.exists() else model_name
            print('detector: loading model', model_source)
            loop = asyncio.get_running_loop()
            model = await loop.run_in_executor(None, lambda: YOLO(model_source))
            print('detector: model loaded successfully')
        except Exception as exc:
            print('detector: model load failed', exc)
            model = None
    else:
        print('detector: ultralytics not available')

    from tracker import SimpleTracker
    from facerec import recognize_faces, record_employee_attendance

    tracker = SimpleTracker(max_disappeared=10, max_distance=100.0)
    face_alert_cache = {}

    while True:
        try:
            item = await frame_queue.get()
            if isinstance(item, tuple) and len(item) == 2:
                camera_id, frame = item
            else:
                camera_id, frame = None, item
        except Exception:
            await asyncio.sleep(0.1)
            continue

        detections = {'camera_id': camera_id, 'counts': {}, 'threat': 0.0, 'tracks': []}

        # Face analytics is independent of object detection, so it remains active
        # even if YOLO cannot be loaded.
        face_matches = await recognize_faces(frame)
        face_counts = {'employee': 0, 'vip': 0, 'watchlist': 0, 'unknown': 0}
        for face in face_matches:
            category = face.get('category', 'unknown')
            face_counts[category] = face_counts.get(category, 0) + 1
        detections['face_matches'] = face_matches
        detections['face_counts'] = face_counts

        check_ins = await record_employee_attendance(face_matches, camera_id)
        now = time.monotonic()
        face_alerts = []
        for face in face_matches:
            category = face.get('category', 'unknown')
            if category == 'watchlist':
                event, cooldown = 'watchlist_detected', 30.0
            elif category == 'vip':
                event, cooldown = 'vip_detected', 60.0
            elif category == 'unknown':
                event, cooldown = 'stranger_detected', 30.0
            else:
                continue
            key = f'{event}:{camera_id}:{face.get("face_id") or "unknown"}'
            if now - face_alert_cache.get(key, 0.0) < cooldown:
                continue
            face_alert_cache[key] = now
            face_alerts.append({
                'type': event, 'time': datetime.datetime.utcnow().isoformat() + 'Z',
                'camera_id': camera_id, 'face_id': face.get('face_id'), 'name': face['label'],
                'category': category, 'confidence': face.get('confidence', 0.0),
                'message': f'{event.replace("_", " ").title()}: {face["label"]}',
            })
        for entry in check_ins:
            face_alerts.append({
                'type': 'employee_check_in', 'time': entry['checked_in_at'] + 'Z',
                'camera_id': camera_id, 'face_id': entry['face_id'], 'name': entry['name'],
                'category': 'employee', 'message': f'Employee check-in: {entry["name"]}',
            })
        detections['face_alerts'] = face_alerts

        if model is None:
            print('detector: no object model; emitting face analytics only')
            _maybe_trigger_clip(clip_recorder, camera_id, detections, face_alerts)
            if detection_callback is not None:
                detection_callback(detections)
            await sio.emit('detections', detections)
            for alert in face_alerts:
                await sio.emit('alert', alert)
            continue

        try:
            img_rgb = frame[..., ::-1]
            loop = asyncio.get_running_loop()
            results = await loop.run_in_executor(None, lambda: model(img_rgb))
            if not results:
                if detection_callback is not None:
                    detection_callback(detections)
                await sio.emit('detections', detections)
                for alert in face_alerts:
                    await sio.emit('alert', alert)
                continue
            res = results[0]
            counts = {}
            total_conf = 0.0
            total_boxes = 0
            try:
                classes = res.boxes.cls.tolist() if hasattr(res.boxes.cls, 'tolist') else list(res.boxes.cls)
                confs = res.boxes.conf.tolist() if hasattr(res.boxes.conf, 'tolist') else list(res.boxes.conf)
            except Exception:
                classes = []
                confs = []

            names = getattr(model, 'names', {})
            detection_items = []
            raw_detections = []
            for cls_id, conf, box in zip(classes, confs, res.boxes.xyxy.tolist() if hasattr(res.boxes, 'xyxy') else []):
                if float(conf) < DEFAULT_CONFIDENCE_THRESHOLD:
                    continue
                raw_name = names.get(int(cls_id), str(int(cls_id)))
                label = normalize_label(raw_name)
                counts = merge_counts(counts, label)
                total_conf += float(conf)
                total_boxes += 1
                if len(box) >= 4:
                    x1, y1, x2, y2 = [float(v) for v in box[:4]]
                    centroid = [(x1 + x2) / 2.0, (y1 + y2) / 2.0]
                else:
                    centroid = [0.0, 0.0]
                raw_detections.append({
                    'raw_label': raw_name,
                    'label': label,
                    'confidence': float(conf),
                    'bbox': [x1, y1, x2, y2],
                    'centroid': centroid,
                })

            tracks = tracker.update(raw_detections)
            detections['counts'] = counts
            detections['face_matches'] = face_matches
            detections['face_counts'] = face_counts
            detections['entry_count'] = tracker.entry_count
            detections['exit_count'] = tracker.exit_count
            detections['threat'] = round((total_conf / max(1, total_boxes)), 3) if total_boxes > 0 else 0.0
            detections['tracks'] = [
                {
                    'track_id': track.track_id,
                    'label': track.label,
                    'raw_label': track.label,
                    'bbox': track.bbox,
                    'centroid': track.centroid,
                    'speed': round(track.speed, 2),
                    'direction': [round(track.direction[0], 2), round(track.direction[1], 2)],
                    'zone': track.zone,
                    'trajectory': track.trajectory[-10:]
                }
                for track in tracks
            ]
            detections['raw_detections'] = raw_detections
            print('detector emitted detections ->', detections)
            _maybe_trigger_clip(clip_recorder, camera_id, detections, face_alerts)
            if detection_callback is not None:
                detection_callback(detections)
            await sio.emit('detections', detections)
            for alert in face_alerts:
                await sio.emit('alert', alert)
        except Exception as exc:
            print('detector error', exc)
            await sio.emit('detections', detections)
            continue
