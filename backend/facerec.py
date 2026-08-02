import asyncio
import base64
import datetime
import json
import os
import uuid
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from auth import get_current_active_user

router = APIRouter()

STORE_PATH = os.path.join(os.path.dirname(__file__), 'face_store.json')
MODELS_DIR = os.path.join(os.path.dirname(__file__), 'models')
YUNET_MODEL_PATH = os.path.join(MODELS_DIR, 'face_detection_yunet_2023mar.onnx')
SFACE_MODEL_PATH = os.path.join(MODELS_DIR, 'face_recognition_sface_2021dec.onnx')
_store_lock = asyncio.Lock()

SUPPORTED_CATEGORIES = {'employee', 'vip', 'watchlist'}

try:
    import face_recognition
    FACE_RECOGNITION_AVAILABLE = True
except Exception:
    FACE_RECOGNITION_AVAILABLE = False

CASCADE_PATH = cv2.data.haarcascades + 'haarcascade_frontalface_default.xml'
_face_cascade = cv2.CascadeClassifier(CASCADE_PATH)

# OpenCV's YuNet + SFace pair creates a real 128-D identity embedding.  It is
# substantially more reliable than the old grayscale-histogram fallback.
SFACE_AVAILABLE = False
_yunet = None
_sface = None
if os.path.exists(YUNET_MODEL_PATH) and os.path.exists(SFACE_MODEL_PATH):
    try:
        _yunet = cv2.FaceDetectorYN_create(YUNET_MODEL_PATH, '', (320, 320), 0.75, 0.3, 5000)
        _sface = cv2.FaceRecognizerSF_create(SFACE_MODEL_PATH, '')
        SFACE_AVAILABLE = True
    except Exception as exc:
        print('face recognition: could not load OpenCV SFace models:', exc)


def _sface_detections(frame):
    if not SFACE_AVAILABLE or frame is None or frame.size == 0:
        return []
    height, width = frame.shape[:2]
    try:
        _yunet.setInputSize((width, height))
        _, detections = _yunet.detect(frame)
        return [] if detections is None else [row.astype(np.float32) for row in detections]
    except Exception:
        return []


def _sface_encoding(frame, detection):
    try:
        aligned = _sface.alignCrop(frame, detection)
        return _sface.feature(aligned).flatten().astype(float).tolist()
    except Exception:
        return None


def _sface_match(encoding, faces):
    if not encoding:
        return None, 0.0
    candidate = np.asarray(encoding, dtype=np.float32)
    best_face, best_similarity = None, -1.0
    for face in faces:
        if face.get('encoding_type') != 'opencv_sface' or not face.get('encoding'):
            continue
        known = np.asarray(face['encoding'], dtype=np.float32)
        if known.shape != candidate.shape:
            continue
        similarity = float(np.dot(known, candidate) / max(np.linalg.norm(known) * np.linalg.norm(candidate), 1e-6))
        if similarity > best_similarity:
            best_face, best_similarity = face, similarity
    # OpenCV documents 0.363 as the baseline SFace cosine threshold. A slightly
    # higher value avoids casual false matches while accepting normal pose/light changes.
    return (best_face, best_similarity) if best_similarity >= 0.40 else (None, max(best_similarity, 0.0))


def _default_store() -> Dict[str, Any]:
    return {'faces': [], 'attendance': []}


def _ensure_store() -> None:
    if not os.path.exists(STORE_PATH):
        with open(STORE_PATH, 'w', encoding='utf-8') as f:
            json.dump(_default_store(), f, indent=2, default=str)


def _read_store() -> Dict[str, Any]:
    _ensure_store()
    with open(STORE_PATH, 'r', encoding='utf-8') as f:
        store = json.load(f)
    # Keep stores created by earlier versions compatible.
    store.setdefault('faces', [])
    store.setdefault('attendance', [])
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


