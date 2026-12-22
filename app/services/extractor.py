import re
from pathlib import Path
from typing import Dict, List, Tuple

import fitz  # PyMuPDF
from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from PIL import Image
import pytesseract


UNIT_WORDS = {
    "cup", "cups", "tbsp", "tablespoon", "tablespoons", "tsp", "teaspoon", "teaspoons",
    "g", "gm", "gms", "gram", "grams", "kg", "kgs", "ml", "l", "liter", "liters", "litre", "litres",
    "piece", "pieces", "pcs", "pc", "medium", "small", "large", "pinch", "handful",
    "clove", "cloves", "sprig", "sprigs", "inch", "stalk", "stalks", "leaf", "leaves",
    "slice", "slices", "nos", "no", "drop", "drops", "oz", "lb", "lbs", "bunch", "packet",
}

ING_HEADER_WORDS = {
    "ingredient", "ingredients", "item", "items", "material", "materials",
    "quantity", "qty", "amount", "unit", "units", "measure", "measurement", "name",
}

META_KEY_MAP = {
    "recipe name": "Recipe name",
    "recipe": "Recipe name",
    "dish name": "Recipe name",
    "dish": "Recipe name",
    "title": "Recipe name",
    "name": "Recipe name",
    "category": "Category",
    "cuisine": "Category",
    "course": "Category",
    "total time": "Total time",
    "cooking time": "Total time",
    "cook time": "Total time",
    "prep time": "Total time",
    "preparation time": "Total time",
    "time taken": "Total time",
    "time required": "Total time",
    "total duration": "Total time",
    "duration": "Total time",
    "time": "Total time",
}


def extract_raw_text(file_path: Path) -> Tuple[str, str]:
    """Extract text from PDF, DOCX, or plain text. Returns (text, method)."""
    suffix = file_path.suffix.lower()
    if suffix == ".pdf":
        return _extract_pdf(file_path)
    if suffix in (".docx", ".doc"):
        return _extract_docx(file_path), "python-docx"
    if suffix in (".txt", ".md"):
        return file_path.read_text(encoding="utf-8", errors="ignore"), "plaintext"
    raise ValueError(f"Unsupported file format: {suffix}. Please upload a PDF or DOCX file.")


def _clean_rows(raw_rows: List[List]) -> List[List[str]]:
    cleaned: List[List[str]] = []
    for row in raw_rows:
        cells = [
            " ".join(str(c).split())
            for c in (row or [])
            if c is not None
        ]
        if any(c.strip() for c in cells):
            cleaned.append([c.strip() for c in cells])
    return cleaned


