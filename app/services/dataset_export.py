import json
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import fitz
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Pt, RGBColor

from ..config import CATEGORIES, DATASET_DIR, rebase_dataset_path


def get_recipe_folder(recipe_id: str) -> Path:
    folder = DATASET_DIR / recipe_id
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def format_seconds_human(total_seconds: int) -> str:
    s = max(0, int(total_seconds or 0))
    hrs = s // 3600
    mins = (s % 3600) // 60
    secs = s % 60
    parts = []
    if hrs:
        parts.append(f"{hrs}h")
    if mins:
        parts.append(f"{mins}m")
    if secs or not parts:
        parts.append(f"{secs}s")
    return " ".join(parts)


def build_recipe_json_payload(
    recipe: Dict,
    ingredients: List[Dict],
    steps: List[Dict],
    sheets: List[Dict],
    crops: List[Dict],
    verification: Dict | None,
) -> Dict:
    crop_by_key = {(c["step_id"], c["category"]): c for c in crops}

    steps_payload = []
    for s in steps:
        images_obj = {}
        for cat in CATEGORIES:
            c = crop_by_key.get((s["id"], cat))
            if c:
                rel_path = f"{cat}/step_{s['step_number']:02d}.jpg"
                images_obj[cat] = {
                    "path": rel_path,
                    "width": c["width"],
                    "height": c["height"],
                    "confirmed": bool(c["confirmed"]),
                    "crop_coordinates": {
                        "x": c["x"],
                        "y": c["y"],
                        "width": c["crop_width"],
                        "height": c["crop_height"],
                    },
                }
            else:
                images_obj[cat] = None

        steps_payload.append(
            {
                "step_id": s["id"],
                "step_number": s["step_number"],
                "title": s["title"],
                "duration_seconds": s.get("duration_seconds", 0),
                "duration_formatted": format_seconds_human(s.get("duration_seconds", 0)),
                "goal": s["goal_text"],
                "avoid": s["avoid_text"],
                "original_process": s["original_process_text"],
                "images": images_obj,
            }
        )

    sheet_map = {}
    for sh in sheets:
        sheet_map[sh["category"]] = {
            "path": f"source_sheets/{sh['category']}_sheet{Path(sh['file_path']).suffix or '.png'}",
            "width": sh["width"],
            "height": sh["height"],
            "cols": sh["cols"],
            "rows": sh["rows"],
        }

    total_time = int(recipe.get("total_time_seconds") or 0)
    if total_time == 0:
        total_time = sum(int(s.get("duration_seconds") or 0) for s in steps)

    return {
        "recipe_id": recipe["id"],
        "slug": recipe["slug"],
        "name": recipe["name"],
        "category": recipe["category"],
        "status": recipe["status"],
        "text_approved": bool(recipe["text_approved"]),
        "total_time_seconds": total_time,
        "total_time_formatted": format_seconds_human(total_time),
        "total_steps": len(steps),
        "total_ingredients": len(ingredients),
        "expected_images": len(steps) * 3,
        "source_document": (
            f"source_documents/{recipe['source_document_name']}"
            if recipe.get("source_document_name")
            else None
        ),
        "source_sheets": sheet_map,
        "ingredients": [
            {
                "name": ing["name"],
                "quantity": ing["quantity"],
                "unit": ing["unit"],
            }
            for ing in ingredients
        ],
        "steps": steps_payload,
        "verification": verification,
        "created_at": recipe["created_at"],
        "updated_at": recipe["updated_at"],
    }


def write_recipe_json(
    recipe: Dict,
    ingredients: List[Dict],
    steps: List[Dict],
    sheets: List[Dict],
    crops: List[Dict],
    verification: Dict | None,
) -> Path:
    folder = get_recipe_folder(recipe["id"])
    payload = build_recipe_json_payload(recipe, ingredients, steps, sheets, crops, verification)
    json_path = folder / "recipe.json"
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return json_path