class FaceRegister(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    category: str = Field('employee', description='employee, vip, or watchlist')
    image_base64: str = Field(..., description='Base64-encoded JPEG/PNG image containing a single face')
    description: Optional[str] = None


class FaceOut(BaseModel):
    id: str
    name: str
    category: str
    description: Optional[str] = None
    created_at: datetime.datetime
    updated_at: datetime.datetime
    image_base64: Optional[str] = None
    has_encoding: bool = False
    recognition_method: str = 'opencv_histogram'


class AttendanceOut(BaseModel):
    id: str
    face_id: str
    name: str
    camera_id: Optional[str] = None
    checked_in_at: datetime.datetime


def _normalize_category(category: str) -> str:
    normalized = category.strip().lower()
    if normalized not in SUPPORTED_CATEGORIES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'Unsupported face category: {category}')
    return normalized


def _decode_image(image_base64: str) -> Optional[Any]:
    try:
        if image_base64.startswith('data:image'):
            image_base64 = image_base64.split(',', 1)[1]
        raw = base64.b64decode(image_base64)
        arr = np.frombuffer(raw, np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        return img
    except Exception:
        return None


def _face_locations(frame) -> List[Tuple[int, int, int, int]]:
    if FRAME_IS_NONE := frame is None:
        return []
    if FACE_RECOGNITION_AVAILABLE:
        try:
            rgb = frame[..., ::-1]
            locations = face_recognition.face_locations(rgb)
            if locations:
                return locations
        except Exception:
            pass

    if frame is None:
        return []

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    faces = _face_cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(60, 60))
    return [(y, x + w, y + h, x) for (x, y, w, h) in faces]


def _face_encodings(frame, face_locations: List[Tuple[int, int, int, int]]) -> List[List[float]]:
    if not FACE_RECOGNITION_AVAILABLE or frame is None:
        return []
    try:
        rgb = frame[..., ::-1]
        return face_recognition.face_encodings(rgb, face_locations)
    except Exception:
        return []


def _fallback_encoding(frame, location: Tuple[int, int, int, int]) -> Optional[List[float]]:
    """Lightweight OpenCV embedding used when dlib/face_recognition is unavailable.

    It is intentionally conservative and works best for enrollment and camera frames
    from the same camera.  Installing face_recognition upgrades matching automatically.
    """
    if frame is None:
        return None
    top, right, bottom, left = location
    height, width = frame.shape[:2]
    top, right, bottom, left = max(0, top), min(width, right), min(height, bottom), max(0, left)
    crop = frame[top:bottom, left:right]
    if crop.size == 0:
        return None
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    gray = cv2.equalizeHist(cv2.resize(gray, (64, 64)))
    hist = cv2.calcHist([gray], [0], None, [64], [0, 256]).flatten()
    norm = float(np.linalg.norm(hist))
    return (hist / norm).astype(float).tolist() if norm else None


def _face_name_for_encoding(encoding: List[float], faces: List[Dict[str, Any]], tolerance: float = 0.55) -> Optional[Dict[str, Any]]:
    if not FACE_RECOGNITION_AVAILABLE or not encoding:
        return None
    known_faces = [face for face in faces if face.get('encoding') and face.get('encoding_type', 'face_recognition') == 'face_recognition']
    known_encodings = [face['encoding'] for face in known_faces]
    known_ids = [face['id'] for face in known_faces]
    if not known_encodings:
        return None
    distances = face_recognition.face_distance(known_encodings, encoding)
    best_index = int(np.argmin(distances))
    if distances[best_index] <= tolerance:
        matched_id = known_ids[best_index]
        return next((face for face in faces if face['id'] == matched_id), None)
    return None


def _fallback_face_for_encoding(encoding: List[float], faces: List[Dict[str, Any]]) -> Tuple[Optional[Dict[str, Any]], float]:
    if not encoding:
        return None, 0.0
    candidate = np.asarray(encoding, dtype=np.float32)
    best_face, best_similarity = None, -1.0
    for face in faces:
        if face.get('encoding_type') != 'opencv_histogram' or not face.get('encoding'):
            continue
        known = np.asarray(face['encoding'], dtype=np.float32)
        if known.shape != candidate.shape:
            continue
        similarity = float(np.dot(known, candidate) / max(np.linalg.norm(known) * np.linalg.norm(candidate), 1e-6))
        if similarity > best_similarity:
            best_face, best_similarity = face, similarity
    # A high threshold prevents a visually different person being labelled as known.
    return (best_face, best_similarity) if best_similarity >= 0.90 else (None, max(best_similarity, 0.0))


