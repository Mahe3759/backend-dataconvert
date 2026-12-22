import os
import re
import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import BASE_DIR, CATEGORIES, DATASET_DIR, PROMPT_CATEGORIES, SAMPLES_DIR
from .database import get_db, init_db, utc_now_iso
from .schemas import (
    AutoDetectResponse,
    CombineRecipesRequest,
    CropCoordinate,
    CropRemapRequest,
    CropSaveRequest,
    CroppedImageOut,
    ImageSheetOut,
    IngredientOut,
    LayoutConfig,
    LayoutPreviewResponse,
    PromptItem,
    PromptsResponse,
    PromptUpdate,
    RecipeCreate,
    RecipeDetail,
    RecipeSummary,
    RecipeUpdate,
    SettingsPayload,
    StepOut,
    ValidationResult,
    VerificationConfirmRequest,
    VerificationRecord,
)
from .services.dataset_export import (
    build_combined_dataset_payload,
    build_combined_zip,
    build_recipe_json_payload,
    build_recipe_zip,
    get_recipe_folder,
    write_recipe_docx,
    write_recipe_json,
    write_recipe_pdf,
    write_recipe_visual_exports,
)
from .services.extractor import extract_raw_text, extract_three_sheet_images_from_docx, parse_recipe_text
from .services.image_ops import crop_and_save_panel, detect_panels_opencv, get_image_dimensions
from .services.layout_prompts import (
    build_word_structure_template_prompt,
    compute_layout_preview,
    generate_recipe_prompts,
    suggest_grid,
)
from .services.seed import CHITRANNAM_DATA, UPMA_DATA, ensure_sample_files_and_seed
from .services.validator import validate_recipe_record


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    ensure_sample_files_and_seed()
    yield


app = FastAPI(title="Recipe Studio API", version="1.0.0", lifespan=lifespan)

_cors_raw = os.getenv("CORS_ORIGINS", "*").strip()
_cors_origins = [o.strip() for o in _cors_raw.split(",") if o.strip()] or ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=(_cors_origins != ["*"]),
    allow_methods=["*"],
    allow_headers=["*"],
)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return slug or "recipe"


def _next_recipe_id(conn, name: str) -> tuple[str, str]:
    slug = _slugify(name)
    rows = conn.execute("SELECT id FROM recipes WHERE slug = ?", (slug,)).fetchall()
    existing_ids = {r["id"] for r in rows}
    idx = 1
    while f"{slug}_{idx:03d}" in existing_ids:
        idx += 1
    return f"{slug}_{idx:03d}", slug


def _fetch_recipe_bundle(conn, recipe_id: str):
    row = conn.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Recipe '{recipe_id}' not found.")
    recipe = dict(row)
    ingredients = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM ingredients WHERE recipe_id = ? ORDER BY sort_order ASC",
            (recipe_id,),
        ).fetchall()
    ]
    steps = [
        dict(r)
        for r in conn.execute(
            """
            SELECT rs.id, rs.step_number, rs.title, rs.duration_seconds,
                   si.goal_text, si.avoid_text, si.original_process_text
            FROM recipe_steps rs
            JOIN step_instructions si ON si.step_id = rs.id
            WHERE rs.recipe_id = ?
            ORDER BY rs.step_number ASC
            """,
            (recipe_id,),
        ).fetchall()
    ]
    sheets = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM image_sheets WHERE recipe_id = ?",
            (recipe_id,),
        ).fetchall()
    ]
    crops = [
        dict(r)
        for r in conn.execute(
            """
            SELECT ci.*, rs.step_number, cc.x, cc.y, cc.width AS crop_width, cc.height AS crop_height
            FROM cropped_images ci
            JOIN recipe_steps rs ON rs.id = ci.step_id
            JOIN crop_coordinates cc ON cc.cropped_image_id = ci.id
            WHERE ci.recipe_id = ?
            ORDER BY rs.step_number ASC, ci.category ASC
            """,
            (recipe_id,),
        ).fetchall()
    ]
    ver_row = conn.execute("SELECT * FROM verification WHERE recipe_id = ?", (recipe_id,)).fetchone()
    verification = dict(ver_row) if ver_row else None
    return recipe, ingredients, steps, sheets, crops, verification


def _build_image_sheet_out(
    rid: str,
    category: str,
    file_path: str,
    width: int,
    height: int,
    cols: int,
    rows: int,
    uploaded_at: str,
) -> ImageSheetOut:
    p = Path(file_path)
    file_size_bytes = p.stat().st_size if p.exists() else 0
    ext = p.suffix.lower() or ".png"
    return ImageSheetOut(
        category=category,
        image_url=f"/api/recipes/{rid}/sheets/{category}/image?t={uploaded_at}",
        download_url=f"/api/recipes/{rid}/sheets/{category}/image?download=1&t={uploaded_at}",
        file_name=f"{rid}_{category}_sheet{ext}",
        width=width,
        height=height,
        file_size_bytes=file_size_bytes,
        cols=cols,
        rows=rows,
        uploaded_at=uploaded_at,
    )


def _to_recipe_detail(recipe, ingredients, steps, sheets, crops, verification) -> RecipeDetail:
    rid = recipe["id"]
    ts = recipe["updated_at"]
    return RecipeDetail(
        id=rid,
        slug=recipe["slug"],
        name=recipe["name"],
        category=recipe["category"],
        status=recipe["status"],
        text_approved=bool(recipe["text_approved"]),
        total_time_seconds=recipe.get("total_time_seconds", 0),
        source_document_name=recipe.get("source_document_name"),
        source_document_url=(
            f"/api/recipes/{rid}/source-document" if recipe.get("source_document_name") else None
        ),
        ingredients=[IngredientOut(**ing) for ing in ingredients],
        steps=[StepOut(**st) for st in steps],
        sheets=[
            _build_image_sheet_out(
                rid=rid,
                category=sh["category"],
                file_path=sh["file_path"],
                width=sh["width"],
                height=sh["height"],
                cols=sh["cols"],
                rows=sh["rows"],
                uploaded_at=sh["uploaded_at"],
            )
            for sh in sheets
        ],
        crops=[
            CroppedImageOut(
                id=c["id"],
                step_id=c["step_id"],
                step_number=c["step_number"],
                category=c["category"],
                image_url=f"/api/recipes/{rid}/crops/{c['category']}/{c['step_number']}?t={c['updated_at']}",
                width=c["width"],
                height=c["height"],
                phash=c["phash"],
                confirmed=bool(c["confirmed"]),
                coords=CropCoordinate(
                    x=c["x"],
                    y=c["y"],
                    width=c["crop_width"],
                    height=c["crop_height"],
                ),
            )
            for c in crops
        ],
        verification=(
            VerificationRecord(
                text_approved=bool(verification["text_approved"]),
                ingredients_verified=bool(verification["ingredients_verified"]),
                sheets_uploaded=bool(verification["sheets_uploaded"]),
                all_panels_mapped=bool(verification["all_panels_mapped"]),
                no_duplicates_confirmed=bool(verification["no_duplicates_confirmed"]),
                notes=verification["notes"],
                verified_at=verification["verified_at"],
            )
            if verification
            else None
        ),
        created_at=recipe["created_at"],
        updated_at=ts,
    )


