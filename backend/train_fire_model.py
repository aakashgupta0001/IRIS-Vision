"""Fine-tune a low-latency YOLOv8 nano fire detector from the supplied data."""

from pathlib import Path
from ultralytics import YOLO
from prepare_fire_dataset import OUTPUT_ROOT, main as prepare_dataset


def main() -> None:
    dataset_yaml = OUTPUT_ROOT / "data.yaml"
    if not dataset_yaml.exists():
        prepare_dataset()
    # Transfer learning is markedly more reliable than training 100 images from scratch.
    YOLO("yolov8n.pt").train(data=str(dataset_yaml), epochs=30, imgsz=640, batch=8,
                              cache="disk", patience=8, workers=2, project="runs/fire", name="v1")
    best = Path("runs/fire/v1/weights/best.pt")
    if best.exists():
        print(f"Training complete. Set VISION_MODEL_PATH={best.resolve()}")


if __name__ == "__main__":
    main()