def _format_face(face: Dict[str, Any]) -> FaceOut:
    return FaceOut(
        id=face['id'],
        name=face['name'],
        category=face.get('category', 'unknown'),
        description=face.get('description'),
        created_at=datetime.datetime.fromisoformat(face['created_at']),
        updated_at=datetime.datetime.fromisoformat(face['updated_at']),
        image_base64=face.get('image_base64'),
        has_encoding=bool(face.get('encoding')),
        recognition_method=face.get('encoding_type', 'face_recognition')
    )


async def _find_face(face_id: str) -> Optional[Dict[str, Any]]:
    store = await load_store()
    return next((entry for entry in store['faces'] if entry['id'] == face_id), None)


async def _save_face(face: Dict[str, Any]) -> None:
    store = await load_store()
    existing = await _find_face(face['id'])
    if existing:
        store['faces'] = [f if f['id'] != face['id'] else face for f in store['faces']]
    else:
        store['faces'].append(face)
    await save_store(store)


async def _remove_face(face_id: str) -> None:
    store = await load_store()
    store['faces'] = [f for f in store['faces'] if f['id'] != face_id]
    await save_store(store)


@router.get('/', response_model=List[FaceOut])
async def list_faces(current_user: Dict[str, Any] = Depends(get_current_active_user)):
    store = await load_store()
    return [_format_face(face) for face in store['faces']]


@router.post('/', response_model=FaceOut, status_code=status.HTTP_201_CREATED)
async def register_face(face_data: FaceRegister, current_user: Dict[str, Any] = Depends(get_current_active_user)):
    if not face_data.name.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Face name required')
    category = _normalize_category(face_data.category)
    image = _decode_image(face_data.image_base64)
    if image is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Invalid base64 image')

    sface_detections = _sface_detections(image)
    if SFACE_AVAILABLE:
        if len(sface_detections) == 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='No clear face found in the uploaded image')
        if len(sface_detections) > 1:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Please upload an image containing only one person')
        encoding = [_sface_encoding(image, sface_detections[0])]
        encoding_type = 'opencv_sface'
    else:
        locations = _face_locations(image)
        if len(locations) == 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='No face found in the uploaded image')
        if len(locations) > 1:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Please upload an image containing only one person')
        encoding = _face_encodings(image, locations)
        encoding_type = 'face_recognition' if encoding else 'opencv_histogram'
        if not encoding:
            fallback = _fallback_encoding(image, locations[0])
            encoding = [fallback]
    if not encoding or not encoding[0]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Could not extract face features from the image')
    now = datetime.datetime.utcnow().isoformat()
    face_record = {
        'id': str(uuid.uuid4()),
        'name': face_data.name.strip(),
        'category': category,
        'description': face_data.description,
        'image_base64': face_data.image_base64,
        'encoding': encoding[0].tolist() if hasattr(encoding[0], 'tolist') else encoding[0],
        'encoding_type': encoding_type,
        'created_at': now,
        'updated_at': now,
    }
    await _save_face(face_record)
    return _format_face(face_record)


