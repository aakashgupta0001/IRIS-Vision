"""Live audio capture and dataset-trained sound classification.

The classifier intentionally has no scikit-learn dependency.  It builds a
robust prototype (median feature vector) for each folder in ``archive`` and
uses a distance threshold calibrated from the training clips.  This makes the
model small, quick to load, and suitable for the live one-second audio chunks.
"""

import asyncio
import datetime
import hashlib
import math
import os
from collections import deque
from pathlib import Path
import queue
from typing import Optional

import numpy as np

try:
    import sounddevice as sd
except Exception:
    sd = None

try:
    import librosa
except Exception:
    librosa = None


DATASET_ROOT = Path(os.getenv("AUDIO_DATASET_PATH", Path(__file__).resolve().parent.parent / "archive"))
MODEL_PATH = Path(os.getenv("AUDIO_MODEL_PATH", Path(__file__).resolve().parent / "audio_model.npz"))
MODEL_VERSION = "2"
# A balanced representative sample is enough for prototype training and avoids
# holding up live monitoring while hundreds of near-duplicate clips load.
MAX_TRAINING_CLIPS_PER_CLASS = max(2, int(os.getenv("AUDIO_TRAINING_CLIPS_PER_CLASS", "24")))
_model: Optional[dict] = None


def _feature_vector(y: np.ndarray, sr: int) -> np.ndarray:
    """Return stable MFCC and spectral features for one clip/chunk."""
    y = np.asarray(y, dtype=np.float32).flatten()
    if y.size == 0:
        return np.zeros(35, dtype=np.float32)
    y = y - np.mean(y)
    peak = np.max(np.abs(y))
    if peak > 0:
        y = y / peak

    if librosa is None:
        # Kept only so microphone status still works when optional ML audio
        # support is absent.  Training requires librosa.
        rms = np.sqrt(np.mean(y ** 2))
        zcr = np.mean(np.abs(np.diff(np.signbit(y))))
        return np.array([rms, zcr] + [0.0] * 33, dtype=np.float32)

    n_fft = min(1024, max(256, 2 ** int(math.floor(math.log2(max(256, y.size))))))
    hop = max(64, n_fft // 4)
    mfcc = librosa.feature.mfcc(y=y, sr=sr, n_mfcc=16, n_fft=n_fft, hop_length=hop)
    centroid = librosa.feature.spectral_centroid(y=y, sr=sr, n_fft=n_fft, hop_length=hop)
    bandwidth = librosa.feature.spectral_bandwidth(y=y, sr=sr, n_fft=n_fft, hop_length=hop)
    rolloff = librosa.feature.spectral_rolloff(y=y, sr=sr, n_fft=n_fft, hop_length=hop)
    zcr = librosa.feature.zero_crossing_rate(y, frame_length=n_fft, hop_length=hop)
    rms = librosa.feature.rms(y=y, frame_length=n_fft, hop_length=hop)
    # mean/std MFCCs capture each weapon's spectral signature while the five
    # spectral summaries help distinguish impulsive and automatic fire.
    return np.concatenate((
        np.mean(mfcc, axis=1), np.std(mfcc, axis=1),
        [np.mean(centroid) / sr, np.mean(bandwidth) / sr,
         np.mean(rolloff) / sr, np.mean(zcr), np.mean(rms)],
    )).astype(np.float32)


def compute_audio_features(y: np.ndarray, sr: int):
    vector = _feature_vector(y, sr)
    y = np.asarray(y, dtype=np.float32).flatten()
    peak = float(np.max(np.abs(y))) if y.size else 0.0
    if librosa is not None and y.size:
        centroid = float(vector[-5] * sr)
        bandwidth = float(vector[-4] * sr)
        rolloff = float(vector[-3] * sr)
        zcr = float(vector[-2])
        rms = float(vector[-1])
        mfcc = np.round(vector[:16].tolist(), 3)
        try:
            flatness = float(np.mean(librosa.feature.spectral_flatness(y=y)))
        except Exception:
            flatness = 0.0
    else:
        rms = float(np.sqrt(np.mean(y ** 2))) if y.size else 0.0
        centroid = bandwidth = rolloff = flatness = 0.0
        zcr = float(np.mean(np.abs(np.diff(np.signbit(y))))) if y.size else 0.0
        mfcc = []
    # Peak/RMS ratio: near 1 for sustained tones (sirens, alarms, vocals), high
    # for sharp impulsive transients (gunshots, explosions, glass breaking).
    crest = peak / rms if rms > 1e-6 else 0.0
    return {
        "vector": vector, "mfcc": mfcc, "centroid": centroid, "rms": rms,
        "bandwidth": bandwidth, "rolloff": rolloff, "flatness": flatness,
        "zcr": zcr, "crest": crest,
    }


def _dataset_signature(root: Path) -> str:
    digest = hashlib.sha256(MODEL_VERSION.encode())
    for path in sorted(root.glob("*/*.wav")):
        stat = path.stat()
        digest.update(str(path.relative_to(root)).encode())
        digest.update(f"{stat.st_size}:{stat.st_mtime_ns}".encode())
    return digest.hexdigest()


def train_audio_classifier(dataset_root: Path = DATASET_ROOT, model_path: Path = MODEL_PATH) -> Optional[dict]:
    """Build/load one prototype per labeled dataset folder.

    The cached model is invalidated automatically when clips are added,
    removed, or changed.  Corrupt/unreadable files are skipped.
    """
    global _model
    if librosa is None or not dataset_root.is_dir():
        return None
    signature = _dataset_signature(dataset_root)
    try:
        saved = np.load(model_path, allow_pickle=False)
        if str(saved["signature"].item()) == signature:
            _model = {key: saved[key] for key in ("labels", "centers", "scale", "thresholds")}
            return _model
    except (OSError, KeyError, ValueError):
        pass

    labels, centers, scales, thresholds = [], [], [], []
    for class_dir in sorted(path for path in dataset_root.iterdir() if path.is_dir()):
        vectors = []
        clips = sorted(class_dir.glob("*.wav"))
        if len(clips) > MAX_TRAINING_CLIPS_PER_CLASS:
            indices = np.linspace(0, len(clips) - 1, MAX_TRAINING_CLIPS_PER_CLASS, dtype=int)
            clips = [clips[index] for index in indices]
        for clip in clips:
            try:
                y, sr = librosa.load(clip, sr=16000, mono=True)
                if y.size >= 256:
                    vectors.append(_feature_vector(y, sr))
            except Exception as exc:
                print(f"audio: skipped unreadable training clip {clip.name}: {exc}")
        if len(vectors) < 2:
            continue
        samples = np.asarray(vectors, dtype=np.float32)
        center = np.median(samples, axis=0)
        # MAD is resilient to clips with a different recording gain/background.
        scale = np.maximum(np.median(np.abs(samples - center), axis=0) * 1.4826, 0.05)
        distances = np.sqrt(np.mean(((samples - center) / scale) ** 2, axis=1))
        labels.append(class_dir.name)
        centers.append(center)
        scales.append(scale)
        # Permit nearly all seen variations but reject clearly unrelated audio.
        thresholds.append(max(float(np.percentile(distances, 95) * 1.35), 1.0))

    if not labels:
        return None
    _model = {
        "labels": np.asarray(labels), "centers": np.asarray(centers),
        "scale": np.asarray(scales), "thresholds": np.asarray(thresholds),
    }
    try:
        np.savez_compressed(model_path, signature=signature, **_model)
    except OSError as exc:
        print(f"audio: could not cache trained model: {exc}")
    print(f"audio: trained classifier with {len(labels)} classes from {dataset_root}")
    return _model


def classify_audio(features: dict):
    """Classify a live chunk; return silence/unknown when evidence is weak."""
    rms = features.get("rms", 0.0)
    if rms < 0.008:
        return "silence", 0.0
    if _model is None or "vector" not in features:
        return "unknown_sound", 0.0
    vector = np.asarray(features["vector"], dtype=np.float32)
    distances = np.sqrt(np.mean(((_model["centers"] - vector) / _model["scale"]) ** 2, axis=1))
    index = int(np.argmin(distances))
    distance, threshold = float(distances[index]), float(_model["thresholds"][index])
    if distance > threshold:
        return "unknown_sound", round(max(0.0, 1.0 - distance / (threshold * 2)), 2)
    confidence = max(0.05, min(0.99, 1.0 - distance / (threshold * 1.15)))
    return str(_model["labels"][index]), round(confidence, 2)


# --- Heuristic detectors for classes with no labeled training data --------
#
# Only "gunshot" (via the weapon WAV dataset above) is backed by a trained
# model.  Glass breaking, explosions, screams, alarms and sirens have no
# labeled clips anywhere in this project, so these use hand-picked acoustic
# heuristics (energy, spectral centroid/flatness, transient sharpness, and
# for alarm/siren a short rolling window to see the sound over several
# seconds) instead of a classifier.  They are a reasonable approximation,
# not a substitute for a properly trained/validated model, and will likely
# need threshold tuning against real recordings from the target environment.

LOUD_RMS = 0.05
TRANSIENT_CREST_MIN = 4.0      # sharp attack/decay: gunshot, explosion, glass
VOCAL_CENTROID_RANGE = (400.0, 3000.0)
VOCAL_FLATNESS_MAX = 0.35      # low flatness = tonal/harmonic (voice), not noise
GLASS_CENTROID_MIN = 3000.0
GLASS_ZCR_MIN = 0.15
GLASS_FLATNESS_MIN = 0.35      # broadband/noisy shatter, not tonal
EXPLOSION_RMS_MIN = 0.15
EXPLOSION_CENTROID_MAX = 900.0  # bass-heavy blast

HISTORY_SECONDS = 8             # rolling window used for alarm/siren patterns
SIREN_CENTROID_RANGE = (500.0, 1800.0)
SIREN_FLATNESS_MAX = 0.3
SIREN_SWEEP_MIN_HZ = 150.0      # min centroid excursion to call it a "sweep"
ALARM_MIN_CYCLES = 2            # loud/quiet/loud.. transitions inside the window


def classify_single_chunk(features: dict):
    """One-shot heuristics for impulsive/vocal sounds that don't need history."""
    rms = features.get("rms", 0.0)
    if rms < 0.008:
        return None, 0.0
    centroid = features.get("centroid", 0.0)
    flatness = features.get("flatness", 0.0)
    zcr = features.get("zcr", 0.0)
    crest = features.get("crest", 0.0)

    if rms >= EXPLOSION_RMS_MIN and centroid <= EXPLOSION_CENTROID_MAX and crest >= TRANSIENT_CREST_MIN:
        return "explosion", round(min(0.95, 0.5 + rms), 2)

    if centroid >= GLASS_CENTROID_MIN and zcr >= GLASS_ZCR_MIN and crest >= TRANSIENT_CREST_MIN and flatness >= GLASS_FLATNESS_MIN:
        return "glass_break", round(min(0.9, 0.4 + zcr), 2)

    is_vocal_band = VOCAL_CENTROID_RANGE[0] <= centroid <= VOCAL_CENTROID_RANGE[1]
    if is_vocal_band and flatness <= VOCAL_FLATNESS_MAX and crest < TRANSIENT_CREST_MIN:
        if rms >= 0.12:
            return "scream_like", round(min(0.9, 0.4 + rms), 2)
        if rms >= LOUD_RMS:
            return "shout", round(min(0.85, 0.3 + rms), 2)

    if rms >= LOUD_RMS:
        return "loud_noise", round(min(0.7, 0.2 + rms), 2)

    return None, 0.0


def classify_window_pattern(history: "deque"):
    """Alarm/siren heuristics that need several seconds of chunks to recognize
    a repeating (alarm) or sweeping (siren) pattern rather than a single sound."""
    if len(history) < 4:
        return None, 0.0

    tonal = [h for h in history if h["rms"] >= 0.02 and h["flatness"] <= SIREN_FLATNESS_MAX]
    if len(tonal) >= max(4, len(history) // 2):
        centroids = [h["centroid"] for h in tonal]
        in_band = sum(SIREN_CENTROID_RANGE[0] <= c <= SIREN_CENTROID_RANGE[1] for c in centroids)
        sweep = max(centroids) - min(centroids)
        if in_band >= len(centroids) * 0.6 and sweep >= SIREN_SWEEP_MIN_HZ:
            return "siren_like", round(min(0.9, 0.4 + sweep / 2000.0), 2)

    loud_flags = [h["rms"] >= LOUD_RMS for h in history]
    transitions = sum(1 for i in range(1, len(loud_flags)) if loud_flags[i] != loud_flags[i - 1])
    if transitions >= ALARM_MIN_CYCLES * 2 and any(loud_flags):
        return "alarm_like", round(min(0.85, 0.3 + transitions * 0.1), 2)

    return None, 0.0


STREAM_WARMUP_CHUNKS = 2


async def audio_loop(sio, sample_rate: int = 16000, chunk_seconds: float = 1.0, audio_callback=None):
    if sd is None:
        print("audio: sounddevice not available; audio capture disabled")
        while True:
            status_payload = {"available": False, "message": "audio capture unavailable"}
            await sio.emit("audio_status", status_payload)
            if audio_callback is not None:
                audio_callback(status_payload)
            await asyncio.sleep(5.0)
        return

    loop = asyncio.get_running_loop()
    period = max(0.5, chunk_seconds)
    blocksize = int(sample_rate * chunk_seconds)
    audio_queue: "queue.Queue" = queue.Queue(maxsize=4)
    history: "deque" = deque(maxlen=max(4, int(HISTORY_SECONDS / period)))

    def _on_audio(indata, frames, time_info, status):
        if status:
            print("audio: stream status", status)
        try:
            audio_queue.put_nowait(indata.copy())
        except queue.Full:
            try:
                audio_queue.get_nowait()
                audio_queue.put_nowait(indata.copy())
            except queue.Empty:
                pass
            except queue.Full:
                pass

    while True:
        stream = None
        try:
            print("audio: opening persistent input stream, starting microphone capture")
            stream = await loop.run_in_executor(None, lambda: sd.InputStream(
                samplerate=sample_rate, channels=1, dtype="float32", blocksize=blocksize, callback=_on_audio))
            await loop.run_in_executor(None, stream.start)
            for _ in range(STREAM_WARMUP_CHUNKS):
                try:
                    await loop.run_in_executor(None, lambda: audio_queue.get(timeout=chunk_seconds * 4))
                except queue.Empty:
                    break
            while True:
                try:
                    frames = await loop.run_in_executor(None, lambda: audio_queue.get(timeout=chunk_seconds * 4))
                except queue.Empty:
                    continue
                y = np.asarray(frames).flatten()
                if y.size == 0:
                    await asyncio.sleep(period)
                    continue
                features = compute_audio_features(y, sample_rate)
                history.append({
                    "rms": features.get("rms", 0.0), "centroid": features.get("centroid", 0.0),
                    "flatness": features.get("flatness", 0.0),
                })

                # Priority: (1) sounds only recognizable over several seconds
                # (alarm/siren patterns), (2) the WAV-trained gunshot model —
                # the one class with real labeled data, so it outranks the
                # single-chunk heuristics below, (3) one-shot heuristics for
                # the classes with no training data at all.
                weapon_labels = set(_model["labels"].tolist()) if _model is not None else set()
                class_label, confidence = classify_window_pattern(history)
                if class_label is None:
                    class_label, confidence = classify_audio(features)
                    if class_label in ("silence", "unknown_sound"):
                        heuristic_label, heuristic_confidence = classify_single_chunk(features)
                        if heuristic_label is not None:
                            class_label, confidence = heuristic_label, heuristic_confidence

                is_weapon_match = class_label in weapon_labels
                event_type = "gunshot" if is_weapon_match else class_label
                notable = class_label not in ("silence", "unknown_sound", "loud_noise")
                status_payload = {"available": True, "time": datetime.datetime.utcnow().isoformat(),
                    "rms": round(features.get("rms", 0.0), 4), "centroid": round(features.get("centroid", 0.0), 2),
                    "event_type": event_type, "confidence": confidence}
                if is_weapon_match:
                    status_payload["weapon_type"] = class_label
                await sio.emit("audio_status", status_payload)
                if audio_callback is not None:
                    audio_callback(status_payload)
                if notable and confidence >= 0.35:
                    event_payload = {"time": status_payload["time"], "event": event_type,
                        "confidence": confidence, "rms": status_payload["rms"], "centroid": status_payload["centroid"]}
                    if is_weapon_match:
                        event_payload["weapon_type"] = class_label
                    await sio.emit("audio_event", event_payload)
        except Exception as exc:
            print("audio loop error:", exc)
            status_payload = {"available": False, "message": str(exc)}
            await sio.emit("audio_status", status_payload)
            if audio_callback is not None:
                audio_callback(status_payload)
            await asyncio.sleep(2.0)
        finally:
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
