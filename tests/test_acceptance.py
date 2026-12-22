import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.image_ops import render_clean_storyboard_sheet
from app.services.seed import write_sample_docx, write_sample_pdf


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _make_n_step_recipe_data(n: int, name: str = "Test Dish"):
    return {
        "name": name,
        "category": "Test",
        "ingredients": [
            {"name": "Rava", "quantity": "1", "unit": "cup"},
            {"name": "Water", "quantity": "2", "unit": "cups"},
        ],
        "steps": [
            {
                "step_number": i,
                "title": f"Step Action {i}",
                "duration_seconds": 60 if i == 1 else 0,
                "goal_text": f"Expected golden texture for step {i}.",
                "avoid_text": f"Do not burn or overcook during step {i}.",
                "original_process_text": f"Stir ingredients carefully for 1 minute in step {i}.",
            }
            for i in range(1, n + 1)
        ],
    }


@pytest.mark.parametrize(
    "step_count,expected_total",
    [(9, 27), (10, 30), (15, 45), (30, 90)],
)
def test_dynamic_step_counts_and_image_slots(client: TestClient, tmp_path: Path, step_count: int, expected_total: int):
    data = _make_n_step_recipe_data(step_count, name=f"Recipe_{step_count}")
    docx_path = tmp_path / f"recipe_{step_count}.docx"
    write_sample_docx(data, docx_path)

    with docx_path.open("rb") as f:
        res = client.post("/api/recipes/upload-document", files={"file": (docx_path.name, f, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
    assert res.status_code == 200, res.text
    recipe = res.json()
    rid = recipe["id"]
    try:
        assert len(recipe["steps"]) == step_count
        val = client.get(f"/api/recipes/{rid}/validate").json()
        assert val["step_count"] == step_count
        assert val["expected_images"] == expected_total

        layout = client.post("/api/layout/preview", json={"step_count": step_count}).json()
        assert layout["panels_per_sheet"] == step_count
        assert layout["total_panels"] == expected_total
        assert len(layout["cells"]) == step_count
    finally:
        client.delete(f"/api/recipes/{rid}")


def test_pdf_table_extraction_and_recipe_timers(client: TestClient, tmp_path: Path):
    import fitz

    pdf_path = tmp_path / "table_recipe.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((48, 48), "Recipe name: Table Upma", fontsize=12)
    page.insert_text((48, 68), "Total time: 20 minutes", fontsize=11)
    page.insert_text((48, 92), "Ingredients:", fontsize=11)

    # Draw a real bordered 2-column table on the PDF
    x0, x1, x2 = 48, 260, 420
    rows = [("Ingredient", "Quantity"), ("Rava", "1 cup"), ("Onion", "1 medium"), ("Water", "2.5 cups")]
    y = 104
    row_h = 22
    for idx, (col1, col2) in enumerate(rows):
        page.draw_rect(fitz.Rect(x0, y, x1, y + row_h))
        page.draw_rect(fitz.Rect(x1, y, x2, y + row_h))
        page.insert_text((x0 + 6, y + 15), col1, fontsize=10)
        page.insert_text((x1 + 6, y + 15), col2, fontsize=10)
        y += row_h

    y += 20
    page.insert_text((48, y), "Instructions:", fontsize=11)
    y += 18
    page.insert_text((48, y), "Step 01 - Roast Rava", fontsize=11)
    y += 16
    page.insert_text((48, y), "Goal: Light golden color.", fontsize=10)
    y += 15
    page.insert_text((48, y), "Avoid: Do not burn rava.", fontsize=10)
    y += 15
    page.insert_text((48, y), "Original Process: Stir continuously for 4 minutes.", fontsize=10)
    doc.save(str(pdf_path))
    doc.close()

    with pdf_path.open("rb") as f:
        res = client.post("/api/recipes/upload-document", files={"file": (pdf_path.name, f, "application/pdf")})
    assert res.status_code == 200, res.text
    recipe = res.json()
    rid = recipe["id"]
    try:
        assert recipe["name"] == "Table Upma"
        assert recipe["total_time_seconds"] == 1200  # 20 minutes
        assert len(recipe["ingredients"]) == 3
        assert recipe["ingredients"][0]["name"] == "Rava"
        assert recipe["ingredients"][0]["quantity"] == "1"
        assert recipe["ingredients"][0]["unit"] == "cup"
        assert recipe["steps"][0]["duration_seconds"] == 240  # 4 minutes
    finally:
        client.delete(f"/api/recipes/{rid}")


def test_batch_upload_combine_recipes_and_all_in_one_export(client: TestClient, tmp_path: Path):
    d1 = _make_n_step_recipe_data(2, name="Batch Dish A")
    d2 = _make_n_step_recipe_data(3, name="Batch Dish B")
    p1 = tmp_path / "dish_a.docx"
    p2 = tmp_path / "dish_b.docx"
    write_sample_docx(d1, p1)
    write_sample_docx(d2, p2)

    with p1.open("rb") as f1, p2.open("rb") as f2:
        res = client.post(
            "/api/recipes/upload-documents",
            files=[
                ("files", (p1.name, f1, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")),
                ("files", (p2.name, f2, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")),
            ],
        )
    assert res.status_code == 200, res.text
    created = res.json()
    assert len(created) == 2
    id1, id2 = created[0]["id"], created[1]["id"]
    saved_combo_id = None
    try:
        # Inline JSON view
        j_res = client.get(f"/api/recipes/{id1}/json")
        assert j_res.status_code == 200
        assert j_res.json()["name"] == "Batch Dish A"
        assert "total_time_seconds" in j_res.json()

        # Combine preview (without saving)
        comb = client.post(
            "/api/dataset/combine",
            json={"recipe_ids": [id1, id2], "combined_name": "Combo AB", "save_as_recipe": False},
        )
        assert comb.status_code == 200
        c_data = comb.json()
        assert c_data["dataset_name"] == "Combo AB"
        assert c_data["total_recipes"] == 2
        assert c_data["total_steps"] == 5
        assert len(c_data["ingredients"]) == 4

        # Combine and save as new recipe
        comb_save = client.post(
            "/api/dataset/combine",
            json={"recipe_ids": ["upma_001", id1], "combined_name": "Upma + Dish A", "save_as_recipe": True},
        )
        assert comb_save.status_code == 200
        saved_combo_id = comb_save.json()["saved_recipe"]["id"]
        assert len(comb_save.json()["saved_recipe"]["steps"]) == 11

        # All-in-one dataset JSON & ZIP
        all_json = client.get("/api/dataset/all/json")
        assert all_json.status_code == 200
        assert all_json.json()["total_recipes"] >= 3

        all_zip = client.get("/api/dataset/all/zip")
        assert all_zip.status_code == 200
        zf = zipfile.ZipFile(io.BytesIO(all_zip.content))
        assert "dataset.json" in zf.namelist()
    finally:
        client.delete(f"/api/recipes/{id1}")
        client.delete(f"/api/recipes/{id2}")
        if saved_combo_id:
            client.delete(f"/api/recipes/{saved_combo_id}")


def test_word_table_without_heading_and_structured_text_prompt(client: TestClient, tmp_path: Path):
    from docx import Document

    docx_path = tmp_path / "real_world_word_table.docx"
    doc = Document()
    # Heading 1 title without "Recipe name:" prefix
    doc.add_heading("Masala Poha", level=1)

    # Metadata table
    meta_tbl = doc.add_table(rows=2, cols=2)
    meta_tbl.rows[0].cells[0].text = "Category"
    meta_tbl.rows[0].cells[1].text = "Indian Breakfast"
    meta_tbl.rows[1].cells[0].text = "Total Time"
    meta_tbl.rows[1].cells[1].text = "15 minutes"

    # Ingredient table WITHOUT an "Ingredients" heading above it!
    ing_tbl = doc.add_table(rows=4, cols=4)
    headers = ["S.No", "Ingredient", "Quantity", "Unit"]
    for c, h in enumerate(headers):
        ing_tbl.rows[0].cells[c].text = h
    data_rows = [
        ("1", "Flattened Rice (Poha)", "2", "cups"),
        ("2", "Peanuts", "3", "tbsp"),
        ("3", "Turmeric Powder", "0.5", "tsp"),
    ]
    for r_i, vals in enumerate(data_rows, start=1):
        for c_i, v in enumerate(vals):
            ing_tbl.rows[r_i].cells[c_i].text = v

    # Steps with explicit Time and Expected Version alias
    doc.add_paragraph("Step 01 — Rinse Poha")
    doc.add_paragraph("Time: 2 minutes")
    doc.add_paragraph("Expected Version: Grains are moist and separate.")
    doc.add_paragraph("Avoid: Do not soak poha into mush.")
    doc.add_paragraph("Original Process: Rinse poha in a colander and drain immediately.")

    doc.save(str(docx_path))

    with docx_path.open("rb") as f:
        res = client.post(
            "/api/recipes/upload-document",
            files={"file": (docx_path.name, f, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
    assert res.status_code == 200, res.text
    recipe = res.json()
    rid = recipe["id"]
    try:
        assert recipe["name"] == "Masala Poha"
        assert recipe["category"] == "Indian Breakfast"
        assert recipe["total_time_seconds"] == 900  # 15 minutes
        assert len(recipe["ingredients"]) == 3
        assert recipe["ingredients"][0]["name"] == "Flattened Rice (Poha)"
        assert recipe["ingredients"][0]["quantity"] == "2"
        assert recipe["ingredients"][0]["unit"] == "cups"
        assert len(recipe["steps"]) == 1
        assert recipe["steps"][0]["duration_seconds"] == 120  # 2 minutes
        assert "moist and separate" in recipe["steps"][0]["goal_text"]

        # Prompts include structured text & scaling + word template endpoint works
        prompts_res = client.get(f"/api/recipes/{rid}/prompts?regenerate=true").json()
        by_cat = {p["category"]: p["prompt_text"] for p in prompts_res["prompts"]}
        assert "Masala Poha" in by_cat["text_structure"]
        assert "Indian Breakfast" in by_cat["text_structure"]
        assert "15m" in by_cat["text_structure"]
        assert "Flattened Rice (Poha)" in by_cat["text_structure"]
        assert "Time: 2m" in by_cat["text_structure"]
        assert "2m" in by_cat["goal"]
        assert "MASTER IMAGE QUALITY" in by_cat["goal"]
        assert "Exact Dish & Dataset Version Lock" in by_cat["goal"]
        assert "STRICT 2D SCALING" in by_cat["goal"]
        assert "[Row 1, Col 1]" in by_cat["goal"]
        assert "NEGATIVE PROMPT" in by_cat["goal"]

        prompts_ind = client.get(
            f"/api/recipes/{rid}/prompts?regenerate=true&quality_tier=ultra_hd&generation_mode=individual_panels"
        ).json()
        by_cat_ind = {p["category"]: p["prompt_text"] for p in prompts_ind["prompts"]}
        assert "Ultra-HD" in by_cat_ind["goal"]
        assert "Individual Panels" in by_cat_ind["goal"]

        tpl = client.get(
            "/api/prompts/word-template?step_count=15&dish_name=Vegetable%20Rava%20Upma&servings=4&cuisine=South%20Indian"
        ).json()
        assert "15 STEPS" in tpl["prompt_text"]
        assert "Total Panels: 45" in tpl["prompt_text"]
        assert "STRICT SCALING & COUNT LOCK" in tpl["prompt_text"]
        assert "NO TRAILING IMAGE NOTES" in tpl["prompt_text"]
        assert "EXACTLY 15 steps numbered Step 01 through Step 15" in tpl["prompt_text"]
        assert "Vegetable Rava Upma" in tpl["prompt_text"]
        assert "South Indian" in tpl["prompt_text"]
        assert "Servings: 4" in tpl["prompt_text"]
    finally:
        client.delete(f"/api/recipes/{rid}")


def test_upload_three_sheet_images_from_single_word_docx(client: TestClient, tmp_path: Path):
    from docx import Document
    from docx.shared import Inches

    payload = _make_n_step_recipe_data(9, name="Three Sheet Word Test")
    created = client.post("/api/recipes", json=payload).json()
    rid = created["id"]
    try:
        # Render 3 distinct sheets and embed them inside one Word document
        doc = Document()
        doc.add_heading("Three Sheet Word Test — Image Sheets", level=1)
        for heading, cat in (
            ("Goal Image Sheet", "goal"),
            ("Avoid Image Sheet", "avoid"),
            ("Original Process Image Sheet", "original"),
        ):
            img_path = tmp_path / f"{cat}.png"
            render_clean_storyboard_sheet(img_path, payload["name"], cat, payload["steps"], cols=3, rows=3)
            doc.add_heading(heading, level=2)
            doc.add_picture(str(img_path), width=Inches(4.5))

        sheets_docx = tmp_path / "three_sheets.docx"
        doc.save(str(sheets_docx))

        with sheets_docx.open("rb") as f:
            up_res = client.post(
                f"/api/recipes/{rid}/sheets/upload-docx",
                files={"file": (sheets_docx.name, f, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
            )
        assert up_res.status_code == 200, up_res.text
        data = up_res.json()
        assert set(data["uploaded_categories"]) == {"goal", "avoid", "original"}
        assert len(data["sheets"]) == 3

        # Verify recipe now reports all 3 sheets with size/download info and auto-detect works on each
        recipe_after = client.get(f"/api/recipes/{rid}").json()
        assert len(recipe_after["sheets"]) == 3
        for sh in recipe_after["sheets"]:
            assert sh["width"] > 0 and sh["height"] > 0
            assert sh["file_size_bytes"] > 0
            assert sh["download_url"]
            assert sh["file_name"].startswith(f"{rid}_{sh['category']}_sheet")
            dl = client.get(sh["download_url"])
            assert dl.status_code == 200
            assert "attachment" in dl.headers.get("content-disposition", "").lower()
            assert len(dl.content) == sh["file_size_bytes"]
        for cat in ("goal", "avoid", "original"):
            det = client.post(f"/api/recipes/{rid}/sheets/{cat}/auto-detect").json()
            assert len(det["panels"]) == 9

        # Confirm a crop on goal and avoid, then replace goal sheet -> goal crops must reset cleanly
        steps = recipe_after["steps"]
        for cat in ("goal", "avoid"):
            client.post(
                f"/api/recipes/{rid}/crops",
                json={
                    "step_id": steps[0]["id"],
                    "category": cat,
                    "coords": {"x": 0.05, "y": 0.05, "width": 0.25, "height": 0.25},
                    "confirmed": True,
                },
            )
        replacement_goal = tmp_path / "goal_replaced.png"
        render_clean_storyboard_sheet(replacement_goal, payload["name"], "goal", payload["steps"], cols=3, rows=3)
        with replacement_goal.open("rb") as f:
            rep_res = client.post(
                f"/api/recipes/{rid}/sheets/goal",
                files={"file": (replacement_goal.name, f, "image/png")},
            )
        assert rep_res.status_code == 200
        recipe_replaced = client.get(f"/api/recipes/{rid}").json()
        assert [c for c in recipe_replaced["crops"] if c["category"] == "goal"] == []
        assert len([c for c in recipe_replaced["crops"] if c["category"] == "avoid"]) == 1
    finally:
        client.delete(f"/api/recipes/{rid}")


def test_validation_blocks_missing_goal_and_missing_quantity(client: TestClient):
    payload = _make_n_step_recipe_data(3, name="Invalid Recipe")
    payload["ingredients"].append({"name": "Salt", "quantity": "", "unit": ""})
    payload["steps"][1]["goal_text"] = ""

    created = client.post("/api/recipes", json=payload).json()
    rid = created["id"]
    try:
        val = client.get(f"/api/recipes/{rid}/validate").json()
        assert val["valid"] is False
        codes = {e["code"] for e in val["errors"]}
        assert "MISSING_INGREDIENT_QUANTITY" in codes
        assert "MISSING_GOAL_TEXT" in codes

        approve_res = client.post(f"/api/recipes/{rid}/approve-text")
        assert approve_res.status_code == 400
    finally:
        client.delete(f"/api/recipes/{rid}")


def test_two_sheets_missing_step5_duplicate_and_remap_workflow(client: TestClient, tmp_path: Path):
    payload = _make_n_step_recipe_data(9, name="Workflow Test Upma")
    created = client.post("/api/recipes", json=payload).json()
    rid = created["id"]
    try:
        # Approve text
        app_res = client.post(f"/api/recipes/{rid}/approve-text")
        assert app_res.status_code == 200
        assert app_res.json()["text_approved"] is True

        # Recipe-specific prompts must include all 5 prompts: text_structure, goal, avoid, original, word_three_sheets
        prompts = client.get(f"/api/recipes/{rid}/prompts").json()["prompts"]
        assert len(prompts) == 5
        by_cat = {p["category"]: p["prompt_text"] for p in prompts}
        assert "STRUCTURED RECIPE TEXT & 2D SCALING" in by_cat["text_structure"]
        assert "Expected golden texture for step 1" in by_cat["goal"]
        assert "Do not burn or overcook during step 1" in by_cat["avoid"]
        assert "Stir ingredients carefully for 1 minute in step 1" in by_cat["original"]
        assert "WORD (.DOCX) 3-IMAGE COMBINED SHEET CONSTRUCTION PROMPT" in by_cat["word_three_sheets"]
        assert "Goal Image Sheet" in by_cat["word_three_sheets"]
        assert "Avoid Image Sheet" in by_cat["word_three_sheets"]
        assert "Original Process Image Sheet" in by_cat["word_three_sheets"]

        # Upload only 2 image sheets (goal + avoid)
        for cat in ("goal", "avoid"):
            sheet_file = tmp_path / f"{cat}.png"
            render_clean_storyboard_sheet(sheet_file, payload["name"], cat, payload["steps"], cols=3, rows=3)
            with sheet_file.open("rb") as f:
                up = client.post(f"/api/recipes/{rid}/sheets/{cat}", files={"file": (sheet_file.name, f, "image/png")})
            assert up.status_code == 200

        # Cannot verify with only 2 sheets
        verify_2 = client.post(f"/api/recipes/{rid}/verify", json={"notes": ""})
        assert verify_2.status_code == 400
        assert "All 3 image sheets" in verify_2.json()["detail"]

        # Upload 3rd sheet (original)
        orig_sheet = tmp_path / "original.png"
        render_clean_storyboard_sheet(orig_sheet, payload["name"], "original", payload["steps"], cols=3, rows=3)
        with orig_sheet.open("rb") as f:
            up3 = client.post(f"/api/recipes/{rid}/sheets/original", files={"file": ("original.png", f, "image/png")})
        assert up3.status_code == 200

        # Auto-detect panels via OpenCV on goal sheet
        det = client.post(f"/api/recipes/{rid}/sheets/goal/auto-detect").json()
        assert len(det["panels"]) == 9

        steps = client.get(f"/api/recipes/{rid}").json()["steps"]
        # Save crops for all except Step 5 on 'original' to test missing Step 5 flag
        for cat in ("goal", "avoid", "original"):
            det_cat = client.post(f"/api/recipes/{rid}/sheets/{cat}/auto-detect").json()
            for idx, st in enumerate(steps):
                if cat == "original" and st["step_number"] == 5:
                    continue
                panel = det_cat["panels"][idx]
                c_res = client.post(
                    f"/api/recipes/{rid}/crops",
                    json={"step_id": st["id"], "category": cat, "coords": panel["coords"], "confirmed": True},
                )
                assert c_res.status_code == 200

        # Verify fails and flags Step 5
        verify_missing = client.post(f"/api/recipes/{rid}/verify", json={"notes": ""})
        assert verify_missing.status_code == 400
        assert "5" in verify_missing.json()["detail"]

        # Duplicate image test: save Step 1 coords onto Step 5 original
        det_orig = client.post(f"/api/recipes/{rid}/sheets/original/auto-detect").json()
        dup_res = client.post(
            f"/api/recipes/{rid}/crops",
            json={"step_id": steps[4]["id"], "category": "original", "coords": det_orig["panels"][0]["coords"], "confirmed": True},
        )
        assert dup_res.status_code == 200
        val_dup = client.get(f"/api/recipes/{rid}/validate").json()
        assert len(val_dup["duplicate_pairs"]) >= 1

        # Fix Step 5 original with its real panel
        fix_res = client.post(
            f"/api/recipes/{rid}/crops",
            json={"step_id": steps[4]["id"], "category": "original", "coords": det_orig["panels"][4]["coords"], "confirmed": True},
        )
        assert fix_res.status_code == 200

        # Test manual crop remapping (swap step 1 and step 2 goal, then swap back)
        remap_res = client.post(
            f"/api/recipes/{rid}/crops/remap",
            json={"category": "goal", "from_step_id": steps[0]["id"], "to_step_id": steps[1]["id"]},
        )
        assert remap_res.status_code == 200

        # Final verification succeeds
        verify_ok = client.post(f"/api/recipes/{rid}/verify", json={"notes": "All checked", "allow_warnings": True})
        assert verify_ok.status_code == 200
        assert verify_ok.json()["status"] == "verified"

        # Export JSON, Visual PDF, Visual Word, & Complete ZIP
        json_res = client.get(f"/api/recipes/{rid}/export/json")
        assert json_res.status_code == 200
        exported = json.loads(json_res.content.decode("utf-8"))
        assert exported["total_steps"] == 9
        assert exported["expected_images"] == 27

        pdf_res = client.get(f"/api/recipes/{rid}/export/pdf")
        assert pdf_res.status_code == 200
        assert pdf_res.content[:4] == b"%PDF"

        docx_res = client.get(f"/api/recipes/{rid}/export/docx")
        assert docx_res.status_code == 200
        assert len(docx_res.content) > 2000

        zip_res = client.get(f"/api/recipes/{rid}/export/zip")
        assert zip_res.status_code == 200
        zf = zipfile.ZipFile(io.BytesIO(zip_res.content))
        names = zf.namelist()
        assert any(n.endswith("recipe.json") for n in names)
        assert any(n.endswith(f"{rid}_recipe.pdf") for n in names)
        assert any(n.endswith(f"{rid}_recipe.docx") for n in names)
        assert any("/goal/step_01.jpg" in n for n in names)
        assert any("/avoid/step_09.jpg" in n for n in names)
        assert any("/original/step_05.jpg" in n for n in names)
    finally:
        client.delete(f"/api/recipes/{rid}")


def test_section_headers_and_middle_dot_never_pollute_ingredients(client: TestClient, tmp_path: Path):
    import fitz

    # PDF resembling prompt-generated recipe with ingredient table + "Instructions (15 steps; ...):"
    pdf_path = tmp_path / "jonna_rotte_like.pdf"
    doc = fitz.open()
    page = doc.new_page()
    y = 44
    for line in [
        "Recipe name: Jonna Rotte",
        "Category: Breakfast",
        "Servings: 2-3 people   Total time: 21 minutes",
        "Total steps: 2",
        "2D SCALING TARGET:",
        "- Steps: 2 | Image Sheets: 3 (Goal, Avoid, Original Process)",
        "Ingredients (Word Table Format):",
    ]:
        page.insert_text((44, y), line, fontsize=10)
        y += 16

    x0, x1, x2, x3 = 44, 240, 320, 420
    rows = [
        ("Ingredient", "Quantity", "Unit"),
        ("Jowar flour (sorghum flour)", "1/2", "cup"),
        ("Jowar flour (for dusting)", "1", "tablespoon"),
        ("Water (use as needed)", "1/3", "cup"),
        ("Salt", "1", "pinch"),
    ]
    row_h = 20
    for c1, c2, c3 in rows:
        page.draw_rect(fitz.Rect(x0, y, x1, y + row_h))
        page.draw_rect(fitz.Rect(x1, y, x2, y + row_h))
        page.draw_rect(fitz.Rect(x2, y, x3, y + row_h))
        page.insert_text((x0 + 4, y + 14), c1, fontsize=9)
        page.insert_text((x1 + 4, y + 14), c2, fontsize=9)
        page.insert_text((x2 + 4, y + 14), c3, fontsize=9)
        y += row_h

    y += 14
    for line in [
        "Instructions (15 steps; repeat for Step 01 through Step 15):",
        "Step 01 · Measure the ingredients",
        "Time: 1 minute",
        "Goal: All ingredients are measured.",
        "Avoid: Unmeasured water.",
        "Original Process:",
        "Measure flour and water separately.",
        "Cooking steps (continued)",
        "Step 02 — Heat the water",
        "Time: 2 minutes",
        "Goal: Hot gently bubbling water.",
        "Avoid: Boiling water dry.",
        "Original Process:",
        "Heat water for 1·2 minutes.",
    ]:
        page.insert_text((44, y), line, fontsize=10)
        y += 15
    doc.save(str(pdf_path))
    doc.close()

    with pdf_path.open("rb") as f:
        res = client.post("/api/recipes/upload-document", files={"file": (pdf_path.name, f, "application/pdf")})
    assert res.status_code == 200, res.text
    recipe = res.json()
    rid = recipe["id"]
    try:
        ing_names = [i["name"] for i in recipe["ingredients"]]
        assert len(ing_names) == 4, ing_names
        assert not any("instruction" in n.lower() for n in ing_names)
        assert recipe["total_time_seconds"] == 21 * 60
        assert len(recipe["steps"]) == 2
        assert recipe["steps"][0]["title"] == "Measure the ingredients"
        assert "Cooking steps (continued)" not in recipe["steps"][0]["original_process_text"]
        assert recipe["steps"][1]["duration_seconds"] == 120
    finally:
        client.delete(f"/api/recipes/{rid}")


def test_preserves_quantity_and_unit_columns_with_descriptive_text(client: TestClient, tmp_path: Path):
    from docx import Document

    docx_path = tmp_path / "potato_chips_table.docx"
    doc = Document()
    doc.add_paragraph("Recipe name: Crispy Potato Chips")
    doc.add_paragraph("Total time: 25 minutes")
    doc.add_paragraph("Ingredients:")

    tbl = doc.add_table(rows=6, cols=3)
    rows_data = [
        ("Ingredient", "Quantity", "Unit"),
        ("Potatoes", "4", "medium"),
        ("Oil", "as needed", "for deep-frying"),
        ("Salt", "½", "teaspoon, or to taste"),
        ("Red chilli powder", "¼", "teaspoon (optional)"),
        ("Water", "as needed", "for rinsing and soaking"),
    ]
    for r_idx, row_vals in enumerate(rows_data):
        for c_idx, val in enumerate(row_vals):
            tbl.rows[r_idx].cells[c_idx].text = val

    doc.add_paragraph("Step 01 — Wash and prepare the potatoes")
    doc.add_paragraph("Goal: Clean peeled potatoes.")
    doc.add_paragraph("Avoid: Leaving dirt on skin.")
    doc.add_paragraph("Original Process: Rinse thoroughly in water.")
    doc.add_paragraph("Step 12 — Cool and store")
    doc.add_paragraph("Time: 4 minutes")
    doc.add_paragraph("Goal: Chips are fully cooled and remain crisp in an airtight container.")
    doc.add_paragraph("Avoid: Avoid sealing chips while hot or storing them with moisture.")
    doc.add_paragraph("Original Process:")
    doc.add_paragraph("Allow the chips to cool completely in a single layer.")
    doc.add_paragraph("Transfer to a clean, dry, airtight container once cool.")
    doc.add_paragraph("Image-Sheet Production Notes")
    doc.add_paragraph("Create three separate 4 × 3 image sheets using the same step order and panel numbering.")
    doc.save(str(docx_path))

    with docx_path.open("rb") as f:
        res = client.post(
            "/api/recipes/upload-document",
            files={"file": (docx_path.name, f, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
    assert res.status_code == 200, res.text
    recipe = res.json()
    rid = recipe["id"]
    try:
        ings = {i["name"]: (i["quantity"], i["unit"]) for i in recipe["ingredients"]}
        assert ings["Potatoes"] == ("4", "medium")
        assert ings["Oil"] == ("as needed", "for deep-frying")
        assert ings["Salt"] == ("½", "teaspoon, or to taste")
        assert ings["Red chilli powder"] == ("¼", "teaspoon (optional)")
        assert ings["Water"] == ("as needed", "for rinsing and soaking")
        last_step = recipe["steps"][-1]
        assert "Image-Sheet Production Notes" not in last_step["original_process_text"]
        assert "Create three separate" not in last_step["original_process_text"]
        assert "Transfer to a clean, dry, airtight container once cool." in last_step["original_process_text"]
    finally:
        client.delete(f"/api/recipes/{rid}")
