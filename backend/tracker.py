import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import numpy as np


def _zone_for_centroid(centroid: List[float], cutline: float = 180.0) -> str:
    if centroid[1] < cutline:
        return 'top'
    return 'bottom'


@dataclass
class Track:
    track_id: int
    label: str
    bbox: List[float]
    centroid: List[float]
    last_update: float
    disappeared: int = 0
    trajectory: List[List[float]] = field(default_factory=list)
    speed: float = 0.0
    direction: List[float] = field(default_factory=lambda: [0.0, 0.0])
    zone: str = ''
    prev_zone: Optional[str] = None
    lost_time: Optional[float] = None

    def __post_init__(self):
        self.zone = _zone_for_centroid(self.centroid)
        self.prev_zone = self.zone

    def update(self, bbox: List[float], centroid: List[float], timestamp: float) -> None:
        dt = max(timestamp - self.last_update, 1e-3)
        dx = centroid[0] - self.centroid[0]
        dy = centroid[1] - self.centroid[1]
        self.speed = float(np.hypot(dx, dy) / dt)
        self.direction = [float(dx / dt), float(dy / dt)]
        self.bbox = bbox
        self.centroid = centroid
        self.last_update = timestamp
        self.prev_zone = self.zone
        self.zone = _zone_for_centroid(centroid)
        self.trajectory.append(centroid)
        self.disappeared = 0


class SimpleTracker:
    def __init__(self, max_disappeared: int = 10, max_distance: float = 120.0):
        self.next_id = 1
        self.tracks: Dict[int, Track] = {}
        self.inactive_tracks: Dict[int, Track] = {}
        self.max_disappeared = max_disappeared
        self.max_distance = max_distance
        self.entry_count: Dict[str, int] = {}
        self.exit_count: Dict[str, int] = {}

    def register(self, label: str, bbox: List[float], centroid: List[float], timestamp: float) -> None:
        track = Track(
            track_id=self.next_id,
            label=label,
            bbox=bbox,
            centroid=centroid,
            last_update=timestamp,
            trajectory=[centroid],
        )
        self.tracks[self.next_id] = track
        self.next_id += 1

    def deregister(self, track_id: int, timestamp: float) -> None:
        if track_id in self.tracks:
            track = self.tracks[track_id]
            track.lost_time = timestamp
            self.inactive_tracks[track_id] = track
            del self.tracks[track_id]

    def _record_zone_transition(self, track: Track) -> None:
        if track.prev_zone and track.prev_zone != track.zone:
            if track.prev_zone == 'top' and track.zone == 'bottom':
                self.entry_count[track.label] = self.entry_count.get(track.label, 0) + 1
            elif track.prev_zone == 'bottom' and track.zone == 'top':
                self.exit_count[track.label] = self.exit_count.get(track.label, 0) + 1

    def _recover_track(self, det: Dict, timestamp: float) -> bool:
        for track_id, track in list(self.inactive_tracks.items()):
            if track.label != det['label']:
                continue
            if timestamp - (track.lost_time or 0.0) > self.max_disappeared:
                del self.inactive_tracks[track_id]
                continue
            distance = np.linalg.norm(np.array(track.centroid, dtype=float) - np.array(det['centroid'], dtype=float))
            if distance < self.max_distance:
                track.update(det['bbox'], det['centroid'], timestamp)
                self._record_zone_transition(track)
                self.tracks[track_id] = track
                del self.inactive_tracks[track_id]
                return True
        return False

    def update(self, detections: List[Dict], timestamp: float = None) -> List[Track]:
        if timestamp is None:
            timestamp = time.time()

        if len(detections) == 0:
            for track in list(self.tracks.values()):
                track.disappeared += 1
                if track.disappeared > self.max_disappeared:
                    self.deregister(track.track_id, timestamp)
            return list(self.tracks.values())

        if len(self.tracks) == 0:
            for det in detections:
                recovered = self._recover_track(det, timestamp)
                if not recovered:
                    self.register(det['label'], det['bbox'], det['centroid'], timestamp)
            return list(self.tracks.values())

        track_ids = list(self.tracks.keys())
        track_centroids = np.array([self.tracks[track_id].centroid for track_id in track_ids], dtype=float)
        det_centroids = np.array([det['centroid'] for det in detections], dtype=float)

        distance_matrix = np.linalg.norm(track_centroids[:, None, :] - det_centroids[None, :, :], axis=2)
        assignments = []
        for i in range(distance_matrix.shape[0]):
            for j in range(distance_matrix.shape[1]):
                assignments.append((i, j, float(distance_matrix[i, j])))
        assignments.sort(key=lambda x: x[2])

        matched_tracks = set()
        matched_detections = set()

        for track_index, det_index, dist in assignments:
            if track_index in matched_tracks or det_index in matched_detections:
                continue
            track_id = track_ids[track_index]
            track = self.tracks[track_id]
            det = detections[det_index]
            if track.label != det['label']:
                continue
            if dist > self.max_distance:
                continue
            track.update(det['bbox'], det['centroid'], timestamp)
            self._record_zone_transition(track)
            matched_tracks.add(track_index)
            matched_detections.add(det_index)

        unmatched_tracks = set(range(len(track_ids))) - matched_tracks
        unmatched_detections = set(range(len(detections))) - matched_detections

        for track_index in unmatched_tracks:
            track_id = track_ids[track_index]
            track = self.tracks[track_id]
            track.disappeared += 1
            if track.disappeared > self.max_disappeared:
                self.deregister(track_id, timestamp)

        for det_index in unmatched_detections:
            det = detections[det_index]
            recovered = self._recover_track(det, timestamp)
            if not recovered:
                self.register(det['label'], det['bbox'], det['centroid'], timestamp)

        return list(self.tracks.values())