def build_combined_dataset_payload(
    bundles: List[Tuple[Dict, List[Dict], List[Dict], List[Dict], List[Dict], Dict | None]],
    combined_name: str = "",
    category: str = "Combined",
) -> Dict:
    """Combine multiple recipes into one unified structured dataset JSON."""
    recipe_entries = [build_recipe_json_payload(*b) for b in bundles]

    if not combined_name.strip():
        combined_name = " + ".join(r["name"] for r in recipe_entries) if recipe_entries else "Combined Dataset"

    total_time = sum(r["total_time_seconds"] for r in recipe_entries)

    combined_ingredients = []
    combined_steps = []
    seq = 1
    for r in recipe_entries:
        for ing in r["ingredients"]:
            combined_ingredients.append(
                {
                    "recipe_id": r["recipe_id"],
                    "recipe_name": r["name"],
                    "name": ing["name"],
                    "quantity": ing["quantity"],
                    "unit": ing["unit"],
                }
            )
        for st in r["steps"]:
            images_prefixed = {}
            for cat in CATEGORIES:
                img_info = st["images"].get(cat)
                if img_info:
                    images_prefixed[cat] = {
                        **img_info,
                        "path": f"{r['recipe_id']}/{img_info['path']}",
                    }
                else:
                    images_prefixed[cat] = None

            combined_steps.append(
                {
                    "combined_step_number": seq,
                    "source_recipe_id": r["recipe_id"],
                    "source_recipe_name": r["name"],
                    "original_step_number": st["step_number"],
                    "title": f"[{r['name']}] {st['title']}",
                    "duration_seconds": st["duration_seconds"],
                    "duration_formatted": st["duration_formatted"],
                    "goal": st["goal"],
                    "avoid": st["avoid"],
                    "original_process": st["original_process"],
                    "images": images_prefixed,
                }
            )
            seq += 1

    return {
        "dataset_name": combined_name.strip(),
        "category": category,
        "total_recipes": len(recipe_entries),
        "total_time_seconds": total_time,
        "total_time_formatted": format_seconds_human(total_time),
        "total_ingredients": len(combined_ingredients),
        "total_steps": len(combined_steps),
        "expected_images": len(combined_steps) * 3,
        "recipes_included": [
            {
                "recipe_id": r["recipe_id"],
                "name": r["name"],
                "category": r["category"],
                "status": r["status"],
                "total_time_seconds": r["total_time_seconds"],
                "total_time_formatted": r["total_time_formatted"],
                "total_steps": r["total_steps"],
            }
            for r in recipe_entries
        ],
        "ingredients": combined_ingredients,
        "steps": combined_steps,
        "recipes": recipe_entries,
    }


def _resolve_crop_path(recipe_id: str, crop: Optional[Dict], cat: str, step_number: int) -> Optional[Path]:
    candidates: List[Path] = []
    if crop and crop.get("file_path"):
        rebased = rebase_dataset_path(crop["file_path"])
        if rebased:
            candidates.append(Path(rebased))
        candidates.append(Path(crop["file_path"]))
    candidates.append(DATASET_DIR / recipe_id / cat / f"step_{step_number:02d}.jpg")
    for p in candidates:
        if p.exists() and p.is_file():
            return p
    return None


def _pick_outcome_image_path(recipe_id: str, steps: List[Dict], crops: List[Dict]) -> Optional[Path]:
    """Select final step's Goal image as the expected dish outcome preview, with clean fallback."""
    crop_by_key = {(c["step_id"], c["category"]): c for c in crops}
    for cat in ("goal", "original"):
        for st in reversed(steps):
            p = _resolve_crop_path(recipe_id, crop_by_key.get((st["id"], cat)), cat, st["step_number"])
            if p:
                return p
    return None


def _pdf_safe_text(text: str) -> str:
    if not text:
        return ""
    replacements = {
        "—": "-",
        "–": "-",
        "•": "-",
        "·": "-",
        "→": "->",
        "×": "x",
        "⅓": "1/3",
        "⅔": "2/3",
        "’": "'",
        "‘": "'",
        "“": '"',
        "”": '"',
        "…": "...",
    }
    out = str(text)
    for k, v in replacements.items():
        out = out.replace(k, v)
    return out.encode("latin-1", errors="replace").decode("latin-1")


def _wrap_pdf_lines(text: str, max_width: float, font_size: float = 8.5) -> List[str]:
    clean = _pdf_safe_text(text).strip()
    if not clean:
        return ["-"]
    approx_chars = max(14, int(max_width / (font_size * 0.50)))
    lines: List[str] = []
    for para in clean.splitlines():
        words = para.split()
        if not words:
            continue
        cur = ""
        for w in words:
            cand = f"{cur} {w}".strip() if cur else w
            if len(cand) <= approx_chars:
                cur = cand
            else:
                if cur:
                    lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
    return lines or ["-"]


