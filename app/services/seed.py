from pathlib import Path
from typing import Dict, List

import fitz
from docx import Document

from ..config import CATEGORIES, SAMPLES_DIR
from ..database import get_db, utc_now_iso
from ..schemas import CropCoordinate
from .dataset_export import get_recipe_folder, write_recipe_json
from .image_ops import crop_and_save_panel, render_clean_storyboard_sheet
from .layout_prompts import compute_layout_preview, generate_recipe_prompts


UPMA_DATA = {
    "id": "upma_001",
    "slug": "upma",
    "name": "Upma",
    "category": "Breakfast",
    "total_time_seconds": 1200,
    "ingredients": [
        {"name": "Rava (Bombay Sooji)", "quantity": "1", "unit": "cup"},
        {"name": "Onion", "quantity": "1", "unit": "medium"},
        {"name": "Green chilli", "quantity": "2", "unit": "pieces"},
        {"name": "Water", "quantity": "2½", "unit": "cups"},
        {"name": "Oil or Ghee", "quantity": "2", "unit": "tbsp"},
        {"name": "Mustard seeds", "quantity": "1", "unit": "tsp"},
        {"name": "Urad dal", "quantity": "1", "unit": "tsp"},
        {"name": "Chana dal", "quantity": "1", "unit": "tsp"},
        {"name": "Curry leaves", "quantity": "8", "unit": "leaves"},
        {"name": "Ginger (finely chopped)", "quantity": "1", "unit": "tsp"},
        {"name": "Salt", "quantity": "1", "unit": "tsp"},
        {"name": "Coriander leaves", "quantity": "2", "unit": "tbsp"},
    ],
    "steps": [
        {
            "step_number": 1,
            "title": "Roast Rava",
            "goal_text": "Rava turns light golden.\nRoasted nutty aroma develops.",
            "avoid_text": "Do not burn the rava.\nDo not allow dark brown colour.",
            "original_process_text": "Heat a dry wide pan on low flame.\nAdd 1 cup rava.\nStir continuously for 4–5 minutes.",
        },
        {
            "step_number": 2,
            "title": "Prep Tempering & Aromatics",
            "goal_text": "Finely chopped onions, slit chillies, and ginger ready evenly.",
            "avoid_text": "Do not cut large uneven onion chunks.",
            "original_process_text": "Dice onion finely.\nSlit green chillies lengthwise.\nChop ginger and measure dals.",
        },
        {
            "step_number": 3,
            "title": "Heat Oil & Crackle Mustard",
            "goal_text": "Mustard seeds pop briskly without smoking oil.",
            "avoid_text": "Do not overheat oil until smoking.\nDo not leave seeds unpopped.",
            "original_process_text": "Heat 2 tbsp oil or ghee in kadai.\nAdd 1 tsp mustard seeds and let them crackle.",
        },
        {
            "step_number": 4,
            "title": "Toast Dals & Curry Leaves",
            "goal_text": "Urad and chana dal turn crisp golden; curry leaves turn aromatic.",
            "avoid_text": "Do not blacken the dals.",
            "original_process_text": "Add urad dal, chana dal, ginger, green chillies, and curry leaves.\nStir for 30 seconds.",
        },
        {
            "step_number": 5,
            "title": "Saute Onions",
            "goal_text": "Onions turn soft and translucent.",
            "avoid_text": "Do not brown or caramelize onions deeply.",
            "original_process_text": "Add chopped onions and a pinch of salt.\nSaute on medium heat for 2–3 minutes.",
        },
        {
            "step_number": 6,
            "title": "Boil Seasoned Water",
            "goal_text": "Water reaches a steady rolling boil with dissolved salt.",
            "avoid_text": "Do not add rava to lukewarm water.",
            "original_process_text": "Pour 2½ cups water into the pan.\nAdd remaining salt and bring to a rolling boil.",
        },
        {
            "step_number": 7,
            "title": "Stream in Roasted Rava",
            "goal_text": "Rava disperses smoothly with zero lumps.",
            "avoid_text": "Do not dump all rava at once.\nDo not stop stirring.",
            "original_process_text": "Lower flame.\nPour roasted rava in a thin steady stream while stirring continuously.",
        },
        {
            "step_number": 8,
            "title": "Steam Until Fluffy",
            "goal_text": "Moisture absorbed; grains remain soft, moist, and separate.",
            "avoid_text": "Do not over-dry into a hard block or leave watery.",
            "original_process_text": "Cover with a lid and cook on low heat for 2–3 minutes.\nTurn off heat and rest 2 minutes.",
        },
        {
            "step_number": 9,
            "title": "Garnish & Serve",
            "goal_text": "Fluffy upma finished with fresh coriander and warm ghee shine.",
            "avoid_text": "Do not mash the grains while fluffing.",
            "original_process_text": "Fluff gently with a fork.\nGarnish with chopped coriander leaves and serve hot.",
        },
    ],
}


