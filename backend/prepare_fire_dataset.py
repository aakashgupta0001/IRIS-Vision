"""Convert supplied Pascal-VOC fire annotations into a compact YOLO dataset."""

from __future__ import annotations

import random
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SOURCE_ROOT = PROJECT_ROOT / "archive (4)"
OUTPUT_ROOT = Path(__file__).resolve().parent / "data" / "fire_yolo"


def _find_image(filename: str) -> Path | None:
    return next((p for p in SOURCE_ROOT.rglob(filename) if p.suffix.lower() in {".jpg", ".jpeg", ".png"}), None)


def _yolo_lines(annotation: ET.Element) -> list[str]:
    size = annotation.find("size")
    if size is None:
        return []
    width, height = float(size.findtext("width", "0")), float(size.findtext("height", "0"))
    if width <= 0 or height <= 0:
        return []
    lines = []
    for obj in annotation.findall("object"):
        # Supplied annotations contain fire only; keep class 0 stable.
        if obj.findtext("name", "").strip().lower() != "fire":
            continue
        box = obj.find("bndbox")
        if box is None:
            continue
        xmin, ymin = max(0, float(box.findtext("xmin", "0"))), max(0, float(box.findtext("ymin", "0")))
        xmax, ymax = min(width, float(box.findtext("xmax", "0"))), min(height, float(box.findtext("ymax", "0")))
        if xmax > xmin and ymax > ymin:
            lines.append(f"0 {(xmin + xmax) / (2 * width):.6f} {(ymin + ymax) / (2 * height):.6f} {(xmax - xmin) / width:.6f} {(ymax - ymin) / height:.6f}")
    return lines


def main() -> None:
    annotations = sorted((SOURCE_ROOT / "Annotations" / "Annotations").glob("*.xml"))
    samples = []
    for xml_path in annotations:
        annotation = ET.parse(xml_path).getroot()
        image = _find_image(annotation.findtext("filename", ""))
        labels = _yolo_lines(annotation)
        if image and labels:
            samples.append((image, labels))
    if len(samples) < 2:
        raise SystemExit("Need two or more valid labeled fire images")
    random.Random(42).shuffle(samples)
    split = max(1, round(len(samples) * .8))
    for subset, entries in (("train", samples[:split]), ("val", samples[split:])):
        images, labels = OUTPUT_ROOT / "images" / subset, OUTPUT_ROOT / "labels" / subset
        shutil.rmtree(images, ignore_errors=True)
        shutil.rmtree(labels, ignore_errors=True)
        images.mkdir(parents=True); labels.mkdir(parents=True)
        for index, (image, lines) in enumerate(entries):
            stem = f"fire_{index:04d}"
            shutil.copy2(image, images / f"{stem}{image.suffix.lower()}")
            (labels / f"{stem}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    yaml_path = OUTPUT_ROOT / "data.yaml"
    yaml_path.write_text(f"path: {OUTPUT_ROOT.as_posix()}\ntrain: images/train\nval: images/val\nnames:\n  0: fire\n", encoding="utf-8")
    print(f"Prepared {len(samples)} labeled fire images ({split} train, {len(samples) - split} validation): {yaml_path}")


if __name__ == "__main__":
    main()