def _classify_and_format_table(raw_rows: List[List]) -> List[str]:
    """Classify a Word/PDF table as metadata, steps, or ingredients and emit clean structured lines."""
    rows = _clean_rows(raw_rows)
    if not rows:
        return []

    first_row_low = [c.lower().strip(":.") for c in rows[0]]
    joined_first = " ".join(first_row_low)

    # 1. Check if it's a Steps table (header mentions step AND goal/avoid/process)
    has_step_hdr = any(h in ("step", "steps", "step no", "step number", "no") or "step" in h for h in first_row_low)
    has_section_hdr = any(k in joined_first for k in ("goal", "avoid", "process", "expected", "instruction"))
    if has_step_hdr and has_section_hdr and len(rows) >= 2:
        col_map: Dict[str, int] = {}
        for idx, h in enumerate(first_row_low):
            if "step" in h and "step" not in col_map:
                col_map["step"] = idx
            elif "title" in h or "name" in h or "action" in h:
                col_map.setdefault("title", idx)
            elif "time" in h or "duration" in h:
                col_map.setdefault("time", idx)
            elif "goal" in h or "expected" in h:
                col_map.setdefault("goal", idx)
            elif "avoid" in h or "mistake" in h:
                col_map.setdefault("avoid", idx)
            elif "process" in h or "original" in h or "instruction" in h or "method" in h:
                col_map.setdefault("original", idx)

        out: List[str] = ["Instructions:"]
        for r_idx, row in enumerate(rows[1:], start=1):
            def cell(key: str) -> str:
                i = col_map.get(key)
                return row[i] if i is not None and i < len(row) else ""

            s_raw = cell("step")
            m_num = re.search(r"\d+", s_raw)
            s_num = int(m_num.group(0)) if m_num else r_idx
            title = cell("title") or (re.sub(r"^\d+[\.\-\s]*", "", s_raw).strip() if s_raw else f"Step {s_num:02d}")
            out.append(f"Step {s_num:02d} — {title}")
            if cell("time"):
                out.append(f"Time: {cell('time')}")
            if cell("goal"):
                out.append(f"Goal: {cell('goal')}")
            if cell("avoid"):
                out.append(f"Avoid: {cell('avoid')}")
            if cell("original"):
                out.append(f"Original Process: {cell('original')}")
        return out

    # 2. Check if it's a Key-Value Metadata Table (e.g. Recipe Name | Upma, Total Time | 20 mins)
    if all(len([c for c in r if c]) <= 2 for r in rows):
        meta_matches = sum(
            1 for r in rows if r and r[0].lower().strip(":.") in META_KEY_MAP
        )
        if meta_matches >= 1 and meta_matches >= len(rows) / 2:
            out = []
            for r in rows:
                non_empty = [c for c in r if c]
                if len(non_empty) >= 2:
                    key_norm = non_empty[0].lower().strip(":.")
                    mapped = META_KEY_MAP.get(key_norm, non_empty[0].strip(":"))
                    out.append(f"{mapped}: {non_empty[1]}")
            return out

    # 3. Ingredient Table (with or without explicit header row!)
    is_header_row = any(
        w in first_row_low
        for w in ("ingredient", "ingredients", "item", "items", "material", "materials", "quantity", "qty", "amount", "unit")
    )

    # Guard: a 1-column table without an ingredient header is often just a bordered heading or instruction box
    if not is_header_row and all(len([c for c in r if c]) <= 1 for r in rows):
        flat_lines = [r[0] for r in rows if r and r[0]]
        looks_like_non_ing = any(
            re.match(
                r"^(?:instructions?|cooking\s*instructions?|steps?|cooking\s*steps?|method|directions?|procedure|step\s*\d+|goal|avoid|original|2d\s*scaling|total\s*(?:steps|time)|note)\b",
                ln,
                re.I,
            )
            or ln.rstrip().endswith(":")
            for ln in flat_lines
        )
        if looks_like_non_ing:
            return flat_lines

    name_idx = None
    qty_idx = None
    unit_idx = None
    time_idx = None
    sno_idx = None

    if is_header_row:
        for idx, h in enumerate(first_row_low):
            if h in ("s.no", "sno", "sl", "sl.no", "no", "#"):
                sno_idx = idx
            elif any(k in h for k in ("ingredient", "item", "material", "name")):
                if name_idx is None:
                    name_idx = idx
            elif any(k in h for k in ("qty", "quantity", "amount", "measure")):
                if qty_idx is None:
                    qty_idx = idx
            elif "unit" in h:
                if unit_idx is None:
                    unit_idx = idx
            elif "time" in h or "duration" in h:
                if time_idx is None:
                    time_idx = idx
        data_rows = rows[1:]
    else:
        data_rows = rows

    out_ings: List[str] = ["[TABLE_INGREDIENTS_START]"]
    for row in data_rows:
        non_empty = [c for c in row if c]
        if not non_empty:
            continue
        first_cell_low = non_empty[0].lower().strip(":.")
        # Skip repeated header rows or divider rows inside multi-page tables
        if first_cell_low in ("ingredient", "ingredients", "item", "items", "s.no", "sl.no", "sno", "#", "name", "qty", "quantity", "unit"):
            continue
        if all(re.fullmatch(r"[-–—=_|*\s]+", c) for c in non_empty):
            continue
        # Skip section headings or instruction labels accidentally captured inside a table
        if re.match(
            r"^(?:instructions?|cooking\s*instructions?|cooking\s*steps?|steps|method|directions?|procedure|step\s*0*\d+|goal|avoid|original\s*process|notes?|tips?|2d\s*scaling)\b",
            first_cell_low,
        ) or (len(non_empty) == 1 and non_empty[0].rstrip().endswith(":")):
            continue

        if is_header_row and name_idx is not None:
            ing_name = row[name_idx] if name_idx < len(row) else ""
            qty_val = row[qty_idx] if (qty_idx is not None and qty_idx < len(row)) else ""
            unit_val = row[unit_idx] if (unit_idx is not None and unit_idx < len(row)) else ""
            time_val = row[time_idx] if (time_idx is not None and time_idx < len(row)) else ""
            if ing_name and not ing_name.rstrip().endswith(":"):
                if unit_idx is not None:
                    out_ings.append(f"[ING_ROW]\t{ing_name}\t{qty_val}\t{unit_val}")
                else:
                    out_ings.append(f"{ing_name} — {qty_val}".strip(" —") if qty_val else ing_name)
            if time_val:
                out_ings.append(f"[ING_TIME] {time_val}")
        else:
            # No explicit header row: strip leading serial number if col 0 is pure digits
            cells = list(non_empty)
            if len(cells) >= 3 and re.fullmatch(r"\d+\.?", cells[0]):
                cells = cells[1:]
            if len(cells) >= 3:
                # Check if last column looks like a cooking/prep time
                if re.search(r"\b(?:min|mins|minute|minutes|sec|secs|second|seconds|hr|hrs|hour|hours)\b", cells[-1], re.I):
                    out_ings.append(f"[ING_TIME] {cells[-1]}")
                    cells = cells[:-1]
            if len(cells) >= 3:
                out_ings.append(f"[ING_ROW]\t{cells[0]}\t{cells[1]}\t{' '.join(cells[2:])}")
            elif len(cells) == 2:
                out_ings.append(f"{cells[0]} — {cells[1]}")
            else:
                out_ings.append(cells[0])

    out_ings.append("[TABLE_INGREDIENTS_END]")
    return out_ings if len(out_ings) > 2 else []