CHITRANNAM_DATA = {
    "id": "chitrannam_001",
    "slug": "chitrannam",
    "name": "Chitrannam",
    "category": "Rice Dishes",
    "total_time_seconds": 900,
    "ingredients": [
        {"name": "Cooked rice (cooled)", "quantity": "3", "unit": "cups"},
        {"name": "Lemon juice", "quantity": "3", "unit": "tbsp"},
        {"name": "Oil", "quantity": "2", "unit": "tbsp"},
        {"name": "Peanuts", "quantity": "3", "unit": "tbsp"},
        {"name": "Mustard seeds", "quantity": "1", "unit": "tsp"},
        {"name": "Chana dal", "quantity": "1", "unit": "tbsp"},
        {"name": "Turmeric powder", "quantity": "½", "unit": "tsp"},
        {"name": "Green chillies", "quantity": "3", "unit": "pieces"},
        {"name": "Curry leaves", "quantity": "10", "unit": "leaves"},
        {"name": "Salt", "quantity": "1", "unit": "tsp"},
    ],
    "steps": [
        {
            "step_number": 1,
            "title": "Cool Cooked Rice",
            "goal_text": "Rice grains are separate, firm, and cooled slightly.",
            "avoid_text": "Do not use mushy or steaming hot rice.",
            "original_process_text": "Spread cooked rice on a wide plate.\nDrizzle 1 tsp oil and cool for 10 minutes.",
        },
        {
            "step_number": 2,
            "title": "Extract Fresh Lemon Juice",
            "goal_text": "Smooth seedless lemon juice ready in a bowl.",
            "avoid_text": "Do not leave bitter lemon seeds in juice.",
            "original_process_text": "Cut lemons, squeeze 3 tbsp juice, and strain out seeds.",
        },
        {
            "step_number": 3,
            "title": "Roast Peanuts Crisp",
            "goal_text": "Peanuts are crunchy and light golden brown.",
            "avoid_text": "Do not char peanuts black.",
            "original_process_text": "Heat 2 tbsp oil on medium-low flame.\nFry peanuts until crisp and aromatic.",
        },
        {
            "step_number": 4,
            "title": "Pop Mustard & Toast Dals",
            "goal_text": "Mustard pops and chana dal turns golden crisp.",
            "avoid_text": "Do not burn dal before adding aromatics.",
            "original_process_text": "Add mustard seeds and chana dal to the same oil.\nStir until golden.",
        },
        {
            "step_number": 5,
            "title": "Saute Chillies & Curry Leaves",
            "goal_text": "Curry leaves crisp without losing green colour.",
            "avoid_text": "Do not scorch chillies.",
            "original_process_text": "Add slit green chillies, curry leaves, and a pinch of hing.\nSaute 20 seconds.",
        },
        {
            "step_number": 6,
            "title": "Bloom Turmeric Off Heat",
            "goal_text": "Bright golden turmeric oil without raw smell.",
            "avoid_text": "Do not fry turmeric on high flame.",
            "original_process_text": "Turn flame to lowest, add turmeric powder and salt.\nSwirl for 10 seconds.",
        },
        {
            "step_number": 7,
            "title": "Toss Rice Gently",
            "goal_text": "Every grain evenly coated in bright yellow tempering.",
            "avoid_text": "Do not break rice grains by rough stirring.",
            "original_process_text": "Add tempering over cooled rice.\nFold gently from the bottom.",
        },
        {
            "step_number": 8,
            "title": "Fold Lemon Juice & Rest",
            "goal_text": "Balanced tangy aroma with glossy separate grains.",
            "avoid_text": "Do not pour lemon juice onto direct boiling oil.",
            "original_process_text": "Pour lemon juice over lukewarm rice.\nFold gently, rest 5 minutes, and serve.",
        },
    ],
}