def _set_cell_bg(cell, hex_color: str) -> None:
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def _prevent_row_split(row) -> None:
    trPr = row._tr.get_or_add_trPr()
    trPr.append(OxmlElement("w:cantSplit"))


def write_recipe_pdf(
    recipe: Dict,
    ingredients: List[Dict],
    steps: List[Dict],
    crops: List[Dict],
) -> Path:
    """Generate a clean multi-page A4 PDF with outcome image, ingredients table, and 3-column parallel steps."""
    folder = get_recipe_folder(recipe["id"])
    pdf_path = folder / f"{recipe['id']}_recipe.pdf"
    crop_by_key = {(c["step_id"], c["category"]): c for c in crops}
    outcome_path = _pick_outcome_image_path(recipe["id"], steps, crops)

    total_time = int(recipe.get("total_time_seconds") or 0)
    if total_time == 0:
        total_time = sum(int(s.get("duration_seconds") or 0) for s in steps)

    doc = fitz.open()
    page_w, page_h = 595.0, 842.0
    margin = 36.0
    content_w = page_w - 2 * margin
    page = doc.new_page(width=page_w, height=page_h)
    y = margin

    # Top Header + Final Outcome Photo
    header_h = 108.0 if outcome_path else 56.0
    left_w = content_w - (175.0 if outcome_path else 0.0)
    page.draw_rect(fitz.Rect(margin, y, margin + content_w, y + header_h), color=(0.86, 0.88, 0.85), fill=(0.97, 0.97, 0.96), width=0.8)
    page.insert_text((margin + 12, y + 26), _pdf_safe_text(recipe["name"]), fontsize=18, fontname="helv", color=(0.16, 0.18, 0.17))
    meta_line = _pdf_safe_text(
        f"{recipe.get('category', 'Recipe')}  |  Total Time: {format_seconds_human(total_time)}  |  "
        f"{len(steps)} Steps  |  Status: {str(recipe.get('status', 'draft')).upper()}"
    )
    page.insert_textbox(fitz.Rect(margin + 12, y + 36, margin + left_w - 10, y + header_h - 8), meta_line, fontsize=9.5, fontname="helv", color=(0.36, 0.40, 0.38))

    if outcome_path:
        img_rect = fitz.Rect(margin + content_w - 166, y + 6, margin + content_w - 8, y + header_h - 18)
        page.draw_rect(img_rect, color=(0.82, 0.84, 0.81), fill=(1, 1, 1), width=0.6)
        page.insert_image(img_rect, filename=str(outcome_path), keep_proportion=True)
        page.insert_text((img_rect.x0 + 28, y + header_h - 6), "Expected Dish Outcome", fontsize=7.5, fontname="helv", color=(0.23, 0.35, 0.27))

    y += header_h + 14.0

    # Ingredients Table
    page.insert_text((margin, y + 12), f"Ingredients ({len(ingredients)})", fontsize=12, fontname="helv", color=(0.16, 0.18, 0.17))
    y += 18.0
    col_x = [margin, margin + 250.0, margin + 370.0, margin + content_w]

    def draw_ing_header(cur_page, cur_y: float) -> float:
        cur_page.draw_rect(fitz.Rect(margin, cur_y, margin + content_w, cur_y + 18), color=(0.82, 0.84, 0.81), fill=(0.91, 0.93, 0.90), width=0.6)
        for hx, label in ((col_x[0] + 6, "Ingredient"), (col_x[1] + 6, "Quantity"), (col_x[2] + 6, "Unit")):
            cur_page.insert_text((hx, cur_y + 12.5), label, fontsize=8.5, fontname="helv", color=(0.16, 0.18, 0.17))
        return cur_y + 18.0

    y = draw_ing_header(page, y)
    for ing in ingredients:
        if y + 18.0 > page_h - margin:
            page = doc.new_page(width=page_w, height=page_h)
            y = draw_ing_header(page, margin)
        page.draw_rect(fitz.Rect(margin, y, margin + content_w, y + 17), color=(0.89, 0.90, 0.88), fill=(1, 1, 1), width=0.5)
        page.draw_line(fitz.Point(col_x[1], y), fitz.Point(col_x[1], y + 17), color=(0.89, 0.90, 0.88), width=0.5)
        page.draw_line(fitz.Point(col_x[2], y), fitz.Point(col_x[2], y + 17), color=(0.89, 0.90, 0.88), width=0.5)
        page.insert_text((col_x[0] + 6, y + 11.5), _pdf_safe_text(ing.get("name", ""))[:46], fontsize=8.5, fontname="helv", color=(0.16, 0.18, 0.17))
        page.insert_text((col_x[1] + 6, y + 11.5), _pdf_safe_text(ing.get("quantity", ""))[:20], fontsize=8.5, fontname="helv", color=(0.16, 0.18, 0.17))
        page.insert_text((col_x[2] + 6, y + 11.5), _pdf_safe_text(ing.get("unit", ""))[:28], fontsize=8.5, fontname="helv", color=(0.36, 0.40, 0.38))
        y += 17.0

    y += 16.0

    # Parallel 3-Column Steps (3 Photos + 3 Parallel Instructions per Step)
    gap = 10.0
    col_w = (content_w - 2 * gap) / 3.0
    img_h = 108.0

    for st in steps:
        snum = st["step_number"]
        dur_sec = int(st.get("duration_seconds") or 0)
        dur_str = f"Time: {format_seconds_human(dur_sec)}" if dur_sec > 0 else ""

        texts = [
            st.get("goal_text", ""),
            st.get("avoid_text", ""),
            st.get("original_process_text", ""),
        ]
        wrapped = [_wrap_pdf_lines(t, col_w - 10, font_size=8.2) for t in texts]
        max_lines = max(len(w) for w in wrapped)
        text_h = max(36.0, max_lines * 11.0 + 10.0)
        block_h = 22.0 + 16.0 + img_h + text_h + 8.0

        if y + block_h > page_h - margin:
            page = doc.new_page(width=page_w, height=page_h)
            y = margin

        # Step Title Bar
        page.draw_rect(fitz.Rect(margin, y, margin + content_w, y + 20), color=(0.82, 0.84, 0.81), fill=(0.91, 0.93, 0.90), width=0.6)
        page.insert_text((margin + 8, y + 13.5), _pdf_safe_text(f"Step {snum:02d} - {st['title']}"), fontsize=10, fontname="helv", color=(0.16, 0.18, 0.17))
        if dur_str:
            page.insert_text((margin + content_w - 86, y + 13.5), _pdf_safe_text(dur_str), fontsize=8.5, fontname="helv", color=(0.23, 0.35, 0.27))
        y += 22.0

        specs = [
            ("goal", "GOAL (Expected)", (0.23, 0.35, 0.27), (0.94, 0.96, 0.94)),
            ("avoid", "AVOID (Mistakes)", (0.56, 0.21, 0.17), (0.99, 0.95, 0.94)),
            ("original", "ORIGINAL PROCESS", (0.16, 0.18, 0.17), (0.97, 0.97, 0.96)),
        ]

        for c_idx, (cat, label, lbl_color, bg_color) in enumerate(specs):
            cx = margin + c_idx * (col_w + gap)
            page.draw_rect(fitz.Rect(cx, y, cx + col_w, y + 15), color=(0.85, 0.86, 0.84), fill=bg_color, width=0.5)
            page.insert_text((cx + 6, y + 10.5), label, fontsize=7.5, fontname="helv", color=lbl_color)

            pic_rect = fitz.Rect(cx, y + 15, cx + col_w, y + 15 + img_h)
            page.draw_rect(pic_rect, color=(0.85, 0.86, 0.84), fill=(0.97, 0.97, 0.96), width=0.5)
            img_file = _resolve_crop_path(recipe["id"], crop_by_key.get((st["id"], cat)), cat, snum)
            if img_file:
                page.insert_image(fitz.Rect(cx + 2, y + 17, cx + col_w - 2, y + 13 + img_h), filename=str(img_file), keep_proportion=True)
            else:
                page.insert_text((cx + 50, y + 15 + img_h / 2), "No image", fontsize=8, fontname="helv", color=(0.45, 0.48, 0.46))

            txt_rect = fitz.Rect(cx, y + 15 + img_h, cx + col_w, y + 15 + img_h + text_h)
            page.draw_rect(txt_rect, color=(0.85, 0.86, 0.84), fill=(1, 1, 1), width=0.5)
            ty = txt_rect.y0 + 11.0
            for ln in wrapped[c_idx]:
                page.insert_text((cx + 5, ty), ln, fontsize=8.2, fontname="helv", color=(0.16, 0.18, 0.17))
                ty += 11.0

        y += 15.0 + img_h + text_h + 10.0

    doc.save(str(pdf_path))
    doc.close()
    return pdf_path


