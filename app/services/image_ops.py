import math
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Dict, List, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ..config import DEFAULT_JPEG_QUALITY
from ..schemas import CropCoordinate, DetectedPanel

# Cache up to 3 recently decoded RGB sheet images keyed by (resolved_path, mtime_ns, size)
# so confirming 9-30 crops in a row does not re-decompress a huge PNG from disk on every step.
_SHEET_CACHE: "OrderedDict[Tuple[str, int, int], Image.Image]" = OrderedDict()
_SHEET_CACHE_LOCK = threading.Lock()
_MAX_CACHED_SHEETS = 3


def _load_cached_rgb_sheet(sheet_path: Path) -> Image.Image:
    resolved = str(sheet_path.resolve())
    st = sheet_path.stat()
    key = (resolved, st.st_mtime_ns, st.st_size)
    with _SHEET_CACHE_LOCK:
        cached = _SHEET_CACHE.get(key)
        if cached is not None:
            _SHEET_CACHE.move_to_end(key)
            return cached

    with Image.open(sheet_path) as img:
        rgb = img.convert("RGB")
        rgb.load()

    with _SHEET_CACHE_LOCK:
        # Remove any stale entries for the same file path after a sheet replacement
        for k in [k for k in _SHEET_CACHE if k[0] == resolved and k != key]:
            _SHEET_CACHE.pop(k, None)
        _SHEET_CACHE[key] = rgb
        _SHEET_CACHE.move_to_end(key)
        while len(_SHEET_CACHE) > _MAX_CACHED_SHEETS:
            _SHEET_CACHE.popitem(last=False)
        return rgb


def get_image_dimensions(image_path: Path) -> Tuple[int, int]:
    with Image.open(image_path) as img:
        return img.size


def compute_dhash(img: Image.Image, hash_size: int = 8) -> str:
    """Compute a 64-bit difference hash for duplicate image detection."""
    gray = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    pixels = np.asarray(gray, dtype=np.int16)
    diff = pixels[:, 1:] > pixels[:, :-1]
    bits = 0
    for val in diff.flatten():
        bits = (bits << 1) | int(bool(val))
    return f"{bits:016x}"


def crop_and_save_panel(
    sheet_path: Path,
    dest_path: Path,
    coords: CropCoordinate,
    quality: int = DEFAULT_JPEG_QUALITY,
) -> Tuple[int, int, str]:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    rgb = _load_cached_rgb_sheet(sheet_path)
    w, h = rgb.size
    left = max(0, min(w - 1, round(coords.x * w)))
    top = max(0, min(h - 1, round(coords.y * h)))
    right = max(left + 1, min(w, round((coords.x + coords.width) * w)))
    bottom = max(top + 1, min(h, round((coords.y + coords.height) * h)))

    cropped = rgb.crop((left, top, right, bottom))
    cropped.save(dest_path, format="JPEG", quality=quality)
    phash = compute_dhash(cropped)
    return cropped.width, cropped.height, phash


def uniform_grid_panels(
    expected_count: int,
    cols: int,
    rows: int,
    margin_ratio: float = 0.02,
) -> List[DetectedPanel]:
    panels: List[DetectedPanel] = []
    cell_w = 1.0 / cols
    cell_h = 1.0 / rows
    pad_x = cell_w * margin_ratio
    pad_y = cell_h * margin_ratio

    for idx in range(expected_count):
        r = idx // cols
        c = idx % cols
        if r >= rows:
            r = rows - 1
        x = max(0.0, min(0.99, c * cell_w + pad_x))
        y = max(0.0, min(0.99, r * cell_h + pad_y))
        w = min(1.0 - x, max(0.02, cell_w - 2 * pad_x))
        h = min(1.0 - y, max(0.02, cell_h - 2 * pad_y))
        panels.append(
            DetectedPanel(
                panel_index=idx + 1,
                step_number=idx + 1,
                coords=CropCoordinate(
                    x=round(x, 6),
                    y=round(y, 6),
                    width=round(w, 6),
                    height=round(h, 6),
                ),
                confidence=0.75,
            )
        )
    return panels