@app.get("/api/health")
def health():
    return {"status": "ok", "dataset_dir": str(DATASET_DIR)}


@app.get("/api/recipes", response_model=List[RecipeSummary])
def list_recipes(
    q: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
):
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM recipes ORDER BY updated_at DESC").fetchall()
        results: List[RecipeSummary] = []
        for r in rows:
            rid = r["id"]
            if category and category.lower() != "all" and r["category"].lower() != category.lower():
                continue
            if status and status.lower() != "all" and r["status"].lower() != status.lower():
                continue
            if q:
                ql = q.lower()
                ing_match = conn.execute(
                    "SELECT 1 FROM ingredients WHERE recipe_id = ? AND lower(name) LIKE ?",
                    (rid, f"%{ql}%"),
                ).fetchone()
                if ql not in r["name"].lower() and ql not in r["category"].lower() and not ing_match:
                    continue

            step_count = conn.execute(
                "SELECT COUNT(*) FROM recipe_steps WHERE recipe_id = ?", (rid,)
            ).fetchone()[0]
            ing_count = conn.execute(
                "SELECT COUNT(*) FROM ingredients WHERE recipe_id = ?", (rid,)
            ).fetchone()[0]
            crop_count = conn.execute(
                "SELECT COUNT(*) FROM cropped_images WHERE recipe_id = ? AND confirmed = 1", (rid,)
            ).fetchone()[0]
            first_crop = conn.execute(
                """
                SELECT ci.category, rs.step_number, ci.updated_at
                FROM cropped_images ci
                JOIN recipe_steps rs ON rs.id = ci.step_id
                WHERE ci.recipe_id = ? AND ci.confirmed = 1
                ORDER BY rs.step_number ASC LIMIT 1
                """,
                (rid,),
            ).fetchone()
            thumb = (
                f"/api/recipes/{rid}/crops/{first_crop['category']}/{first_crop['step_number']}?t={first_crop['updated_at']}"
                if first_crop
                else None
            )
            results.append(
                RecipeSummary(
                    id=rid,
                    slug=r["slug"],
                    name=r["name"],
                    category=r["category"],
                    status=r["status"],
                    text_approved=bool(r["text_approved"]),
                    total_time_seconds=r["total_time_seconds"] if "total_time_seconds" in r.keys() else 0,
                    step_count=step_count,
                    ingredient_count=ing_count,
                    expected_image_count=step_count * 3,
                    cropped_image_count=crop_count,
                    thumbnail_url=thumb,
                    created_at=r["created_at"],
                    updated_at=r["updated_at"],
                )
            )
        return results


async def _ingest_uploaded_document(file: UploadFile) -> RecipeDetail:
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided.")
    suffix = Path(file.filename).suffix.lower()
    if suffix not in (".pdf", ".docx", ".doc", ".txt"):
        raise HTTPException(status_code=400, detail=f"Supported formats: PDF or DOCX (got {suffix}).")

    tmp_path = SAMPLES_DIR / f"_tmp_{utc_now_iso().replace(':', '-')}_{Path(file.filename).name}"
    content = await file.read()
    tmp_path.write_bytes(content)

    try:
        raw_text, _method = extract_raw_text(tmp_path)
        parsed = parse_recipe_text(raw_text, fallback_name=Path(file.filename).stem)
    except Exception as exc:
        tmp_path.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    now = utc_now_iso()
    with get_db() as conn:
        recipe_id, slug = _next_recipe_id(conn, parsed["name"])
        folder = get_recipe_folder(recipe_id)
        doc_dir = folder / "source_documents"
        doc_dir.mkdir(parents=True, exist_ok=True)
        final_doc_path = doc_dir / Path(file.filename).name
        shutil.move(str(tmp_path), str(final_doc_path))

        conn.execute(
            """
            INSERT INTO recipes (id, slug, name, category, status, text_approved, total_time_seconds,
                                 source_document_path, source_document_name, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'draft', 0, ?, ?, ?, ?, ?)
            """,
            (
                recipe_id,
                slug,
                parsed["name"],
                parsed["category"],
                parsed.get("total_time_seconds", 0),
                str(final_doc_path),
                final_doc_path.name,
                now,
                now,
            ),
        )
        for idx, ing in enumerate(parsed["ingredients"], start=1):
            conn.execute(
                "INSERT INTO ingredients (recipe_id, sort_order, name, quantity, unit) VALUES (?, ?, ?, ?, ?)",
                (recipe_id, idx, ing["name"], ing["quantity"], ing["unit"]),
            )
        for st in parsed["steps"]:
            step_id = f"{recipe_id}_step_{st['step_number']:02d}"
            conn.execute(
                "INSERT INTO recipe_steps (id, recipe_id, step_number, title, duration_seconds) VALUES (?, ?, ?, ?, ?)",
                (step_id, recipe_id, st["step_number"], st["title"], st.get("duration_seconds", 0)),
            )
            conn.execute(
                """
                INSERT INTO step_instructions (step_id, goal_text, avoid_text, original_process_text)
                VALUES (?, ?, ?, ?)
                """,
                (step_id, st["goal_text"], st["avoid_text"], st["original_process_text"]),
            )

        bundle = _fetch_recipe_bundle(conn, recipe_id)
        return _to_recipe_detail(*bundle)


@app.post("/api/recipes/upload-document", response_model=RecipeDetail)
async def upload_document(file: UploadFile = File(...)):
    return await _ingest_uploaded_document(file)


@app.post("/api/recipes/upload-documents", response_model=List[RecipeDetail])
async def upload_multiple_documents(files: List[UploadFile] = File(...)):
    if not files:
        raise HTTPException(status_code=400, detail="Select at least one PDF or DOCX file.")
    created: List[RecipeDetail] = []
    for f in files:
        created.append(await _ingest_uploaded_document(f))
    return created