def write_sample_docx(recipe_data: Dict, dest_path: Path) -> None:
    doc = Document()
    doc.add_heading(f"Recipe name: {recipe_data['name']}", level=1)
    doc.add_paragraph(f"Category: {recipe_data['category']}")
    doc.add_paragraph(f"Total steps: {len(recipe_data['steps'])}")

    doc.add_heading("Ingredients", level=2)
    table = doc.add_table(rows=1, cols=2)
    hdr = table.rows[0].cells
    hdr[0].text = "Ingredient"
    hdr[1].text = "Quantity"
    for ing in recipe_data["ingredients"]:
        row_cells = table.add_row().cells
        row_cells[0].text = ing["name"]
        row_cells[1].text = f"{ing['quantity']} {ing['unit']}".strip()

    doc.add_heading("Instructions", level=2)
    for st in recipe_data["steps"]:
        doc.add_heading(f"Step {st['step_number']:02d} — {st['title']}", level=3)
        doc.add_paragraph(f"Goal:\n{st['goal_text']}")
        doc.add_paragraph(f"Avoid:\n{st['avoid_text']}")
        doc.add_paragraph(f"Original Process:\n{st['original_process_text']}")

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dest_path))


def write_sample_pdf(recipe_data: Dict, dest_path: Path) -> None:
    lines: List[str] = [
        f"Recipe name: {recipe_data['name']}",
        f"Category: {recipe_data['category']}",
        f"Total steps: {len(recipe_data['steps'])}",
        "",
        "Ingredients:",
    ]
    for ing in recipe_data["ingredients"]:
        qty = f"{ing['quantity']} {ing['unit']}".strip()
        lines.append(f"- {ing['name']} — {qty}")

    lines.append("")
    lines.append("Instructions:")
    for st in recipe_data["steps"]:
        lines.append(f"Step {st['step_number']:02d} — {st['title']}")
        lines.append(f"Goal: {st['goal_text'].replace(chr(10), ' ')}")
        lines.append(f"Avoid: {st['avoid_text'].replace(chr(10), ' ')}")
        lines.append("Original Process:")
        for act in st["original_process_text"].splitlines():
            lines.append(f"  {act}")
        lines.append("")

    doc = fitz.open()
    page = doc.new_page()
    y = 48
    for ln in lines:
        if y > 780:
            page = doc.new_page()
            y = 48
        page.insert_text((48, y), ln, fontsize=10.5)
        y += 16

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dest_path))
    doc.close()


