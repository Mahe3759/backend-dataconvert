import json
import zipfile
from pathlib import Path
from typing import Dict, List, Tuple

from ..config import CATEGORIES, DATASET_DIR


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