@app.post("/api/recipes", response_model=RecipeDetail)
def create_recipe_manual(payload: RecipeCreate):
    now = utc_now_iso()
    total_time = payload.total_time_seconds or sum(s.duration_seconds for s in payload.steps)
    with get_db() as conn:
        recipe_id, slug = _next_recipe_id(conn, payload.name)
        get_recipe_folder(recipe_id)
        conn.execute(
            """
            INSERT INTO recipes (id, slug, name, category, status, text_approved, total_time_seconds, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'draft', 0, ?, ?, ?)
            """,
            (recipe_id, slug, payload.name.strip(), payload.category.strip() or "Breakfast", total_time, now, now),
        )
        for idx, ing in enumerate(payload.ingredients, start=1):
            conn.execute(
                "INSERT INTO ingredients (recipe_id, sort_order, name, quantity, unit) VALUES (?, ?, ?, ?, ?)",
                (recipe_id, idx, ing.name.strip(), ing.quantity.strip(), ing.unit.strip()),
            )
        for st in payload.steps:
            step_id = f"{recipe_id}_step_{st.step_number:02d}"
            conn.execute(
                "INSERT INTO recipe_steps (id, recipe_id, step_number, title, duration_seconds) VALUES (?, ?, ?, ?, ?)",
                (step_id, recipe_id, st.step_number, st.title.strip(), st.duration_seconds),
            )
            conn.execute(
                """
                INSERT INTO step_instructions (step_id, goal_text, avoid_text, original_process_text)
                VALUES (?, ?, ?, ?)
                """,
                (step_id, st.goal_text.strip(), st.avoid_text.strip(), st.original_process_text.strip()),
            )
        bundle = _fetch_recipe_bundle(conn, recipe_id)
        return _to_recipe_detail(*bundle)


@app.post("/api/recipes/sample/{sample_name}", response_model=RecipeDetail)
def create_from_sample(sample_name: str):
    """Create a fresh editable draft copy from a built-in sample (upma or chitrannam) or test fixture."""
    key = sample_name.lower()
    if key == "upma":
        src = UPMA_DATA
    elif key == "chitrannam":
        src = CHITRANNAM_DATA
    else:
        raise HTTPException(status_code=404, detail="Sample not found. Use 'upma' or 'chitrannam'.")

    now = utc_now_iso()
    with get_db() as conn:
        recipe_id, slug = _next_recipe_id(conn, src["name"])
        get_recipe_folder(recipe_id)
        conn.execute(
            """
            INSERT INTO recipes (id, slug, name, category, status, text_approved, total_time_seconds, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'draft', 0, ?, ?, ?)
            """,
            (recipe_id, slug, src["name"], src["category"], src.get("total_time_seconds", 0), now, now),
        )
        for idx, ing in enumerate(src["ingredients"], start=1):
            conn.execute(
                "INSERT INTO ingredients (recipe_id, sort_order, name, quantity, unit) VALUES (?, ?, ?, ?, ?)",
                (recipe_id, idx, ing["name"], ing["quantity"], ing["unit"]),
            )
        for st in src["steps"]:
            step_id = f"{recipe_id}_step_{st['step_number']:02d}"
            from .services.extractor import _extract_duration_seconds
            dur = st.get("duration_seconds") or _extract_duration_seconds(st["original_process_text"])
            conn.execute(
                "INSERT INTO recipe_steps (id, recipe_id, step_number, title, duration_seconds) VALUES (?, ?, ?, ?, ?)",
                (step_id, recipe_id, st["step_number"], st["title"], dur),
            )
            conn.execute(
                """
                INSERT INTO step_instructions (step_id, goal_text, avoid_text, original_process_text)
                VALUES (?, ?, ?, ?)
                """,
                (step_id, st["goal_text"], st["avoid_text"], st["original_process_text"]),
            )
        bundle = _fetch_recipe_bundle(conn, recipe_id)
        return _to_recipe_detail(*bundle)


@app.get("/api/recipes/{recipe_id}", response_model=RecipeDetail)
def get_recipe(recipe_id: str):
    with get_db() as conn:
        bundle = _fetch_recipe_bundle(conn, recipe_id)
        return _to_recipe_detail(*bundle)


@app.delete("/api/recipes/{recipe_id}")
def delete_recipe(recipe_id: str):
    with get_db() as conn:
        row = conn.execute("SELECT id FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Recipe not found.")
        conn.execute("DELETE FROM recipes WHERE id = ?", (recipe_id,))
    folder = DATASET_DIR / recipe_id
    if folder.exists():
        shutil.rmtree(folder, ignore_errors=True)
    return {"deleted": recipe_id}