def ensure_sample_files_and_seed() -> None:
    # Always ensure sample documents exist in /samples for easy manual upload testing
    upma_docx = SAMPLES_DIR / "upma_recipe.docx"
    upma_pdf = SAMPLES_DIR / "upma_recipe.pdf"
    chit_docx = SAMPLES_DIR / "chitrannam_recipe.docx"

    if not upma_docx.exists():
        write_sample_docx(UPMA_DATA, upma_docx)
    if not upma_pdf.exists():
        write_sample_pdf(UPMA_DATA, upma_pdf)
    if not chit_docx.exists():
        write_sample_docx(CHITRANNAM_DATA, chit_docx)

    # Generate sample 3x3 sheets for Upma in /samples
    for cat in CATEGORIES:
        s_path = SAMPLES_DIR / f"upma_{cat}_sheet.png"
        if not s_path.exists():
            render_clean_storyboard_sheet(
                s_path, UPMA_DATA["name"], cat, UPMA_DATA["steps"], cols=3, rows=3
            )

    # Also generate a sample Word (.docx) containing all 3 image sheets for Step 4 testing
    three_docx = SAMPLES_DIR / "upma_three_sheets.docx"
    if not three_docx.exists():
        from docx.shared import Inches
        tdoc = Document()
        tdoc.add_heading(f"{UPMA_DATA['name']} — 3 Visual Instruction Sheets", level=1)
        for heading, cat in (
            ("Goal Image Sheet", "goal"),
            ("Avoid Image Sheet", "avoid"),
            ("Original Process Image Sheet", "original"),
        ):
            tdoc.add_heading(heading, level=2)
            tdoc.add_picture(str(SAMPLES_DIR / f"upma_{cat}_sheet.png"), width=Inches(5.5))
        tdoc.save(str(three_docx))

    with get_db() as conn:
        existing = conn.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]
        if existing > 0:
            return

    _seed_verified_upma(upma_pdf)
    _seed_draft_chitrannam(chit_docx)


def _insert_recipe_base(data: Dict, status: str, text_approved: bool, doc_path: Path) -> None:
    now = utc_now_iso()
    folder = get_recipe_folder(data["id"])
    src_doc_dir = folder / "source_documents"
    src_doc_dir.mkdir(parents=True, exist_ok=True)
    copied_doc = src_doc_dir / doc_path.name
    copied_doc.write_bytes(doc_path.read_bytes())

    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO recipes (id, slug, name, category, status, text_approved, total_time_seconds,
                                 source_document_path, source_document_name, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["id"],
                data["slug"],
                data["name"],
                data["category"],
                status,
                1 if text_approved else 0,
                data.get("total_time_seconds", 0),
                str(copied_doc),
                copied_doc.name,
                now,
                now,
            ),
        )
        for idx, ing in enumerate(data["ingredients"], start=1):
            conn.execute(
                "INSERT INTO ingredients (recipe_id, sort_order, name, quantity, unit) VALUES (?, ?, ?, ?, ?)",
                (data["id"], idx, ing["name"], ing["quantity"], ing["unit"]),
            )
        for st in data["steps"]:
            step_id = f"{data['id']}_step_{st['step_number']:02d}"
            from .extractor import _extract_duration_seconds
            dur = st.get("duration_seconds") or _extract_duration_seconds(st["original_process_text"])
            conn.execute(
                "INSERT INTO recipe_steps (id, recipe_id, step_number, title, duration_seconds) VALUES (?, ?, ?, ?, ?)",
                (step_id, data["id"], st["step_number"], st["title"], dur),
            )
            conn.execute(
                """
                INSERT INTO step_instructions (step_id, goal_text, avoid_text, original_process_text)
                VALUES (?, ?, ?, ?)
                """,
                (step_id, st["goal_text"], st["avoid_text"], st["original_process_text"]),
            )

        layout = compute_layout_preview(len(data["steps"]))
        prompts = generate_recipe_prompts(data, data["ingredients"], data["steps"], layout)
        for cat, ptxt in prompts.items():
            conn.execute(
                "INSERT INTO prompts (recipe_id, category, prompt_text, updated_at) VALUES (?, ?, ?, ?)",
                (data["id"], cat, ptxt, now),
            )


