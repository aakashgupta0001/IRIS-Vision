from typing import Any, Dict

import numpy as np


def clamp(value: float, minimum: float = 0.0, maximum: float = 1.0) -> float:
    return max(minimum, min(maximum, value))


class KalmanSensorFusion:
    """Kalman-filter based fusion of audio and video metrics.

    This module maintains a lightweight state estimate for video threat
    and audio confidence, then emits an overall fused alert score.
    """

    def __init__(self):
        self.state = np.array([0.0, 0.0], dtype=float)
        self.P = np.eye(2, dtype=float) * 0.1
        self.F = np.eye(2, dtype=float)
        self.Q = np.diag([1e-3, 1e-3])
        self.H_detection = np.array([[1.0, 0.0], [0.0, 0.0]], dtype=float)
        self.H_audio = np.array([[0.0, 0.0], [0.0, 1.0]], dtype=float)
        self.R_detection = np.diag([0.05, 1e6])
        self.R_audio = np.diag([1e6, 0.05])
        self.latest_audio: Dict[str, Any] = {
            'available': False,
            'event_type': 'silence',
            'confidence': 0.0
        }
        self.latest_detections: Dict[str, Any] = {
            'counts': {},
            'threat': 0.0,
            'tracks': []
        }

    def _predict(self) -> None:
        self.state = self.F @ self.state
        self.P = self.F @ self.P @ self.F.T + self.Q

    def _update(self, z: np.ndarray, H: np.ndarray, R: np.ndarray) -> None:
        y = z - H @ self.state
        S = H @ self.P @ H.T + R
        K = self.P @ H.T @ np.linalg.inv(S)
        self.state = self.state + K @ y
        self.P = (np.eye(2) - K @ H) @ self.P

    def update_detections(self, detections: Dict[str, Any]) -> Dict[str, Any]:
        self.latest_detections = {**self.latest_detections, **(detections or {})}
        threat = float(self.latest_detections.get('threat', 0.0) or 0.0)
        self._predict()
        self._update(np.array([threat, 0.0], dtype=float), self.H_detection, self.R_detection)
        return self._compute_fusion()

    def update_audio(self, audio_status: Dict[str, Any]) -> Dict[str, Any]:
        self.latest_audio = {**self.latest_audio, **(audio_status or {})}
        confidence = float(self.latest_audio.get('confidence', 0.0) or 0.0)
        self._predict()
        self._update(np.array([0.0, confidence], dtype=float), self.H_audio, self.R_audio)
        return self._compute_fusion()

    def _compute_fusion(self) -> Dict[str, Any]:
        threat_est = clamp(float(self.state[0]))
        audio_est = clamp(float(self.state[1]))
        audio_event = self.latest_audio.get('event_type', 'silence')
        counts = self.latest_detections.get('counts', {}) or {}

        audio_alert = self.latest_audio.get('available', False) and audio_event != 'silence' and audio_est >= 0.2
        video_alert = threat_est >= 0.35

        if audio_alert and video_alert:
            label = 'combined_alert'
            source = 'both'
        elif video_alert:
            label = 'video_alert'
            source = 'video'
        elif audio_alert:
            label = 'audio_alert'
            source = 'audio'
        else:
            label = 'normal'
            source = 'none'

        score = clamp(threat_est * 0.6 + audio_est * 0.4)
        object_count = sum(int(v) for v in counts.values())
        reason = 'No significant audio or video event detected.'
        if label == 'combined_alert':
            reason = f"Audio event {audio_event} and video threat {threat_est:.2f} detected."
        elif label == 'video_alert':
            reason = f"Video threat {threat_est:.2f} detected with {object_count} object(s)."
        elif label == 'audio_alert':
            reason = f"Audio event {audio_event} detected with confidence {audio_est:.2f}."

        return {
            'label': label,
            'source': source,
            'score': round(score, 3),
            'reason': reason,
            'audio_event': audio_event,
            'audio_confidence': round(audio_est, 3),
            'detection_threat': round(threat_est, 3),
            'object_count': object_count,
            'counts': counts
        }