def detect_panels_opencv(
    sheet_path: Path,
    expected_count: int,
    cols: int,
    rows: int,
) -> Tuple[str, List[DetectedPanel]]:
    """Detect panel bounding boxes in a multi-panel sheet using OpenCV contours, with grid fallback."""
    img = cv2.imread(str(sheet_path))
    if img is None:
        return "grid_fallback", uniform_grid_panels(expected_count, cols, rows)

    img_h, img_w = img.shape[:2]
    total_area = img_w * img_h
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    # Detect bright gutters (common in storyboard sheets) or strong panel edges
    # Try threshold for white/light borders separating darker panels
    _, bright_mask = cv2.threshold(gray, 238, 255, cv2.THRESH_BINARY_INV)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    cleaned = cv2.morphologyEx(bright_mask, cv2.MORPH_OPEN, kernel, iterations=1)

    contours, _ = cv2.findContours(cleaned, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    min_panel_area = total_area / max(expected_count * 4.5, 16.0)
    max_panel_area = total_area * 0.85

    boxes: List[Tuple[int, int, int, int]] = []
    for cnt in contours:
        x, y, w, h = cv2.boundingRect(cnt)
        area = w * h
        if min_panel_area <= area <= max_panel_area and w > 30 and h > 30:
            boxes.append((x, y, w, h))

    # If bright-border strategy didn't match expected count closely, try Canny edge contours
    if len(boxes) < max(2, int(expected_count * 0.6)):
        blurred = cv2.GaussianBlur(gray, (5, 5), 0)
        edges = cv2.Canny(blurred, 30, 120)
        dilated = cv2.dilate(edges, kernel, iterations=2)
        contours2, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        boxes2: List[Tuple[int, int, int, int]] = []
        for cnt in contours2:
            x, y, w, h = cv2.boundingRect(cnt)
            area = w * h
            if min_panel_area <= area <= max_panel_area and w > 30 and h > 30:
                boxes2.append((x, y, w, h))
        if len(boxes2) > len(boxes):
            boxes = boxes2

    # Deduplicate overlapping boxes
    boxes = _non_max_suppress(boxes, iou_thresh=0.4)

    if len(boxes) >= expected_count:
        # Sort top-to-bottom in row bands, then left-to-right
        row_tol = max(20, int(img_h / max(rows * 2, 4)))
        boxes_sorted = _sort_grid_boxes(boxes[: max(expected_count, len(boxes))], row_tol)
        chosen = boxes_sorted[:expected_count]
        panels: List[DetectedPanel] = []
        for idx, (x, y, w, h) in enumerate(chosen, start=1):
            panels.append(
                DetectedPanel(
                    panel_index=idx,
                    step_number=idx,
                    coords=CropCoordinate(
                        x=round(max(0.0, x / img_w), 6),
                        y=round(max(0.0, y / img_h), 6),
                        width=round(min(1.0, w / img_w), 6),
                        height=round(min(1.0, h / img_h), 6),
                    ),
                    confidence=0.92,
                )
            )
        return "opencv_contours", panels

    return "grid_fallback", uniform_grid_panels(expected_count, cols, rows)


def _sort_grid_boxes(boxes: List[Tuple[int, int, int, int]], row_tol: int) -> List[Tuple[int, int, int, int]]:
    by_y = sorted(boxes, key=lambda b: b[1])
    rows_grouped: List[List[Tuple[int, int, int, int]]] = []
    for box in by_y:
        if not rows_grouped:
            rows_grouped.append([box])
        else:
            avg_y = sum(b[1] for b in rows_grouped[-1]) / len(rows_grouped[-1])
            if abs(box[1] - avg_y) <= row_tol:
                rows_grouped[-1].append(box)
            else:
                rows_grouped.append([box])
    ordered: List[Tuple[int, int, int, int]] = []
    for row in rows_grouped:
        ordered.extend(sorted(row, key=lambda b: b[0]))
    return ordered


def _non_max_suppress(boxes: List[Tuple[int, int, int, int]], iou_thresh: float = 0.4) -> List[Tuple[int, int, int, int]]:
    if not boxes:
        return []
    boxes_sorted = sorted(boxes, key=lambda b: b[2] * b[3], reverse=True)
    kept: List[Tuple[int, int, int, int]] = []
    for b in boxes_sorted:
        bx1, by1, bw, bh = b
        bx2, by2 = bx1 + bw, by1 + bh
        overlap = False
        for k in kept:
            kx1, ky1, kw, kh = k
            kx2, ky2 = kx1 + kw, ky1 + kh
            ix1, iy1 = max(bx1, kx1), max(by1, ky1)
            ix2, iy2 = min(bx2, kx2), min(by2, ky2)
            iw, ih = max(0, ix2 - ix1), max(0, iy2 - iy1)
            inter = iw * ih
            union = bw * bh + kw * kh - inter
            if union > 0 and inter / union > iou_thresh:
                overlap = True
                break
        if not overlap:
            kept.append(b)
    return kept


def render_clean_storyboard_sheet(
    dest_path: Path,
    recipe_name: str,
    category: str,
    steps: List[Dict],
    cols: int,
    rows: int,
    panel_w: int = 360,
    panel_h: int = 360,
    gap: int = 20,
) -> Tuple[int, int]:
    """Generate a clean, distinct multi-panel storyboard sheet PNG for sample data & testing."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    sheet_w = cols * panel_w + (cols + 1) * gap
    sheet_h = rows * panel_h + (rows + 1) * gap

    img = Image.new("RGB", (sheet_w, sheet_h), (247, 247, 245))
    draw = ImageDraw.Draw(img)

    palette_by_cat = {
        "goal": [(232, 240, 234), (82, 116, 93), (212, 185, 118)],
        "avoid": [(245, 234, 232), (168, 72, 62), (112, 68, 56)],
        "original": [(235, 239, 235), (65, 86, 72), (190, 158, 112)],
    }
    bg_tint, accent, pan_color = palette_by_cat.get(category, palette_by_cat["goal"])

    try:
        font_title = ImageFont.truetype("arial.ttf", 18)
        font_body = ImageFont.truetype("arial.ttf", 14)
        font_small = ImageFont.truetype("arial.ttf", 12)
    except Exception:
        font_title = ImageFont.load_default()
        font_body = ImageFont.load_default()
        font_small = ImageFont.load_default()

    for idx, step in enumerate(steps):
        r = idx // cols
        c = idx % cols
        x0 = gap + c * (panel_w + gap)
        y0 = gap + r * (panel_h + gap)
        x1 = x0 + panel_w
        y1 = y0 + panel_h

        # Panel background + border
        draw.rectangle([x0, y0, x1, y1], fill=bg_tint, outline=(190, 196, 188), width=3)

        # Header strip inside panel
        draw.rectangle([x0, y0, x1, y0 + 38], fill=accent)
        snum = step["step_number"]
        header_txt = f"Step {snum:02d} · {category.upper()}"
        draw.text((x0 + 12, y0 + 10), header_txt, fill=(255, 255, 255), font=font_title)

        # Culinary visual illustration (pan/bowl/texture variations unique per step!)
        cx = x0 + panel_w // 2
        cy = y0 + 150
        radius = 74 - (idx % 3) * 6
        draw.ellipse([cx - radius - 14, cy - radius - 14, cx + radius + 14, cy + radius + 14], fill=(224, 226, 220), outline=(140, 145, 138), width=3)
        # Inner food tone shifts slightly per step so perceptual hashes are distinct
        food_r = max(40, min(245, pan_color[0] - (idx * 7) % 50 + (15 if category == "goal" else -25 if category == "avoid" else 0)))
        food_g = max(35, min(240, pan_color[1] - (idx * 9) % 55))
        food_b = max(30, min(230, pan_color[2] - (idx * 5) % 45))
        draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=(food_r, food_g, food_b), outline=(120, 100, 80), width=2)

        # Distinct speckles / stir marks per step so every panel is visually unique
        for k in range(6 + (idx % 5)):
            ang = (idx * 0.9 + k * 1.1)
            px = int(cx + math.cos(ang) * (radius * 0.55) * ((k % 3 + 1) / 3))
            py = int(cy + math.sin(ang) * (radius * 0.55) * (((k + 1) % 3 + 1) / 3))
            dot_color = (60, 42, 34) if category == "avoid" else (240, 225, 180)
            draw.ellipse([px - 5, py - 5, px + 5, py + 5], fill=dot_color)

        # Step title & caption preserved inside panel
        title_txt = (step.get("title") or "")[:30]
        draw.text((x0 + 14, y0 + 250), title_txt, fill=(41, 47, 44), font=font_title)

        field_key = "goal_text" if category == "goal" else "avoid_text" if category == "avoid" else "original_process_text"
        snippet = (step.get(field_key) or "").replace("\n", " ")[:48]
        draw.text((x0 + 14, y0 + 280), snippet, fill=(80, 88, 84), font=font_body)
        draw.text((x0 + 14, y1 - 26), recipe_name[:28], fill=(110, 118, 114), font=font_small)

    img.save(dest_path, format="PNG")
    return sheet_w, sheet_h