def _seed_verified_upma(doc_path: Path) -> None:
    _insert_recipe_base(UPMA_DATA, status="verified", text_approved=True, doc_path=doc_path)
    now = utc_now_iso()
    folder = get_recipe_folder(UPMA_DATA["id"])
    cols, rows = 3, 3
    panel_w, panel_h, gap = 360, 360, 20

    with get_db() as conn:
        for cat in CATEGORIES:
            sheet_dest = folder / "source_sheets" / f"{cat}_sheet.png"
            sw, sh = render_clean_storyboard_sheet(
                sheet_dest, UPMA_DATA["name"], cat, UPMA_DATA["steps"], cols=cols, rows=rows,
                panel_w=panel_w, panel_h=panel_h, gap=gap,
            )
            conn.execute(
                """
                INSERT INTO image_sheets (recipe_id, category, file_path, width, height, cols, rows, uploaded_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (UPMA_DATA["id"], cat, str(sheet_dest), sw, sh, cols, rows, now),
            )
            for idx, st in enumerate(UPMA_DATA["steps"]):
                r = idx // cols
                c = idx % cols
                x0 = gap + c * (panel_w + gap)
                y0 = gap + r * (panel_h + gap)
                coords = CropCoordinate(
                    x=round(x0 / sw, 6),
                    y=round(y0 / sh, 6),
                    width=round(panel_w / sw, 6),
                    height=round(panel_h / sh, 6),
                )
                step_id = f"{UPMA_DATA['id']}_step_{st['step_number']:02d}"
                crop_dest = folder / cat / f"step_{st['step_number']:02d}.jpg"
                cw, ch, phash = crop_and_save_panel(sheet_dest, crop_dest, coords)
                cur = conn.execute(
                    """
                    INSERT INTO cropped_images (recipe_id, step_id, category, file_path, width, height, phash, confirmed, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (UPMA_DATA["id"], step_id, cat, str(crop_dest), cw, ch, phash, now),
                )
                conn.execute(
                    """
                    INSERT INTO crop_coordinates (cropped_image_id, x, y, width, height)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (cur.lastrowid, coords.x, coords.y, coords.width, coords.height),
                )

        conn.execute(
            """
            INSERT INTO verification (recipe_id, text_approved, ingredients_verified, sheets_uploaded,
                                      all_panels_mapped, no_duplicates_confirmed, notes, verified_at)
            VALUES (?, 1, 1, 1, 1, 1, 'Seeded verified 9-step Upma dataset (27 images).', ?)
            """,
            (UPMA_DATA["id"], now),
        )

    # Write recipe.json on disk
    with get_db() as conn:
        recipe = dict(conn.execute("SELECT * FROM recipes WHERE id = ?", (UPMA_DATA["id"],)).fetchone())
        ings = [dict(r) for r in conn.execute("SELECT * FROM ingredients WHERE recipe_id = ? ORDER BY sort_order", (UPMA_DATA["id"],))]
        sts = [
            dict(r)
            for r in conn.execute(
                """
                SELECT rs.id, rs.step_number, rs.title, rs.duration_seconds, si.goal_text, si.avoid_text, si.original_process_text
                FROM recipe_steps rs JOIN step_instructions si ON si.step_id = rs.id
                WHERE rs.recipe_id = ? ORDER BY rs.step_number
                """,
                (UPMA_DATA["id"],),
            )
        ]
        sheets = [dict(r) for r in conn.execute("SELECT * FROM image_sheets WHERE recipe_id = ?", (UPMA_DATA["id"],))]
        crops = [
            dict(r)
            for r in conn.execute(
                """
                SELECT ci.*, cc.x, cc.y, cc.width AS crop_width, cc.height AS crop_height
                FROM cropped_images ci JOIN crop_coordinates cc ON cc.cropped_image_id = ci.id
                WHERE ci.recipe_id = ?
                """,
                (UPMA_DATA["id"],),
            )
        ]
        ver = dict(conn.execute("SELECT * FROM verification WHERE recipe_id = ?", (UPMA_DATA["id"],)).fetchone())
    write_recipe_json(recipe, ings, sts, sheets, crops, ver)


def _seed_draft_chitrannam(doc_path: Path) -> None:
    _insert_recipe_base(CHITRANNAM_DATA, status="draft", text_approved=True, doc_path=doc_path)