@app.put("/api/recipes/{recipe_id}", response_model=RecipeDetail)
def update_recipe(recipe_id: str, payload: RecipeUpdate):
    now = utc_now_iso()
    with get_db() as conn:
        existing_row = conn.execute("SELECT id FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
        if not existing_row:
            raise HTTPException(status_code=404, detail="Recipe not found.")

        total_time = payload.total_time_seconds
        if total_time == 0:
            total_time = sum(s.duration_seconds for s in payload.steps)

        conn.execute(
            """
            UPDATE recipes SET name = ?, category = ?, total_time_seconds = ?, updated_at = ?, text_approved = 0, status = 'draft'
            WHERE id = ?
            """,
            (payload.name.strip(), payload.category.strip() or "Breakfast", total_time, now, recipe_id),
        )

        conn.execute("DELETE FROM ingredients WHERE recipe_id = ?", (recipe_id,))
        for idx, ing in enumerate(payload.ingredients, start=1):
            conn.execute(
                "INSERT INTO ingredients (recipe_id, sort_order, name, quantity, unit) VALUES (?, ?, ?, ?, ?)",
                (recipe_id, idx, ing.name.strip(), ing.quantity.strip(), ing.unit.strip()),
            )

        existing_steps = {
            r["id"]: dict(r)
            for r in conn.execute("SELECT id FROM recipe_steps WHERE recipe_id = ?", (recipe_id,)).fetchall()
        }
        incoming_ids = set()
        for st in payload.steps:
            sid = st.id if st.id and st.id in existing_steps else f"{recipe_id}_step_{st.step_number:02d}"
            # Ensure uniqueness if user renumbered
            while sid in incoming_ids:
                sid = f"{sid}_dup"
            incoming_ids.add(sid)
            if sid in existing_steps:
                conn.execute(
                    "UPDATE recipe_steps SET step_number = ?, title = ?, duration_seconds = ? WHERE id = ?",
                    (st.step_number, st.title.strip(), st.duration_seconds, sid),
                )
                conn.execute(
                    """
                    UPDATE step_instructions
                    SET goal_text = ?, avoid_text = ?, original_process_text = ?
                    WHERE step_id = ?
                    """,
                    (st.goal_text.strip(), st.avoid_text.strip(), st.original_process_text.strip(), sid),
                )
            else:
                conn.execute(
                    "INSERT INTO recipe_steps (id, recipe_id, step_number, title, duration_seconds) VALUES (?, ?, ?, ?, ?)",
                    (sid, recipe_id, st.step_number, st.title.strip(), st.duration_seconds),
                )
                conn.execute(
                    """
                    INSERT INTO step_instructions (step_id, goal_text, avoid_text, original_process_text)
                    VALUES (?, ?, ?, ?)
                    """,
                    (sid, st.goal_text.strip(), st.avoid_text.strip(), st.original_process_text.strip()),
                )

        for old_id in existing_steps:
            if old_id not in incoming_ids:
                conn.execute("DELETE FROM recipe_steps WHERE id = ?", (old_id,))

        bundle = _fetch_recipe_bundle(conn, recipe_id)
        return _to_recipe_detail(*bundle)


@app.get("/api/recipes/{recipe_id}/validate", response_model=ValidationResult)
def validate_recipe(recipe_id: str):
    with get_db() as conn:
        recipe, ingredients, steps, sheets, crops, _ = _fetch_recipe_bundle(conn, recipe_id)
        return validate_recipe_record(recipe, ingredients, steps, sheets, crops)


@app.post("/api/recipes/{recipe_id}/approve-text", response_model=RecipeDetail)
def approve_recipe_text(recipe_id: str):
    now = utc_now_iso()
    with get_db() as conn:
        recipe, ingredients, steps, sheets, crops, _ = _fetch_recipe_bundle(conn, recipe_id)
        validation = validate_recipe_record(recipe, ingredients, steps, sheets, crops)
        if not validation.valid:
            raise HTTPException(
                status_code=400,
                detail={"message": "Cannot approve text until all validation errors are fixed.", "errors": [e.model_dump() for e in validation.errors]},
            )
        conn.execute(
            "UPDATE recipes SET text_approved = 1, updated_at = ? WHERE id = ?",
            (now, recipe_id),
        )
        # Auto-generate initial prompts if not yet generated
        layout = compute_layout_preview(len(steps))
        prompts = generate_recipe_prompts(recipe, ingredients, steps, layout)
        for cat, ptxt in prompts.items():
            existing_p = conn.execute(
                "SELECT id FROM prompts WHERE recipe_id = ? AND category = ?", (recipe_id, cat)
            ).fetchone()
            if not existing_p:
                conn.execute(
                    "INSERT INTO prompts (recipe_id, category, prompt_text, updated_at) VALUES (?, ?, ?, ?)",
                    (recipe_id, cat, ptxt, now),
                )
        bundle = _fetch_recipe_bundle(conn, recipe_id)
        return _to_recipe_detail(*bundle)


@app.post("/api/layout/preview", response_model=LayoutPreviewResponse)
def preview_layout(cfg: LayoutConfig):
    return compute_layout_preview(
        step_count=cfg.step_count,
        cols=cfg.cols,
        rows=cfg.rows,
        aspect_ratio=cfg.aspect_ratio,
        panel_width=cfg.panel_width,
        gap_px=cfg.gap_px,
    )


@app.get("/api/prompts/word-template")
def get_word_template_prompt(
    step_count: int = Query(default=9, ge=1, le=100),
    dish_name: str = Query(default="<Dish Name>"),
    servings: int = Query(default=2, ge=1, le=50),
    cuisine: str = Query(default="Authentic Regional"),
):
    return {
        "step_count": step_count,
        "prompt_text": build_word_structure_template_prompt(
            step_count=step_count,
            dish_name=dish_name,
            servings=servings,
            cuisine=cuisine,
        ),
    }


@app.get("/api/recipes/{recipe_id}/prompts", response_model=PromptsResponse)
def get_prompts(
    recipe_id: str,
    regenerate: bool = False,
    cols: Optional[int] = None,
    rows: Optional[int] = None,
    aspect_ratio: str = "1:1",
    panel_width: int = 512,
    gap_px: int = 24,
    quality_tier: str = "hd",
    servings: int = 2,
    generation_mode: str = "sheet",
):
    now = utc_now_iso()
    with get_db() as conn:
        recipe, ingredients, steps, _, _, _ = _fetch_recipe_bundle(conn, recipe_id)
        prompt_rows = conn.execute("SELECT * FROM prompts WHERE recipe_id = ?", (recipe_id,)).fetchall()
        if regenerate or len(prompt_rows) < len(PROMPT_CATEGORIES):
            layout = compute_layout_preview(
                len(steps),
                cols=cols,
                rows=rows,
                aspect_ratio=aspect_ratio,
                panel_width=panel_width,
                gap_px=gap_px,
            )
            generated = generate_recipe_prompts(
                recipe,
                ingredients,
                steps,
                layout,
                quality_tier=quality_tier,
                servings=servings,
                generation_mode=generation_mode,
            )
            for cat, ptxt in generated.items():
                conn.execute(
                    """
                    INSERT INTO prompts (recipe_id, category, prompt_text, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(recipe_id, category) DO UPDATE SET prompt_text = excluded.prompt_text, updated_at = excluded.updated_at
                    """,
                    (recipe_id, cat, ptxt, now),
                )
            prompt_rows = conn.execute("SELECT * FROM prompts WHERE recipe_id = ?", (recipe_id,)).fetchall()

        meta = {
            "text_structure": (
                "Text Structure & Scaling Prompt",
                "Structured Word/PDF specification with recipe name, category, total time, ingredients table, 2D scaling, and all step timers/sections",
            ),
            "goal": ("Goal Image Sheet Prompt", "Show expected positive cooking results (expected version) for each step"),
            "avoid": ("Avoid Image Sheet Prompt", "Show cooking mistakes and unwanted results to prevent"),
            "original": ("Original Process Image Sheet Prompt", "Show actual cooking actions, utensils, timing, and stages"),
            "word_three_sheets": (
                "Word 3-Sheet Combined Document Prompt",
                "Combined Word (.docx) blueprint uniting Goal, Avoid, and Original Process image sheets with recipe text, timers, and scaling",
            ),
        }
        by_cat = {r["category"]: dict(r) for r in prompt_rows}
        items = [
            PromptItem(
                category=cat,
                title=meta[cat][0],
                purpose=meta[cat][1],
                prompt_text=by_cat[cat]["prompt_text"],
                updated_at=by_cat[cat]["updated_at"],
            )
            for cat in PROMPT_CATEGORIES
            if cat in by_cat
        ]
        return PromptsResponse(recipe_id=recipe_id, prompts=items)


@app.put("/api/recipes/{recipe_id}/prompts/{category}", response_model=PromptItem)
def update_prompt(recipe_id: str, category: str, payload: PromptUpdate):
    if category not in PROMPT_CATEGORIES:
        raise HTTPException(status_code=400, detail="Invalid prompt category.")
    now = utc_now_iso()
    with get_db() as conn:
        _fetch_recipe_bundle(conn, recipe_id)
        conn.execute(
            """
            INSERT INTO prompts (recipe_id, category, prompt_text, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(recipe_id, category) DO UPDATE SET prompt_text = excluded.prompt_text, updated_at = excluded.updated_at
            """,
            (recipe_id, category, payload.prompt_text, now),
        )
    titles = {
        "text_structure": (
            "Text Structure & Scaling Prompt",
            "Structured Word/PDF specification with recipe name, category, total time, ingredients table, 2D scaling, and all step timers/sections",
        ),
        "goal": ("Goal Image Sheet Prompt", "Show expected positive cooking results (expected version) for each step"),
        "avoid": ("Avoid Image Sheet Prompt", "Show cooking mistakes and unwanted results to prevent"),
        "original": ("Original Process Image Sheet Prompt", "Show actual cooking actions, utensils, timing, and stages"),
        "word_three_sheets": (
            "Word 3-Sheet Combined Document Prompt",
            "Combined Word (.docx) blueprint uniting Goal, Avoid, and Original Process image sheets with recipe text, timers, and scaling",
        ),
    }
    return PromptItem(
        category=category,
        title=titles[category][0],
        purpose=titles[category][1],
        prompt_text=payload.prompt_text,
        updated_at=now,
    )


def _clear_category_crops(conn, recipe_id: str, category: str) -> None:
    """Remove previously saved crops for a category when its source sheet image is replaced."""
    rows = conn.execute(
        "SELECT file_path FROM cropped_images WHERE recipe_id = ? AND category = ?",
        (recipe_id, category),
    ).fetchall()
    for r in rows:
        if r["file_path"]:
            Path(r["file_path"]).unlink(missing_ok=True)
    conn.execute(
        "DELETE FROM cropped_images WHERE recipe_id = ? AND category = ?",
        (recipe_id, category),
    )
    conn.execute(
        """
        UPDATE verification
        SET sheets_uploaded = 0, all_panels_mapped = 0, no_duplicates_confirmed = 0, verified_at = NULL
        WHERE recipe_id = ?
        """,
        (recipe_id,),
    )


@app.post("/api/recipes/{recipe_id}/sheets/upload-docx")
async def upload_three_sheets_from_docx(recipe_id: str, file: UploadFile = File(...)):
    """Extract Goal, Avoid, and Original Process sheet images from a single Word (.docx) document."""
    if not file.filename or not file.filename.lower().endswith(".docx"):
        raise HTTPException(status_code=400, detail="Please upload a .docx Word document containing the 3 sheet images.")

    tmp_path = SAMPLES_DIR / f"_tmp_sheets_{utc_now_iso().replace(':', '-')}_{Path(file.filename).name}"
    tmp_path.write_bytes(await file.read())
    try:
        extracted = extract_three_sheet_images_from_docx(tmp_path)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        tmp_path.unlink(missing_ok=True)

    with get_db() as conn:
        _, _, steps, _, _, _ = _fetch_recipe_bundle(conn, recipe_id)
        use_cols, use_rows = suggest_grid(max(1, len(steps)))
        folder = get_recipe_folder(recipe_id)
        sheet_dir = folder / "source_sheets"
        sheet_dir.mkdir(parents=True, exist_ok=True)
        now = utc_now_iso()

        uploaded_out: List[ImageSheetOut] = []
        for cat in CATEGORIES:
            if cat not in extracted:
                continue
            blob, ext = extracted[cat]
            for old_file in sheet_dir.glob(f"{cat}_sheet.*"):
                old_file.unlink(missing_ok=True)
            dest_path = sheet_dir / f"{cat}_sheet{ext}"
            dest_path.write_bytes(blob)
            w, h = get_image_dimensions(dest_path)
            _clear_category_crops(conn, recipe_id, cat)
            conn.execute(
                """
                INSERT INTO image_sheets (recipe_id, category, file_path, width, height, cols, rows, uploaded_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(recipe_id, category) DO UPDATE SET
                  file_path = excluded.file_path,
                  width = excluded.width,
                  height = excluded.height,
                  cols = excluded.cols,
                  rows = excluded.rows,
                  uploaded_at = excluded.uploaded_at
                """,
                (recipe_id, cat, str(dest_path), w, h, use_cols, use_rows, now),
            )
            uploaded_out.append(
                _build_image_sheet_out(
                    rid=recipe_id,
                    category=cat,
                    file_path=str(dest_path),
                    width=w,
                    height=h,
                    cols=use_cols,
                    rows=use_rows,
                    uploaded_at=now,
                )
            )
        conn.execute("UPDATE recipes SET status = 'draft', updated_at = ? WHERE id = ?", (now, recipe_id))
        return {
            "uploaded_categories": [s.category for s in uploaded_out],
            "sheets": [s.model_dump() for s in uploaded_out],
        }


@app.post("/api/recipes/{recipe_id}/sheets/{category}", response_model=ImageSheetOut)
async def upload_image_sheet(
    recipe_id: str,
    category: str,
    cols: Optional[int] = Form(default=None),
    rows: Optional[int] = Form(default=None),
    file: UploadFile = File(...),
):
    if category not in CATEGORIES:
        raise HTTPException(status_code=400, detail="Category must be goal, avoid, or original.")
    if not file.filename:
        raise HTTPException(status_code=400, detail="No image file uploaded.")

    with get_db() as conn:
        _, _, steps, _, _, _ = _fetch_recipe_bundle(conn, recipe_id)
        s_cols, s_rows = suggest_grid(max(1, len(steps)))
        use_cols = cols or s_cols
        use_rows = rows or s_rows

        folder = get_recipe_folder(recipe_id)
        sheet_dir = folder / "source_sheets"
        sheet_dir.mkdir(parents=True, exist_ok=True)
        ext = Path(file.filename).suffix.lower() or ".png"
        if ext not in (".png", ".jpg", ".jpeg", ".webp"):
            ext = ".png"
        for old_file in sheet_dir.glob(f"{category}_sheet.*"):
            old_file.unlink(missing_ok=True)
        dest_path = sheet_dir / f"{category}_sheet{ext}"
        dest_path.write_bytes(await file.read())

        try:
            w, h = get_image_dimensions(dest_path)
        except Exception as exc:
            dest_path.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail=f"Invalid image file: {exc}") from exc

        now = utc_now_iso()
        _clear_category_crops(conn, recipe_id, category)
        conn.execute(
            """
            INSERT INTO image_sheets (recipe_id, category, file_path, width, height, cols, rows, uploaded_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(recipe_id, category) DO UPDATE SET
              file_path = excluded.file_path,
              width = excluded.width,
              height = excluded.height,
              cols = excluded.cols,
              rows = excluded.rows,
              uploaded_at = excluded.uploaded_at
            """,
            (recipe_id, category, str(dest_path), w, h, use_cols, use_rows, now),
        )
        conn.execute("UPDATE recipes SET status = 'draft', updated_at = ? WHERE id = ?", (now, recipe_id))

        return _build_image_sheet_out(
            rid=recipe_id,
            category=category,
            file_path=str(dest_path),
            width=w,
            height=h,
            cols=use_cols,
            rows=use_rows,
            uploaded_at=now,
        )