def write_recipe_docx(
    recipe: Dict,
    ingredients: List[Dict],
    steps: List[Dict],
    crops: List[Dict],
) -> Path:
    """Generate a Word (.docx) document with outcome image, ingredients table, and 3-column parallel steps."""
    folder = get_recipe_folder(recipe["id"])
    docx_path = folder / f"{recipe['id']}_recipe.docx"
    crop_by_key = {(c["step_id"], c["category"]): c for c in crops}
    outcome_path = _pick_outcome_image_path(recipe["id"], steps, crops)

    total_time = int(recipe.get("total_time_seconds") or 0)
    if total_time == 0:
        total_time = sum(int(s.get("duration_seconds") or 0) for s in steps)

    doc = Document()
    for sec in doc.sections:
        sec.top_margin = Inches(0.55)
        sec.bottom_margin = Inches(0.55)
        sec.left_margin = Inches(0.55)
        sec.right_margin = Inches(0.55)

    # Top Header + Outcome Photo
    hdr_tbl = doc.add_table(rows=1, cols=2 if outcome_path else 1)
    hdr_tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    left_cell = hdr_tbl.rows[0].cells[0]
    _set_cell_bg(left_cell, "F7F7F5")
    p_title = left_cell.paragraphs[0]
    r_t = p_title.add_run(recipe["name"])
    r_t.bold = True
    r_t.font.size = Pt(18)
    r_t.font.color.rgb = RGBColor(0x29, 0x2F, 0x2C)

    p_meta = left_cell.add_paragraph(
        f"Category: {recipe.get('category', 'Recipe')}  |  "
        f"Total Time: {format_seconds_human(total_time)}  |  "
        f"Steps: {len(steps)}  |  Status: {str(recipe.get('status', 'draft')).upper()}"
    )
    p_meta.runs[0].font.size = Pt(9.5)
    p_meta.runs[0].font.color.rgb = RGBColor(0x5C, 0x65, 0x60)

    if outcome_path:
        right_cell = hdr_tbl.rows[0].cells[1]
        _set_cell_bg(right_cell, "F7F7F5")
        p_img = right_cell.paragraphs[0]
        p_img.add_run().add_picture(str(outcome_path), width=Inches(2.0))
        p_cap = right_cell.add_paragraph("Expected Dish Outcome")
        p_cap.runs[0].font.size = Pt(8)
        p_cap.runs[0].font.color.rgb = RGBColor(0x3B, 0x59, 0x45)

    doc.add_paragraph().paragraph_format.space_after = Pt(4)

    # Ingredients Table
    h_ing = doc.add_paragraph()
    r_ing = h_ing.add_run(f"Ingredients ({len(ingredients)})")
    r_ing.bold = True
    r_ing.font.size = Pt(12)
    h_ing.paragraph_format.keep_with_next = True

    ing_tbl = doc.add_table(rows=1, cols=3)
    ing_tbl.style = "Table Grid"
    ing_tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    for idx, label in enumerate(("Ingredient", "Quantity", "Unit")):
        c = ing_tbl.rows[0].cells[idx]
        _set_cell_bg(c, "E9ECE7")
        run = c.paragraphs[0].add_run(label)
        run.bold = True
        run.font.size = Pt(9.5)
    for ing in ingredients:
        row = ing_tbl.add_row()
        _prevent_row_split(row)
        row.cells[0].text = ing.get("name", "")
        row.cells[1].text = ing.get("quantity", "")
        row.cells[2].text = ing.get("unit", "")
        for cell in row.cells:
            for p in cell.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(9.5)

    # Step-by-step 3-column parallel tables
    for st in steps:
        snum = st["step_number"]
        dur_sec = int(st.get("duration_seconds") or 0)
        dur_label = f"  ({format_seconds_human(dur_sec)})" if dur_sec > 0 else ""

        p_step = doc.add_paragraph()
        p_step.paragraph_format.space_before = Pt(10)
        p_step.paragraph_format.space_after = Pt(3)
        p_step.paragraph_format.keep_with_next = True
        rs = p_step.add_run(f"Step {snum:02d} — {st['title']}{dur_label}")
        rs.bold = True
        rs.font.size = Pt(11.5)
        rs.font.color.rgb = RGBColor(0x29, 0x2F, 0x2C)

        tbl = doc.add_table(rows=3, cols=3)
        tbl.style = "Table Grid"
        tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        _prevent_row_split(tbl.rows[0])
        _prevent_row_split(tbl.rows[1])
        _prevent_row_split(tbl.rows[2])

        col_specs = [
            ("goal", "GOAL (Expected Result)", "E9ECE7", RGBColor(0x3B, 0x59, 0x45), st.get("goal_text", "")),
            ("avoid", "AVOID (Mistakes)", "FDF2F0", RGBColor(0x8E, 0x35, 0x2C), st.get("avoid_text", "")),
            ("original", "ORIGINAL PROCESS", "F7F7F5", RGBColor(0x29, 0x2F, 0x2C), st.get("original_process_text", "")),
        ]

        for c_idx, (cat, hdr_text, bg_hex, rgb_col, body_txt) in enumerate(col_specs):
            tbl.columns[c_idx].width = Inches(2.25)

            hdr_cell = tbl.rows[0].cells[c_idx]
            _set_cell_bg(hdr_cell, bg_hex)
            hr = hdr_cell.paragraphs[0].add_run(hdr_text)
            hr.bold = True
            hr.font.size = Pt(8.5)
            hr.font.color.rgb = rgb_col

            pic_cell = tbl.rows[1].cells[c_idx]
            img_file = _resolve_crop_path(recipe["id"], crop_by_key.get((st["id"], cat)), cat, snum)
            if img_file:
                pic_cell.paragraphs[0].add_run().add_picture(str(img_file), width=Inches(2.05))
            else:
                r_no = pic_cell.paragraphs[0].add_run("No image cropped")
                r_no.font.size = Pt(8.5)

            txt_cell = tbl.rows[2].cells[c_idx]
            tr = txt_cell.paragraphs[0].add_run(body_txt or "-")
            tr.font.size = Pt(9)

    doc.save(str(docx_path))
    return docx_path