def _extract_pdf(file_path: Path) -> Tuple[str, str]:
    doc = fitz.open(str(file_path))
    pages_text: List[str] = []
    for page in doc:
        tables = []
        try:
            finder = page.find_tables()
            tables = list(finder.tables) if finder and getattr(finder, "tables", None) else []
        except Exception:
            tables = []

        if not tables:
            text = page.get_text("text") or ""
            if text.strip():
                pages_text.append(text)
            continue

        table_rects = [fitz.Rect(t.bbox) for t in tables]
        items: List[Tuple[float, str]] = []

        for blk in page.get_text("blocks"):
            x0, y0, x1, y1, btxt, *_ = blk
            brect = fitz.Rect(x0, y0, x1, y1)
            inside_table = any(
                (brect & tr).get_area() > 0.4 * max(brect.get_area(), 1.0)
                for tr in table_rects
            )
            if not inside_table and str(btxt).strip():
                items.append((y0, str(btxt).strip()))

        for tbl in tables:
            row_lines = _classify_and_format_table(tbl.extract())
            if row_lines:
                items.append((tbl.bbox[1], "\n".join(row_lines)))

        items.sort(key=lambda pair: pair[0])
        page_combined = "\n".join(chunk for _, chunk in items).strip()
        if page_combined:
            pages_text.append(page_combined)

    combined = "\n".join(pages_text).strip()
    if len(combined) >= 40:
        return combined, "pymupdf"

    # OCR fallback for scanned PDFs without selectable text
    ocr_pages: List[str] = []
    for page in doc:
        pix = page.get_pixmap(dpi=200)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        try:
            ocr_text = pytesseract.image_to_string(img)
            if ocr_text.strip():
                ocr_pages.append(ocr_text)
        except Exception as exc:
            raise RuntimeError(
                "PDF has no selectable text and Tesseract OCR is not available on this system. "
                f"Install Tesseract OCR or upload a text-based PDF/DOCX. ({exc})"
            ) from exc
    return "\n".join(ocr_pages).strip(), "pymupdf+tesseract"