@router.delete('/{face_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_face(face_id: str, current_user: Dict[str, Any] = Depends(get_current_active_user)):
    face = await _find_face(face_id)
    if not face:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Face not found')
    await _remove_face(face_id)


async def get_registered_faces() -> List[Dict[str, Any]]:
    store = await load_store()
    return store['faces']


def upgrade_stored_face_encodings() -> int:
    """Migrate registrations made with the unreliable histogram fallback."""
    if not SFACE_AVAILABLE:
        return 0
    store = _read_store()
    upgraded = 0
    for face in store['faces']:
        if face.get('encoding_type') == 'opencv_sface':
            continue
        image = _decode_image(face.get('image_base64', ''))
        detections = _sface_detections(image)
        if len(detections) != 1:
            continue
        encoding = _sface_encoding(image, detections[0])
        if encoding:
            face['encoding'] = encoding
            face['encoding_type'] = 'opencv_sface'
            face['updated_at'] = datetime.datetime.utcnow().isoformat()
            upgraded += 1
    if upgraded:
        _write_store(store)
    return upgraded


async def recognize_faces(frame, tolerance: float = 0.55) -> List[Dict[str, Any]]:
    faces = await get_registered_faces()
    if SFACE_AVAILABLE:
        results = []
        for detection in _sface_detections(frame):
            encoding = _sface_encoding(frame, detection)
            record, similarity = _sface_match(encoding, faces)
            x, y, width, height = detection[:4]
            label = record['name'] if record else 'UNKNOWN'
            results.append({
                'label': label, 'category': record.get('category', 'unknown') if record else 'unknown',
                'bbox': [float(x), float(y), float(x + width), float(y + height)],
                'confidence': round(similarity, 3),
                'location': [int(x), int(y), int(x + width), int(y + height)],
                'face_id': record['id'] if record else None,
            })
        return results
    locations = _face_locations(frame)
    if not locations:
        return []

    encodings = _face_encodings(frame, locations)
    results = []
    for idx, location in enumerate(locations):
        record = None
        similarity = 0.0
        if idx < len(encodings) and FACE_RECOGNITION_AVAILABLE:
            record = _face_name_for_encoding(encodings[idx], faces, tolerance=tolerance)
            similarity = 1.0 if record else 0.0
        if not record:
            fallback = _fallback_encoding(frame, location)
            record, similarity = _fallback_face_for_encoding(fallback or [], faces)
        if record:
            label = record['name']
            category = record.get('category', 'unknown')
        else:
            label = 'UNKNOWN'
            category = 'unknown'

        top, right, bottom, left = location
        results.append({
            'label': label,
            'category': category,
            'bbox': [float(left), float(top), float(right), float(bottom)],
            'confidence': round(similarity if record else 0.5, 3),
            'location': [int(left), int(top), int(right), int(bottom)],
            'face_id': record['id'] if record else None
        })
    return results


async def record_employee_attendance(matches: List[Dict[str, Any]], camera_id: Optional[str]) -> List[Dict[str, Any]]:
    """Record one check-in per employee per UTC day and return new check-ins."""
    employee_matches = [m for m in matches if m.get('category') == 'employee' and m.get('face_id')]
    if not employee_matches:
        return []
    today = datetime.datetime.utcnow().date().isoformat()
    now = datetime.datetime.utcnow().isoformat()
    async with _store_lock:
        store = await asyncio.to_thread(_read_store)
        recorded_ids = {entry['face_id'] for entry in store['attendance'] if entry.get('checked_in_at', '').startswith(today)}
        new_entries = []
        for match in employee_matches:
            if match['face_id'] in recorded_ids:
                continue
            entry = {
                'id': str(uuid.uuid4()), 'face_id': match['face_id'], 'name': match['label'],
                'camera_id': camera_id, 'checked_in_at': now,
            }
            store['attendance'].append(entry)
            new_entries.append(entry)
            recorded_ids.add(match['face_id'])
        if new_entries:
            await asyncio.to_thread(_write_store, store)
    return new_entries


@router.get('/attendance', response_model=List[AttendanceOut])
async def list_attendance(date: Optional[str] = None, current_user: Dict[str, Any] = Depends(get_current_active_user)):
    store = await load_store()
    entries = store['attendance']
    if date:
        entries = [entry for entry in entries if entry.get('checked_in_at', '').startswith(date)]
    return [AttendanceOut(**{**entry, 'checked_in_at': datetime.datetime.fromisoformat(entry['checked_in_at'])}) for entry in reversed(entries)]