@app.get("/api/recipes/{recipe_id}/sheets/{category}/image")
def get_sheet_image(recipe_id: str, category: str, download: bool = False):
    if category not in CATEGORIES:
        raise HTTPException(status_code=400, detail="Invalid category.")
    with get_db() as conn:
        row = conn.execute(
            "SELECT file_path FROM image_sheets WHERE recipe_id = ? AND category = ?",
            (recipe_id, category),
        ).fetchone()
        if not row or not Path(row["file_path"]).exists():
            raise HTTPException(status_code=404, detail="Sheet image not found.")
        p = Path(row["file_path"])
        if download:
            ext = p.suffix.lower() or ".png"
            return FileResponse(p, filename=f"{recipe_id}_{category}_sheet{ext}")
        return FileResponse(p)


@app.post("/api/recipes/{recipe_id}/sheets/{category}/auto-detect", response_model=AutoDetectResponse)
def auto_detect_sheet_panels(recipe_id: str, category: str):
    if category not in CATEGORIES:
        raise HTTPException(status_code=400, detail="Invalid category.")
    with get_db() as conn:
        _, _, steps, sheets, _, _ = _fetch_recipe_bundle(conn, recipe_id)
        sh = next((s for s in sheets if s["category"] == category), None)
        if not sh or not Path(sh["file_path"]).exists():
            raise HTTPException(status_code=404, detail=f"No {category} sheet uploaded yet.")

        method, panels = detect_panels_opencv(
            Path(sh["file_path"]),
            expected_count=max(1, len(steps)),
            cols=sh["cols"],
            rows=sh["rows"],
        )
        return AutoDetectResponse(category=category, method=method, panels=panels)


