"""Classify a WAV file without requiring microphone capture.

Example:
    python test_audio_classifier.py "..\\archive\\AK-47\\1 (1).wav"
"""

import argparse
from pathlib import Path

import librosa

from audio import classify_audio, compute_audio_features, train_audio_classifier


def main() -> None:
    parser = argparse.ArgumentParser(description="Test the dataset-trained sound classifier")
    parser.add_argument("audio_file", type=Path, help="WAV/MP3/FLAC file to classify")
    args = parser.parse_args()
    if not args.audio_file.is_file():
        raise SystemExit(f"Audio file not found: {args.audio_file}")
    model = train_audio_classifier()
    if model is None:
        raise SystemExit("No model was trained. Check AUDIO_DATASET_PATH and librosa installation.")
    y, sr = librosa.load(args.audio_file, sr=16000, mono=True)
    features = compute_audio_features(y, sr)
    label, confidence = classify_audio(features)
    print(f"File: {args.audio_file}")
    print(f"Detected sound: {label}")
    print(f"Confidence: {confidence:.0%}")
    print(f"RMS: {features['rms']:.4f}; spectral centroid: {features['centroid']:.0f} Hz")


if __name__ == "__main__":
    main()
