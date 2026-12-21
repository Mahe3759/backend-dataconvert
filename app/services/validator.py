from typing import Dict, List
from ..config import CATEGORIES
from ..schemas import ValidationIssue, ValidationResult


def validate_recipe_record(
    recipe: Dict,
    ingredients: List[Dict],
    steps: List[Dict],
    sheets: List[Dict],
    crops: List[Dict],
) -> ValidationResult:
    errors: List[ValidationIssue] = []
    warnings: List[ValidationIssue] = []

    if not (recipe.get("name") or "").strip():
        errors.append(
            ValidationIssue(
                code="MISSING_RECIPE_NAME",
                severity="error",
                field="name",
                message="Recipe name is required.",
            )
        )

    if not ingredients:
        errors.append(
            ValidationIssue(
                code="NO_INGREDIENTS",
                severity="error",
                field="ingredients",
                message="At least one ingredient is required.",
            )
        )
    else:
        for idx, ing in enumerate(ingredients, start=1):
            if not (ing.get("name") or "").strip():
                errors.append(
                    ValidationIssue(
                        code="EMPTY_INGREDIENT_NAME",
                        severity="error",
                        field=f"ingredients[{idx}]",
                        message=f"Ingredient #{idx} is missing a name.",
                    )
                )
            if not (ing.get("quantity") or "").strip():
                errors.append(
                    ValidationIssue(
                        code="MISSING_INGREDIENT_QUANTITY",
                        severity="error",
                        field=f"ingredients[{idx}].quantity",
                        message=f"Ingredient '{ing.get('name') or f'#{idx}'}' is missing a quantity.",
                    )
                )

    if not steps:
        errors.append(
            ValidationIssue(
                code="NO_STEPS",
                severity="error",
                field="steps",
                message="At least one cooking step is required.",
            )
        )
    else:
        seen_numbers = set()
        for step in steps:
            snum = step["step_number"]
            if snum in seen_numbers:
                errors.append(
                    ValidationIssue(
                        code="DUPLICATE_STEP_NUMBER",
                        severity="error",
                        field="steps",
                        step_number=snum,
                        message=f"Duplicate step number detected: Step {snum:02d}.",
                    )
                )
            seen_numbers.add(snum)

            if not (step.get("title") or "").strip():
                warnings.append(
                    ValidationIssue(
                        code="MISSING_STEP_TITLE",
                        severity="warning",
                        field="title",
                        step_number=snum,
                        message=f"Step {snum:02d} has no title.",
                    )
                )
            if not (step.get("goal_text") or "").strip():
                errors.append(
                    ValidationIssue(
                        code="MISSING_GOAL_TEXT",
                        severity="error",
                        field="goal_text",
                        step_number=snum,
                        message=f"Step {snum:02d} is missing Goal text.",
                    )
                )
            if not (step.get("avoid_text") or "").strip():
                errors.append(
                    ValidationIssue(
                        code="MISSING_AVOID_TEXT",
                        severity="error",
                        field="avoid_text",
                        step_number=snum,
                        message=f"Step {snum:02d} is missing Avoid text.",
                    )
                )
            if not (step.get("original_process_text") or "").strip():
                errors.append(
                    ValidationIssue(
                        code="MISSING_ORIGINAL_TEXT",
                        severity="error",
                        field="original_process_text",
                        step_number=snum,
                        message=f"Step {snum:02d} is missing Original Process instructions.",
                    )
                )

    step_count = len(steps)
    expected_images = step_count * 3

    sheet_cats = {s["category"] for s in sheets}
    for cat in CATEGORIES:
        if cat not in sheet_cats:
            warnings.append(
                ValidationIssue(
                    code="MISSING_IMAGE_SHEET",
                    severity="warning",
                    field="sheets",
                    message=f"The {cat.capitalize()} image sheet has not been uploaded yet.",
                )
            )

    crop_lookup = {(c["step_id"], c["category"]): c for c in crops}
    missing_crops: List[dict] = []
    confirmed_count = 0
    for step in steps:
        for cat in CATEGORIES:
            crop = crop_lookup.get((step["id"], cat))
            if not crop or not crop.get("confirmed"):
                missing_crops.append(
                    {
                        "step_id": step["id"],
                        "step_number": step["step_number"],
                        "category": cat,
                    }
                )
            else:
                confirmed_count += 1

    # Duplicate check using dhash similarity across confirmed crops
    duplicate_pairs: List[dict] = []
    confirmed_list = [c for c in crops if c.get("confirmed") and c.get("phash")]
    step_num_by_id = {s["id"]: s["step_number"] for s in steps}
    for i in range(len(confirmed_list)):
        for j in range(i + 1, len(confirmed_list)):
            a = confirmed_list[i]
            b = confirmed_list[j]
            if a["phash"] and b["phash"] and _hamming_hex(a["phash"], b["phash"]) <= 2:
                duplicate_pairs.append(
                    {
                        "a_step": step_num_by_id.get(a["step_id"], 0),
                        "a_category": a["category"],
                        "b_step": step_num_by_id.get(b["step_id"], 0),
                        "b_category": b["category"],
                    }
                )

    for dup in duplicate_pairs:
        warnings.append(
            ValidationIssue(
                code="DUPLICATE_IMAGE_DETECTED",
                severity="warning",
                field="crops",
                step_number=dup["b_step"],
                message=(
                    f"Possible duplicate image: {dup['a_category']} Step {dup['a_step']:02d} "
                    f"and {dup['b_category']} Step {dup['b_step']:02d} look visually identical."
                ),
            )
        )

    return ValidationResult(
        valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        step_count=step_count,
        expected_images=expected_images,
        sheets_uploaded=len(sheet_cats),
        crops_confirmed=confirmed_count,
        missing_crops=missing_crops,
        duplicate_pairs=duplicate_pairs,
    )


def _hamming_hex(h1: str, h2: str) -> int:
    if len(h1) != len(h2):
        return 64
    return bin(int(h1, 16) ^ int(h2, 16)).count("1")