@app.post("/api/recipes/{recipe_id}/crops", response_model=CroppedImageOut)
def save_crop(recipe_id: str, payload: CropSaveRequest):
    now = utc_now_iso()
    with get_db() as conn:
        step = conn.execute(
            "SELECT id, step_number FROM recipe_steps WHERE id = ? AND recipe_id = ?",
            (payload.step_id, recipe_id),
        ).fetchone()
        if not step:
            raise HTTPException(status_code=404, detail="Step not found.")
        sh = conn.execute(
            "SELECT file_path FROM image_sheets WHERE recipe_id = ? AND category = ?",
            (recipe_id, payload.category),
        ).fetchone()
        if not sh or not Path(sh["file_path"]).exists():
            raise HTTPException(status_code=404, detail=f"Upload {payload.category} image sheet first.")

        folder = get_recipe_folder(recipe_id)
        dest_path = folder / payload.category / f"step_{step['step_number']:02d}.jpg"
        cw, ch, phash = crop_and_save_panel(Path(sh["file_path"]), dest_path, payload.coords)

        existing = conn.execute(
            "SELECT id FROM cropped_images WHERE step_id = ? AND category = ?",
            (payload.step_id, payload.category),
        ).fetchone()

        if existing:
            cid = existing["id"]
            conn.execute(
                """
                UPDATE cropped_images
                SET file_path = ?, width = ?, height = ?, phash = ?, confirmed = ?, updated_at = ?
                WHERE id = ?
                """,
                (str(dest_path), cw, ch, phash, 1 if payload.confirmed else 0, now, cid),
            )
            conn.execute(
                "UPDATE crop_coordinates SET x = ?, y = ?, width = ?, height = ? WHERE cropped_image_id = ?",
                (payload.coords.x, payload.coords.y, payload.coords.width, payload.coords.height, cid),
            )
        else:
            cur = conn.execute(
                """
                INSERT INTO cropped_images (recipe_id, step_id, category, file_path, width, height, phash, confirmed, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (recipe_id, payload.step_id, payload.category, str(dest_path), cw, ch, phash, 1 if payload.confirmed else 0, now),
            )
            cid = cur.lastrowid
            conn.execute(
                "INSERT INTO crop_coordinates (cropped_image_id, x, y, width, height) VALUES (?, ?, ?, ?, ?)",
                (cid, payload.coords.x, payload.coords.y, payload.coords.width, payload.coords.height),
            )

        conn.execute("UPDATE recipes SET status = 'draft', updated_at = ? WHERE id = ?", (now, recipe_id))
        return CroppedImageOut(
            id=cid,
            step_id=payload.step_id,
            step_number=step["step_number"],
            category=payload.category,
            image_url=f"/api/recipes/{recipe_id}/crops/{payload.category}/{step['step_number']}?t={now}",
            width=cw,
            height=ch,
            phash=phash,
            confirmed=payload.confirmed,
            coords=payload.coords,
        )


@app.post("/api/recipes/{recipe_id}/crops/remap")
def remap_crop(recipe_id: str, payload: CropRemapRequest):
    """Swap or move a cropped panel assignment from one step to another."""
    with get_db() as conn:
        _, _, steps, sheets, crops, _ = _fetch_recipe_bundle(conn, recipe_id)
        from_step = next((s for s in steps if s["id"] == payload.from_step_id), None)
        to_step = next((s for s in steps if s["id"] == payload.to_step_id), None)
        if not from_step or not to_step:
            raise HTTPException(status_code=404, detail="Step not found.")

        sh = next((s for s in sheets if s["category"] == payload.category), None)
        if not sh:
            raise HTTPException(status_code=404, detail="Sheet not found.")

        from_crop = next((c for c in crops if c["step_id"] == payload.from_step_id and c["category"] == payload.category), None)
        to_crop = next((c for c in crops if c["step_id"] == payload.to_step_id and c["category"] == payload.category), None)
        if not from_crop:
            raise HTTPException(status_code=404, detail="Source crop not found.")

        from_coords = CropCoordinate(
            x=from_crop["x"],
            y=from_crop["y"],
            width=from_crop["crop_width"],
            height=from_crop["crop_height"],
        )
        folder = get_recipe_folder(recipe_id)
        now = utc_now_iso()

        # Save from_coords onto to_step
        to_dest = folder / payload.category / f"step_{to_step['step_number']:02d}.jpg"
        cw, ch, phash = crop_and_save_panel(Path(sh["file_path"]), to_dest, from_coords)

        if to_crop:
            to_coords = CropCoordinate(
                x=to_crop["x"],
                y=to_crop["y"],
                width=to_crop["crop_width"],
                height=to_crop["crop_height"],
            )
            # Swap: save old to_coords onto from_step
            from_dest = folder / payload.category / f"step_{from_step['step_number']:02d}.jpg"
            fcw, fch, fphash = crop_and_save_panel(Path(sh["file_path"]), from_dest, to_coords)
            conn.execute(
                "UPDATE cropped_images SET width=?, height=?, phash=?, updated_at=? WHERE id=?",
                (fcw, fch, fphash, now, from_crop["id"]),
            )
            conn.execute(
                "UPDATE crop_coordinates SET x=?, y=?, width=?, height=? WHERE cropped_image_id=?",
                (to_coords.x, to_coords.y, to_coords.width, to_coords.height, from_crop["id"]),
            )
            conn.execute(
                "UPDATE cropped_images SET width=?, height=?, phash=?, updated_at=? WHERE id=?",
                (cw, ch, phash, now, to_crop["id"]),
            )
            conn.execute(
                "UPDATE crop_coordinates SET x=?, y=?, width=?, height=? WHERE cropped_image_id=?",
                (from_coords.x, from_coords.y, from_coords.width, from_coords.height, to_crop["id"]),
            )
        else:
            conn.execute("DELETE FROM cropped_images WHERE id = ?", (from_crop["id"],))
            cur = conn.execute(
                """
                INSERT INTO cropped_images (recipe_id, step_id, category, file_path, width, height, phash, confirmed, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (recipe_id, payload.to_step_id, payload.category, str(to_dest), cw, ch, phash, now),
            )
            conn.execute(
                "INSERT INTO crop_coordinates (cropped_image_id, x, y, width, height) VALUES (?, ?, ?, ?, ?)",
                (cur.lastrowid, from_coords.x, from_coords.y, from_coords.width, from_coords.height),
            )
    return {"remapped": True}


@app.get("/api/recipes/{recipe_id}/crops/{category}/{step_number}")
def get_cropped_image(recipe_id: str, category: str, step_number: int):
    if category not in CATEGORIES:
        raise HTTPException(status_code=400, detail="Invalid category.")
    path = DATASET_DIR / recipe_id / category / f"step_{step_number:02d}.jpg"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Cropped image not found.")
    return FileResponse(path)


@app.post("/api/recipes/{recipe_id}/verify", response_model=RecipeDetail)
def verify_and_generate_dataset(recipe_id: str, payload: VerificationConfirmRequest):
    now = utc_now_iso()
    with get_db() as conn:
        recipe, ingredients, steps, sheets, crops, _ = _fetch_recipe_bundle(conn, recipe_id)
        val = validate_recipe_record(recipe, ingredients, steps, sheets, crops)

        if not recipe["text_approved"]:
            raise HTTPException(status_code=400, detail="Recipe text must be approved before final verification.")
        if not val.valid:
            raise HTTPException(
                status_code=400,
                detail={"message": "Recipe has validation errors.", "errors": [e.model_dump() for e in val.errors]},
            )
        if val.sheets_uploaded < 3:
            raise HTTPException(
                status_code=400,
                detail=f"All 3 image sheets (Goal, Avoid, Original) are required. Currently uploaded: {val.sheets_uploaded}/3.",
            )
        if val.missing_crops:
            missing_steps = sorted({m["step_number"] for m in val.missing_crops})
            raise HTTPException(
                status_code=400,
                detail=f"Missing cropped images for {len(val.missing_crops)} panel(s), including Step(s): {missing_steps}.",
            )
        if val.duplicate_pairs and not payload.allow_warnings:
            raise HTTPException(
                status_code=400,
                detail="Duplicate images were detected. Review them or confirm override to proceed.",
            )

        conn.execute(
            """
            INSERT INTO verification (recipe_id, text_approved, ingredients_verified, sheets_uploaded,
                                      all_panels_mapped, no_duplicates_confirmed, notes, verified_at)
            VALUES (?, 1, 1, 1, 1, ?, ?, ?)
            ON CONFLICT(recipe_id) DO UPDATE SET
              text_approved = 1,
              ingredients_verified = 1,
              sheets_uploaded = 1,
              all_panels_mapped = 1,
              no_duplicates_confirmed = excluded.no_duplicates_confirmed,
              notes = excluded.notes,
              verified_at = excluded.verified_at
            """,
            (recipe_id, 0 if val.duplicate_pairs else 1, payload.notes, now),
        )
        conn.execute(
            "UPDATE recipes SET status = 'verified', updated_at = ? WHERE id = ?",
            (now, recipe_id),
        )

        bundle = _fetch_recipe_bundle(conn, recipe_id)
        write_recipe_json(*bundle)
        write_recipe_visual_exports(*bundle)
        return _to_recipe_detail(*bundle)


@app.get("/api/recipes/{recipe_id}/source-document")
def download_source_document(recipe_id: str):
    with get_db() as conn:
        row = conn.execute(
            "SELECT source_document_path, source_document_name FROM recipes WHERE id = ?",
            (recipe_id,),
        ).fetchone()
        if not row or not row["source_document_path"] or not Path(row["source_document_path"]).exists():
            raise HTTPException(status_code=404, detail="Source document not found.")
        return FileResponse(row["source_document_path"], filename=row["source_document_name"])


@app.get("/api/recipes/{recipe_id}/json")
def get_recipe_json_inline(recipe_id: str):
    with get_db() as conn:
        bundle = _fetch_recipe_bundle(conn, recipe_id)
        return build_recipe_json_payload(*bundle)


@app.get("/api/recipes/{recipe_id}/export/json")
def export_recipe_json(recipe_id: str):
    with get_db() as conn:
        bundle = _fetch_recipe_bundle(conn, recipe_id)
        json_path = write_recipe_json(*bundle)
        return FileResponse(json_path, filename=f"{recipe_id}_recipe.json", media_type="application/json")


@app.get("/api/recipes/{recipe_id}/export/pdf")
def export_recipe_pdf(recipe_id: str):
    with get_db() as conn:
        recipe, ingredients, steps, _, crops, _ = _fetch_recipe_bundle(conn, recipe_id)
        pdf_path = write_recipe_pdf(recipe, ingredients, steps, crops)
        return FileResponse(pdf_path, filename=f"{recipe_id}_recipe.pdf", media_type="application/pdf")


@app.get("/api/recipes/{recipe_id}/export/docx")
def export_recipe_docx(recipe_id: str):
    with get_db() as conn:
        recipe, ingredients, steps, _, crops, _ = _fetch_recipe_bundle(conn, recipe_id)
        docx_path = write_recipe_docx(recipe, ingredients, steps, crops)
        return FileResponse(
            docx_path,
            filename=f"{recipe_id}_recipe.docx",
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )


@app.get("/api/recipes/{recipe_id}/export/zip")
def export_recipe_zip(recipe_id: str, crops_only: bool = False):
    with get_db() as conn:
        bundle = _fetch_recipe_bundle(conn, recipe_id)
        write_recipe_json(*bundle)
        if not crops_only:
            write_recipe_visual_exports(*bundle)
    zip_path = build_recipe_zip(recipe_id, crops_only=crops_only)
    return FileResponse(zip_path, filename=zip_path.name, media_type="application/zip")


@app.get("/api/dataset/all/json")
def export_all_recipes_json():
    with get_db() as conn:
        ids = [r["id"] for r in conn.execute("SELECT id FROM recipes ORDER BY updated_at DESC").fetchall()]
        bundles = [_fetch_recipe_bundle(conn, rid) for rid in ids]
        return build_combined_dataset_payload(bundles, combined_name="All Recipes Unified Dataset", category="All")


@app.get("/api/dataset/all/zip")
def export_all_recipes_zip():
    with get_db() as conn:
        ids = [r["id"] for r in conn.execute("SELECT id FROM recipes ORDER BY updated_at DESC").fetchall()]
        if not ids:
            raise HTTPException(status_code=404, detail="No recipes available to export.")
        bundles = [_fetch_recipe_bundle(conn, rid) for rid in ids]
        for b in bundles:
            write_recipe_json(*b)
            write_recipe_visual_exports(*b)
        zip_path = build_combined_zip(bundles, combined_name="All Recipes Unified Dataset", category="All")
    return FileResponse(zip_path, filename="all_recipes_dataset.zip", media_type="application/zip")


@app.post("/api/dataset/combine")
def combine_recipes(payload: CombineRecipesRequest):
    if len(payload.recipe_ids) < 2:
        raise HTTPException(status_code=400, detail="Select at least 2 recipes to combine.")
    with get_db() as conn:
        bundles = [_fetch_recipe_bundle(conn, rid) for rid in payload.recipe_ids]
        combined_payload = build_combined_dataset_payload(
            bundles,
            combined_name=payload.combined_name,
            category=payload.category or "Combined",
        )
        if not payload.save_as_recipe:
            return combined_payload

        now = utc_now_iso()
        new_id, slug = _next_recipe_id(conn, combined_payload["dataset_name"])
        folder = get_recipe_folder(new_id)
        all_approved = all(bool(b[0]["text_approved"]) for b in bundles)
        all_verified = all(b[0]["status"] == "verified" for b in bundles)
        new_status = "verified" if all_verified else "draft"

        conn.execute(
            """
            INSERT INTO recipes (id, slug, name, category, status, text_approved, total_time_seconds, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                new_id,
                slug,
                combined_payload["dataset_name"],
                payload.category or "Combined",
                new_status,
                1 if all_approved else 0,
                combined_payload["total_time_seconds"],
                now,
                now,
            ),
        )

        for idx, ing in enumerate(combined_payload["ingredients"], start=1):
            conn.execute(
                "INSERT INTO ingredients (recipe_id, sort_order, name, quantity, unit) VALUES (?, ?, ?, ?, ?)",
                (new_id, idx, f"{ing['name']} ({ing['recipe_name']})", ing["quantity"], ing["unit"]),
            )

        # Build sequential steps and copy any confirmed cropped images from source recipes
        step_seq = 1
        for src_recipe, _, src_steps, _, src_crops, _ in bundles:
            crop_map = {(c["step_id"], c["category"]): c for c in src_crops}
            for st in src_steps:
                new_step_id = f"{new_id}_step_{step_seq:02d}"
                conn.execute(
                    "INSERT INTO recipe_steps (id, recipe_id, step_number, title, duration_seconds) VALUES (?, ?, ?, ?, ?)",
                    (
                        new_step_id,
                        new_id,
                        step_seq,
                        f"[{src_recipe['name']}] {st['title']}",
                        st.get("duration_seconds", 0),
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO step_instructions (step_id, goal_text, avoid_text, original_process_text)
                    VALUES (?, ?, ?, ?)
                    """,
                    (new_step_id, st["goal_text"], st["avoid_text"], st["original_process_text"]),
                )
                for cat in CATEGORIES:
                    src_crop = crop_map.get((st["id"], cat))
                    if src_crop and Path(src_crop["file_path"]).exists():
                        dest_img = folder / cat / f"step_{step_seq:02d}.jpg"
                        dest_img.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src_crop["file_path"], dest_img)
                        cur = conn.execute(
                            """
                            INSERT INTO cropped_images (recipe_id, step_id, category, file_path, width, height, phash, confirmed, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                new_id,
                                new_step_id,
                                cat,
                                str(dest_img),
                                src_crop["width"],
                                src_crop["height"],
                                src_crop["phash"],
                                src_crop["confirmed"],
                                now,
                            ),
                        )
                        conn.execute(
                            """
                            INSERT INTO crop_coordinates (cropped_image_id, x, y, width, height)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (cur.lastrowid, src_crop["x"], src_crop["y"], src_crop["crop_width"], src_crop["crop_height"]),
                        )
                step_seq += 1

        new_bundle = _fetch_recipe_bundle(conn, new_id)
        write_recipe_json(*new_bundle)
        return {
            "saved_recipe": _to_recipe_detail(*new_bundle).model_dump(),
            "dataset": combined_payload,
        }