def _row_unique_cells(row) -> List[str]:
    """Extract cell text from a python-docx row while deduplicating horizontally merged cells."""
    seen_tc = set()
    cells: List[str] = []
    for cell in row.cells:
        tc_id = id(cell._tc)
        if tc_id in seen_tc:
            continue
        seen_tc.add(tc_id)
        cells.append(" ".join(cell.text.split()))
    return cells


def _extract_docx(file_path: Path) -> str:
    doc = Document(str(file_path))
    lines: List[str] = []

    # Check header if it contains recipe title/time
    for section in doc.sections:
        for para in section.header.paragraphs:
            t = para.text.strip()
            if t:
                lines.append(t)
        for tbl in section.header.tables:
            raw_rows = [_row_unique_cells(r) for r in tbl.rows]
            lines.extend(_classify_and_format_table(raw_rows))

    # Walk body children in exact document reading order
    first_heading_emitted = False
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, doc)
            t = para.text.strip()
            # Also inspect embedded textboxes inside the paragraph if any
            if not t:
                tx_texts = [
                    el.text.strip()
                    for el in child.xpath(".//w:txbxContent//w:t")
                    if el.text and el.text.strip()
                ]
                t = " ".join(tx_texts).strip()
            if t:
                style_name = (para.style.name or "").lower() if para.style else ""
                is_heading = style_name in ("title", "heading 1")
                is_section_kw = bool(
                    re.match(
                        r"^(?:ingredients?|instructions?|steps?|method|step\s*\d+|2d\s*scaling|image[\-\s]*sheet|production\s+notes?)\b",
                        t,
                        re.I,
                    )
                )
                if re.match(r"^recipe\s*name\s*[:\-—]", t, re.I):
                    first_heading_emitted = True
                if is_heading and not first_heading_emitted and not is_section_kw and ":" not in t and "—" not in t:
                    lines.append(f"Recipe name: {t}")
                    first_heading_emitted = True
                else:
                    lines.append(t)
        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc)
            raw_rows = [_row_unique_cells(r) for r in tbl.rows]
            lines.extend(_classify_and_format_table(raw_rows))

    return "\n".join(lines)


def _split_quantity_unit(qty_raw: str) -> Tuple[str, str]:
    qty_raw = qty_raw.strip()
    if not qty_raw or qty_raw in ("-", "—", "–", "N/A", "n/a"):
        return "", ""
    parts = qty_raw.split()
    # Handle "½ teaspoon, or to taste" or "¼ teaspoon (optional)" where unit word appears after numeric/fraction qty
    if len(parts) >= 2 and re.fullmatch(r"[\d\./½¼¾⅓⅔–\-]+", parts[0]):
        second_clean = parts[1].lower().strip(".,():;")
        if second_clean in UNIT_WORDS:
            return parts[0], " ".join(parts[1:]).strip()
    # Handle "as needed for deep-frying" / "to taste ..."
    if len(parts) >= 3 and f"{parts[0]} {parts[1]}".lower() in ("as needed", "to taste", "as required"):
        return f"{parts[0]} {parts[1]}", " ".join(parts[2:]).strip()
    if len(parts) >= 2 and parts[-1].lower().rstrip(".,") in UNIT_WORDS:
        return " ".join(parts[:-1]).strip(), parts[-1].strip()
    # Handle attached unit like "200g" or "100ml"
    m = re.match(r"^(\d+(?:[\./½¼¾⅓⅔]+\d*)?)\s*([A-Za-z]+)$", qty_raw)
    if m and m.group(2).lower() in UNIT_WORDS:
        return m.group(1), m.group(2)
    return qty_raw, ""


