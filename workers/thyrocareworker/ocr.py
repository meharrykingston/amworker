import os
import re
from typing import Dict, List

try:
    import cv2
except Exception:  # pragma: no cover
    cv2 = None

try:
    import pytesseract
except Exception:  # pragma: no cover
    pytesseract = None


def ocr_available() -> bool:
    return bool(cv2 and pytesseract)


def _prepare_variants(image_path: str) -> List:
    if not cv2:
        return []

    image = cv2.imread(image_path)
    if image is None:
        return []

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    enlarged = cv2.resize(gray, None, fx=1.8, fy=1.8, interpolation=cv2.INTER_CUBIC)
    blurred = cv2.GaussianBlur(enlarged, (3, 3), 0)
    _, thresh = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    adaptive = cv2.adaptiveThreshold(
        enlarged,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        31,
        11,
    )
    return [enlarged, thresh, adaptive]


def extract_text(image_path: str) -> str:
    if not ocr_available() or not os.path.exists(image_path):
        return ""

    variants = _prepare_variants(image_path)
    chunks = []
    for image in variants:
        try:
            text = pytesseract.image_to_string(image, config="--oem 3 --psm 6")
        except Exception:
            text = ""
        if text:
            chunks.append(text)

    deduped = []
    seen = set()
    for line in "\n".join(chunks).splitlines():
        cleaned = " ".join(line.split())
        if not cleaned:
            continue
        if cleaned in seen:
            continue
        seen.add(cleaned)
        deduped.append(cleaned)
    return "\n".join(deduped)


def extract_text_boxes(image_path: str) -> List[Dict]:
    if not ocr_available() or not os.path.exists(image_path):
        return []

    image = cv2.imread(image_path) if cv2 else None
    if image is None:
        return []

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    enlarged = cv2.resize(gray, None, fx=1.8, fy=1.8, interpolation=cv2.INTER_CUBIC)
    data = pytesseract.image_to_data(enlarged, config="--oem 3 --psm 6", output_type=pytesseract.Output.DICT)

    boxes = []
    scale = 1.8
    total = len(data.get("text", []))
    for idx in range(total):
        text = " ".join((data["text"][idx] or "").split())
        if not text:
            continue
        try:
            conf = float(data["conf"][idx])
        except Exception:
            conf = -1
        if conf < 20:
            continue
        boxes.append(
            {
                "text": text,
                "left": data["left"][idx] / scale,
                "top": data["top"][idx] / scale,
                "width": data["width"][idx] / scale,
                "height": data["height"][idx] / scale,
                "conf": conf,
            }
        )
    return boxes


def group_boxes_into_lines(boxes: List[Dict]) -> List[Dict]:
    if not boxes:
        return []

    sorted_boxes = sorted(boxes, key=lambda b: (round(b["top"] / 18), b["left"]))
    lines: List[List[Dict]] = []
    for box in sorted_boxes:
        placed = False
        for line in lines:
            avg_top = sum(item["top"] for item in line) / len(line)
            avg_height = sum(item["height"] for item in line) / len(line)
            if abs(box["top"] - avg_top) <= max(12, avg_height * 0.7):
                line.append(box)
                placed = True
                break
        if not placed:
            lines.append([box])

    grouped = []
    for line in lines:
        line = sorted(line, key=lambda b: b["left"])
        text = " ".join(item["text"] for item in line)
        text = re.sub(r"\s+", " ", text).strip()
        grouped.append(
            {
                "text": text,
                "left": min(item["left"] for item in line),
                "top": min(item["top"] for item in line),
                "right": max(item["left"] + item["width"] for item in line),
                "bottom": max(item["top"] + item["height"] for item in line),
            }
        )
    return grouped