@app.post("/api/dataset/combine/zip")
def combine_recipes_zip(payload: CombineRecipesRequest):
    if len(payload.recipe_ids) < 2:
        raise HTTPException(status_code=400, detail="Select at least 2 recipes to combine.")
    with get_db() as conn:
        bundles = [_fetch_recipe_bundle(conn, rid) for rid in payload.recipe_ids]
        zip_path = build_combined_zip(
            bundles,
            combined_name=payload.combined_name,
            category=payload.category or "Combined",
        )
    return FileResponse(zip_path, filename="combined_recipe_dataset.zip", media_type="application/zip")


@app.get("/api/samples/list")
def list_sample_files():
    files = []
    if SAMPLES_DIR.exists():
        for p in sorted(SAMPLES_DIR.iterdir()):
            if p.is_file() and not p.name.startswith("_tmp_"):
                files.append({"name": p.name, "size": p.stat().st_size, "url": f"/api/samples/download/{p.name}"})
    return files


@app.get("/api/samples/download/{filename}")
def download_sample_file(filename: str):
    safe_name = Path(filename).name
    path = SAMPLES_DIR / safe_name
    if not path.exists():
        raise HTTPException(status_code=404, detail="Sample file not found.")
    return FileResponse(path, filename=safe_name)


@app.get("/api/settings", response_model=SettingsPayload)
def get_settings():
    defaults = SettingsPayload().model_dump()
    with get_db() as conn:
        rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
        for r in rows:
            k, v = r["key"], r["value"]
            if k in defaults:
                if isinstance(defaults[k], int):
                    defaults[k] = int(v)
                else:
                    defaults[k] = v
    return SettingsPayload(**defaults)


@app.put("/api/settings", response_model=SettingsPayload)
def update_settings(payload: SettingsPayload):
    data = payload.model_dump()
    with get_db() as conn:
        for k, v in data.items():
            conn.execute(
                """
                INSERT INTO app_settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (k, str(v)),
            )
    return payload


FRONTEND_DIST = BASE_DIR / "frontend" / "dist"
if not FRONTEND_DIST.exists():
    FRONTEND_DIST = BASE_DIR.parent / "frontend" / "dist"
if FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="frontend")