def _parse_ingredient_line(line: str) -> Dict[str, str]:
    cleaned = re.sub(r"^(?:[\-\*\u2022]+\s*|\d+[\.\)]\s+)", "", line).strip()
    if not cleaned:
        return {"name": "", "quantity": "", "unit": ""}

    # Handle markdown pipe rows copied into plain PDF/text
    if "|" in cleaned:
        cells = [c.strip() for c in cleaned.strip("|").split("|") if c.strip()]
        if not cells:
            return {"name": "", "quantity": "", "unit": ""}
        if cells[0].lower().strip(":.") in ("ingredient", "ingredients", "item", "items", "material", "name", "s.no", "sl.no", "#"):
            return {"name": "", "quantity": "", "unit": ""}
        if all(re.fullmatch(r"[-–—=_:\s]+", c) for c in cells):
            return {"name": "", "quantity": "", "unit": ""}
        if len(cells) >= 3 and re.fullmatch(r"\d+\.?", cells[0]):
            cells = cells[1:]
        if len(cells) >= 3:
            qty, unit = _split_quantity_unit(f"{cells[1]} {cells[2]}")
            return {"name": cells[0], "quantity": qty, "unit": unit}
        if len(cells) == 2:
            qty, unit = _split_quantity_unit(cells[1])
            return {"name": cells[0], "quantity": qty, "unit": unit}
        cleaned = cells[0]

    for sep in (" — ", " – ", " - ", " · ", ": ", "\t", "—", "–", "·"):
        if sep in cleaned:
            left, right = cleaned.split(sep, 1)
            qty, unit = _split_quantity_unit(right)
            return {"name": left.strip(), "quantity": qty, "unit": unit}

    m = re.match(r"^([A-Za-z][A-Za-z\s,/&()]+?)\s+(\d+(?:[\./½¼¾⅓⅔]+\d*)?(?:\s*[A-Za-z]+)?)$", cleaned)
    if m:
        qty, unit = _split_quantity_unit(m.group(2))
        return {"name": m.group(1).strip(), "quantity": qty, "unit": unit}

    return {"name": cleaned, "quantity": "", "unit": ""}


def _extract_duration_seconds(text: str) -> int:
    """Detect cooking duration mentioned in text (e.g. '1 hr 20 mins', '4-5 minutes', '30 seconds')."""
    if not text:
        return 0
    matches = re.findall(
        r"(\d+(?:\.\d+)?)\s*(?:(?:[-–—·]+|\bto\b)\s*\d+(?:\.\d+)?)?\s*(hours?|hrs?|hr|h|minutes?|mins?|min|m|seconds?|secs?|sec|s)\b",
        text,
        re.IGNORECASE,
    )
    if matches:
        total = 0
        for num_str, unit_raw in matches:
            val = float(num_str)
            u = unit_raw.lower()
            if u.startswith("h"):
                total += int(round(val * 3600))
            elif u.startswith("m"):
                total += int(round(val * 60))
            else:
                total += int(round(val))
        return total

    # Handle MM:SS or HH:MM:SS format
    m_clock = re.search(r"\b(\d{1,2}):(\d{2})(?::(\d{2}))?\b", text)
    if m_clock:
        a, b, c = int(m_clock.group(1)), int(m_clock.group(2)), m_clock.group(3)
        if c is not None:
            return a * 3600 + b * 60 + int(c)
        return a * 60 + b

    return 0


INGREDIENTS_HEADER_RE = re.compile(
    r"^(?:(?:required|recipe|main|key|all)\s+)?ingredients?"
    r"(?:\s*(?:&|and)\s*quantities?)?(?:\s+(?:list|table|required|needed|section))?"
    r"(?:\s*\(.*\))?\s*[:\-—]?$",
    re.IGNORECASE,
)

INSTRUCTIONS_HEADER_RE = re.compile(
    r"^(?:(?:cooking|recipe|preparation|detailed|structured|step[\-\s]by[\-\s]step)\s+)?"
    r"(?:instructions?|cooking\s*steps?|recipe\s*steps?|structured\s*steps?|steps|method|directions?|procedure)"
    r"(?:\s+(?:list|section|overview|guide|for\s+[^:]+))?(?:\s*\(.*\))?\s*[:\-—]?$",
    re.IGNORECASE,
)

NON_INGREDIENT_LINE_RE = re.compile(
    r"^(?:2d\s*scaling|total\s*(?:panels?|steps?|time)|suggested\s*grid|sheet\s*dimensions?|panels?\s*per\s*sheet|"
    r"image\s*sheets?|prompt\s*type|servings?|serves|yield|prep\s*note|notes?|tips?|equipment|utensils|"
    r"nutrition|storage|word\s*/\s*text\s*recipe|use\s+this\s+exact\s+structure|---\s*section|"
    r"image[\-\s]*sheet\s+production\s+notes?|production\s+notes?|panel\s+mapping)\b",
    re.IGNORECASE,
)