def write_recipe_visual_exports(
    recipe: Dict,
    ingredients: List[Dict],
    steps: List[Dict],
    sheets: List[Dict],
    crops: List[Dict],
    verification: Dict | None = None,
) -> Tuple[Path, Path]:
    pdf_path = write_recipe_pdf(recipe, ingredients, steps, crops)
    docx_path = write_recipe_docx(recipe, ingredients, steps, crops)
    return pdf_path, docx_path


def build_recipe_zip(recipe_id: str, crops_only: bool = False) -> Path:
    folder = get_recipe_folder(recipe_id)
    zip_name = f"{recipe_id}_images.zip" if crops_only else f"{recipe_id}_dataset.zip"
    zip_path = folder / zip_name

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if crops_only:
            for cat in CATEGORIES:
                cat_dir = folder / cat
                if cat_dir.exists():
                    for file in sorted(cat_dir.glob("*")):
                        if file.is_file():
                            zf.write(file, arcname=f"{recipe_id}/{cat}/{file.name}")
        else:
            for path in sorted(folder.rglob("*")):
                if path.is_file() and not path.name.endswith(".zip"):
                    rel = path.relative_to(folder)
                    zf.write(path, arcname=f"{recipe_id}/{rel.as_posix()}")

    return zip_path


def build_combined_zip(
    bundles: List[Tuple[Dict, List[Dict], List[Dict], List[Dict], List[Dict], Dict | None]],
    combined_name: str = "",
    category: str = "Combined",
) -> Path:
    payload = build_combined_dataset_payload(bundles, combined_name=combined_name, category=category)
    out_dir = DATASET_DIR / "_exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / "combined_recipe_dataset.zip"

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("dataset.json", json.dumps(payload, indent=2, ensure_ascii=False))
        for recipe, *_ in bundles:
            rid = recipe["id"]
            folder = DATASET_DIR / rid
            if not folder.exists():
                continue
            for path in sorted(folder.rglob("*")):
                if path.is_file() and not path.name.endswith(".zip"):
                    rel = path.relative_to(folder)
                    zf.write(path, arcname=f"{rid}/{rel.as_posix()}")

    return zip_path