TRAILING_NOTES_HEADER_RE = re.compile(
    r"^(?:image[\-\s]*sheet\s+(?:production|generation|conversion)?\s*notes?|image\s+(?:production|generation|conversion|sheet)\s+notes?|"
    r"visual\s+(?:production|sheet)\s+notes?|production\s+notes?|2d\s+scaling\s+(?:notes?|summary|target)|"
    r"chef(?:'s)?\s+(?:notes?|tips?)|recipe\s+notes?|storage\s+(?:notes?|tips?)|serving\s+suggestions?|nutrition(?:\s+information)?)\s*[:\-—]?$",
    re.IGNORECASE,
)


def parse_recipe_text(raw_text: str, fallback_name: str = "Untitled Recipe") -> Dict:
    """Parse structured recipe fields (name, category, total_time, ingredients, steps with Goal/Avoid/Original Process)."""
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]

    recipe_name = ""
    category = "Breakfast"
    total_time_seconds = 0
    ing_table_time_seconds = 0
    ingredients: List[Dict[str, str]] = []
    steps: List[Dict] = []

    mode = "header"  # header | ingredients | steps
    in_table_ingredients = False
    current_step: Dict | None = None
    current_section: str | None = None  # goal | avoid | original

    step_header_re = re.compile(
        r"^(?:step\s*0*(\d+)|0*(\d+)\s*[\.\)])\s*(?:[—\-–:·]\s*)?(.*)$",
        re.IGNORECASE,
    )
    section_re = re.compile(
        r"^(goal|expected\s*version|expected\s*result|expected|avoid|mistakes?\s*to\s*avoid|original\s*process|original|process|method|actions?)\s*:\s*(.*)$",
        re.IGNORECASE,
    )

    def flush_step():
        nonlocal current_step
        if current_step is not None:
            steps.append(current_step)
            current_step = None

    for line in lines:
        low = line.lower()

        # Table ingredient markers emitted by _classify_and_format_table
        if line == "[TABLE_INGREDIENTS_START]":
            in_table_ingredients = True
            mode = "ingredients"
            current_section = None
            continue
        if line == "[TABLE_INGREDIENTS_END]":
            in_table_ingredients = False
            continue
        if line.startswith("[ING_TIME]"):
            ing_table_time_seconds += _extract_duration_seconds(line[10:])
            continue
        if line.startswith("[ING_ROW]\t"):
            cols_raw = line.split("\t")
            ing_name = cols_raw[1].strip() if len(cols_raw) > 1 else ""
            qty_val = cols_raw[2].strip() if len(cols_raw) > 2 else ""
            unit_val = cols_raw[3].strip() if len(cols_raw) > 3 else ""
            if ing_name:
                if not unit_val and qty_val:
                    qty_val, unit_val = _split_quantity_unit(qty_val)
                ingredients.append({"name": ing_name, "quantity": qty_val, "unit": unit_val})
            continue

        # Recipe name line
        m_name = re.match(r"^(?:recipe\s*name|dish\s*name|recipe|dish|title)\s*[:\-—]\s*(.+)$", line, re.IGNORECASE)
        if m_name and not recipe_name:
            recipe_name = m_name.group(1).strip()
            continue

        # Category line
        m_cat = re.match(r"^(?:category|cuisine|course)\s*[:\-—]\s*(.+)$", line, re.IGNORECASE)
        if m_cat:
            category = m_cat.group(1).strip()
            continue

        # Recipe total time line (or embedded "Servings: 2-3   Total time: 25 minutes")
        m_time = re.match(
            r"^(?:total\s*(?:cooking\s*)?time|cooking\s*time|cook\s*time|prep(?:aration)?\s*time|time\s*taken|time\s*required|estimated\s*time|duration|time)\s*[:\-—]\s*(.+)$",
            line,
            re.IGNORECASE,
        )
        if not m_time and current_step is None:
            m_time = re.search(
                r"\b(?:total\s*(?:cooking\s*)?time|cooking\s*time|cook\s*time|prep(?:aration)?\s*time|time\s*taken|time\s*required|estimated\s*time)\s*[:\-—]\s*(.+)$",
                line,
                re.IGNORECASE,
            )
        if m_time:
            parsed_t = _extract_duration_seconds(m_time.group(1))
            if current_step is not None:
                if parsed_t > 0:
                    current_step["explicit_duration"] = parsed_t
                continue
            elif parsed_t > 0:
                total_time_seconds += parsed_t
                continue

        # Total steps metadata line (skip)
        if re.match(r"^total\s*steps\s*[:\-—]\s*\d+", low):
            continue

        # Ingredients header (supports "Ingredients:", "Ingredients (Word Table Format):", "Ingredients & quantities", etc.)
        if not in_table_ingredients and INGREDIENTS_HEADER_RE.match(low):
            flush_step()
            mode = "ingredients"
            current_section = None
            continue

        # Instructions / Steps header (supports "Instructions (15 steps; repeat for Step 01 through Step 15):", "Cooking steps (continued)", etc.)
        if not in_table_ingredients and INSTRUCTIONS_HEADER_RE.match(low):
            flush_step()
            mode = "steps"
            current_section = None
            continue

        # Trailing production/chef/nutrition notes after steps must flush current step and not pollute it
        if not in_table_ingredients and TRAILING_NOTES_HEADER_RE.match(low):
            flush_step()
            mode = "footer"
            current_section = None
            continue

        # Step header match
        m_step = step_header_re.match(line)
        if m_step and not in_table_ingredients:
            num_str = m_step.group(1) or m_step.group(2)
            title_part = (m_step.group(3) or "").strip()
            is_explicit_step = bool(m_step.group(1)) or mode == "steps" or bool(steps)
            if is_explicit_step:
                flush_step()
                mode = "steps"
                current_section = None
                step_num = int(num_str)
                current_step = {
                    "step_number": step_num,
                    "title": title_part or f"Step {step_num:02d}",
                    "explicit_duration": 0,
                    "goal_lines": [],
                    "avoid_lines": [],
                    "original_lines": [],
                }
                continue

        # Inside a step: check Goal / Avoid / Original Process section headers
        if current_step is not None and not in_table_ingredients:
            m_sec = section_re.match(line)
            if m_sec:
                sec_name = m_sec.group(1).lower()
                rest = m_sec.group(2).strip()
                if sec_name.startswith(("goal", "expected")):
                    current_section = "goal"
                    if rest:
                        current_step["goal_lines"].append(rest)
                elif sec_name.startswith(("avoid", "mistake")):
                    current_section = "avoid"
                    if rest:
                        current_step["avoid_lines"].append(rest)
                else:
                    current_section = "original"
                    if rest:
                        current_step["original_lines"].append(rest)
                continue

            cleaned_line = re.sub(r"^[\-\*\u2022]\s*", "", line).strip()
            if current_section == "goal":
                current_step["goal_lines"].append(cleaned_line)
            elif current_section == "avoid":
                current_step["avoid_lines"].append(cleaned_line)
            elif current_section == "original":
                current_step["original_lines"].append(cleaned_line)
            else:
                current_step["original_lines"].append(cleaned_line)
            continue

        # If still in header and no recipe name yet, use first standalone line
        if mode == "header" and not recipe_name:
            if not any(sep in line for sep in (" — ", " – ", " - ", ": ")):
                recipe_name = line
                continue

        if mode == "ingredients" or in_table_ingredients:
            if low in ("ingredient quantity", "ingredient | quantity", "ingredient\tquantity"):
                continue
            # Never treat a trailing-colon heading/label or non-ingredient template/metadata line as an ingredient
            if line.rstrip().endswith(":") or NON_INGREDIENT_LINE_RE.match(low) or INSTRUCTIONS_HEADER_RE.match(low):
                continue
            parsed_ing = _parse_ingredient_line(line)
            if parsed_ing["name"]:
                ingredients.append(parsed_ing)
            continue

    flush_step()

    if not recipe_name:
        recipe_name = fallback_name

    formatted_steps = []
    for idx, st in enumerate(steps, start=1):
        goal_txt = "\n".join(st["goal_lines"]).strip()
        avoid_txt = "\n".join(st["avoid_lines"]).strip()
        orig_txt = "\n".join(st["original_lines"]).strip()
        duration_sec = st.get("explicit_duration") or _extract_duration_seconds(orig_txt or goal_txt)
        formatted_steps.append(
            {
                "step_number": st["step_number"] or idx,
                "title": st["title"],
                "duration_seconds": duration_sec,
                "goal_text": goal_txt,
                "avoid_text": avoid_txt,
                "original_process_text": orig_txt,
            }
        )

    if total_time_seconds == 0:
        step_sum = sum(s["duration_seconds"] for s in formatted_steps)
        total_time_seconds = step_sum if step_sum > 0 else ing_table_time_seconds

    return {
        "name": recipe_name,
        "category": category,
        "total_time_seconds": total_time_seconds,
        "ingredients": ingredients,
        "steps": formatted_steps,
    }


def _detect_sheet_label(text: str) -> str | None:
    low = (text or "").lower()
    if not low.strip():
        return None
    if re.search(r"\bgoal\b|\bexpected\b", low):
        return "goal"
    if re.search(r"\bavoid\b|\bmistake", low):
        return "avoid"
    if re.search(r"\boriginal\b|\bprocess\b|\baction", low):
        return "original"
    return None


def extract_three_sheet_images_from_docx(docx_path: Path) -> Dict[str, Tuple[bytes, str]]:
    """
    Extract embedded sheet images from a Word (.docx) file and map them to 'goal', 'avoid', and 'original'.
    Matches by nearby label ('Goal', 'Avoid', 'Original Process') or falls back to document order.
    """
    import io

    doc = Document(str(docx_path))
    found: List[Tuple[str | None, bytes, str]] = []
    seen_rids = set()
    active_label: str | None = None

    R_EMBED = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
    R_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"

    def extract_images_from_xml(element, local_label_hint: str | None):
        blips = element.xpath(".//*[local-name()='blip']")
        v_imgs = element.xpath(".//*[local-name()='imagedata']")
        rids: List[str] = []
        for b in blips:
            rid = b.get(R_EMBED)
            if rid:
                rids.append(rid)
        for v in v_imgs:
            rid = v.get(R_ID)
            if rid:
                rids.append(rid)

        for rid in rids:
            if rid in seen_rids:
                continue
            part = doc.part.related_parts.get(rid)
            if not part or not getattr(part, "blob", None):
                continue
            seen_rids.add(rid)
            blob = part.blob
            ext = Path(str(getattr(part, "partname", "img.png"))).suffix.lower()
            if ext not in (".png", ".jpg", ".jpeg", ".webp"):
                with Image.open(io.BytesIO(blob)) as im:
                    buf = io.BytesIO()
                    im.convert("RGB").save(buf, format="PNG")
                    blob = buf.getvalue()
                ext = ".png"
            found.append((local_label_hint, blob, ext))

    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            p = Paragraph(child, doc)
            lbl = _detect_sheet_label(p.text)
            if lbl:
                active_label = lbl
            extract_images_from_xml(child, lbl or active_label)
        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc)
            for row in tbl.rows:
                row_text = " ".join(c.text for c in row.cells)
                row_lbl = _detect_sheet_label(row_text)
                for cell in row.cells:
                    cell_lbl = _detect_sheet_label(cell.text) or row_lbl or active_label
                    extract_images_from_xml(cell._tc, cell_lbl)

    if not found:
        raise ValueError(
            "No embedded images were found inside the uploaded Word (.docx) document."
        )

    assigned: Dict[str, Tuple[bytes, str]] = {}
    unassigned: List[Tuple[bytes, str]] = []

    for lbl, blob, ext in found:
        if lbl and lbl not in assigned:
            assigned[lbl] = (blob, ext)
        else:
            unassigned.append((blob, ext))

    for cat in ("goal", "avoid", "original"):
        if cat not in assigned and unassigned:
            assigned[cat] = unassigned.pop(0)

    return assigned
