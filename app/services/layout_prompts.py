import math
from typing import Dict, List, Optional, Tuple

from ..schemas import LayoutCell, LayoutPreviewResponse
from .dataset_export import format_seconds_human


def suggest_grid(step_count: int) -> Tuple[int, int]:
    """Choose an ergonomic (cols, rows) layout for step_count panels."""
    presets = {
        9: (3, 3),
        10: (5, 2),
        12: (4, 3),
        15: (5, 3),
        16: (4, 4),
        20: (5, 4),
        24: (6, 4),
        25: (5, 5),
        30: (6, 5),
    }
    if step_count in presets:
        return presets[step_count]
    cols = math.ceil(math.sqrt(step_count))
    rows = math.ceil(step_count / cols)
    if rows > cols:
        cols, rows = rows, cols
    return cols, rows


def aspect_dimensions(panel_width: int, aspect_ratio: str) -> Tuple[int, int]:
    if aspect_ratio == "4:3":
        return panel_width, round(panel_width * 3 / 4)
    if aspect_ratio == "16:9":
        return panel_width, round(panel_width * 9 / 16)
    return panel_width, panel_width


def compute_layout_preview(
    step_count: int,
    cols: Optional[int] = None,
    rows: Optional[int] = None,
    aspect_ratio: str = "1:1",
    panel_width: int = 512,
    gap_px: int = 24,
) -> LayoutPreviewResponse:
    s_cols, s_rows = suggest_grid(step_count)
    cols = cols or s_cols
    rows = rows or s_rows
    while cols * rows < step_count:
        rows += 1

    p_w, p_h = aspect_dimensions(panel_width, aspect_ratio)
    sheet_w = cols * p_w + (cols + 1) * gap_px
    sheet_h = rows * p_h + (rows + 1) * gap_px

    min_p_w, min_p_h = aspect_dimensions(512, aspect_ratio)
    min_sheet_w = cols * min_p_w + (cols + 1) * 16
    min_sheet_h = rows * min_p_h + (rows + 1) * 16

    cells: List[LayoutCell] = []
    for idx in range(step_count):
        r = idx // cols
        c = idx % cols
        x_px = gap_px + c * (p_w + gap_px)
        y_px = gap_px + r * (p_h + gap_px)
        cells.append(
            LayoutCell(
                step_number=idx + 1,
                row=r + 1,
                col=c + 1,
                x_px=x_px,
                y_px=y_px,
                width_px=p_w,
                height_px=p_h,
                norm_x=round(x_px / sheet_w, 6),
                norm_y=round(y_px / sheet_h, 6),
                norm_w=round(p_w / sheet_w, 6),
                norm_h=round(p_h / sheet_h, 6),
            )
        )

    guidelines = [
        f"Arrange {step_count} distinct panels in a {cols} columns × {rows} rows grid.",
        f"Leave at least {gap_px}px clean neutral border/gutter between adjacent panels.",
        f"Recommended export size: {sheet_w} × {sheet_h} px (minimum {min_sheet_w} × {min_sheet_h} px).",
        "Keep utensils, stove/pan, and ingredient appearance consistent across all steps.",
        "Do not rely solely on AI-rendered step numbers; verify panel mapping in the crop editor.",
    ]

    return LayoutPreviewResponse(
        step_count=step_count,
        panels_per_sheet=step_count,
        total_panels=step_count * 3,
        cols=cols,
        rows=rows,
        aspect_ratio=aspect_ratio,
        panel_width_px=p_w,
        panel_height_px=p_h,
        gap_px=gap_px,
        sheet_width_px=sheet_w,
        sheet_height_px=sheet_h,
        min_recommended_width_px=min_sheet_w,
        min_recommended_height_px=min_sheet_h,
        guidelines=guidelines,
        cells=cells,
    )


def build_word_structure_template_prompt(step_count: int = 9) -> str:
    layout = compute_layout_preview(max(1, step_count))
    return (
        f"WORD / TEXT RECIPE STRUCTURE & SCALING PROMPT ({step_count} STEPS)\n"
        "Use this exact structure in your Word (.docx) or PDF file so all fields, ingredient table rows, "
        "timers, and steps are recognized automatically:\n\n"
        "Recipe name: <Dish Name>\n"
        "Category: <Breakfast / Rice Dishes / Curry / Snack>\n"
        "Total time: <Total Cooking + Prep Time, e.g. 20 minutes>\n"
        f"Total steps: {step_count}\n\n"
        "2D SCALING TARGET:\n"
        f"- Steps: {step_count} | Image Sheets: 3 (Goal, Avoid, Original Process)\n"
        f"- Total Panels: {layout.total_panels} ({layout.panels_per_sheet} per sheet)\n"
        f"- Suggested Grid: {layout.cols} columns x {layout.rows} rows ({layout.sheet_width_px}x{layout.sheet_height_px} px)\n\n"
        "Ingredients (Word Table Format):\n"
        "| Ingredient | Quantity | Unit |\n"
        "| Rava | 1 | cup |\n"
        "| Onion | 1 | medium |\n\n"
        f"Instructions ({step_count} steps; repeat for Step 01 through Step {step_count:02d}):\n"
        "Step 01 — <Step Title>\n"
        "Time: <Step duration, e.g. 4 minutes>\n"
        "Goal: <Expected cooking result / expected version>\n"
        "Avoid: <Mistakes to prevent>\n"
        "Original Process:\n"
        "<Actual cooking action line 1>\n"
        "<Actual cooking action line 2>\n"
    )


def generate_recipe_prompts(
    recipe: Dict,
    ingredients: List[Dict],
    steps: List[Dict],
    layout: LayoutPreviewResponse,
) -> Dict[str, str]:
    recipe_name = recipe["name"]
    category = recipe.get("category", "Cooking")
    total_time_sec = int(recipe.get("total_time_seconds") or 0)
    if total_time_sec == 0:
        total_time_sec = sum(int(s.get("duration_seconds") or 0) for s in steps)
    total_time_str = format_seconds_human(total_time_sec) if total_time_sec > 0 else "Not specified"

    ing_summary = ", ".join(
        f"{ing['name']} ({(ing['quantity'] + ' ' + ing['unit']).strip()})".strip()
        for ing in ingredients
    )
    ing_table_lines = "\n".join(
        f"| {ing['name']} | {ing['quantity'] or '-'} | {ing['unit'] or '-'} |"
        for ing in ingredients
    )

    grid_desc = (
        f"a clean {layout.cols}-column by {layout.rows}-row storyboard sheet containing exactly "
        f"{layout.panels_per_sheet} separated rectangular panels ({layout.aspect_ratio} aspect ratio, "
        f"{layout.sheet_width_px}x{layout.sheet_height_px} px target, "
        f"{layout.panel_width_px}x{layout.panel_height_px} px per panel, {layout.gap_px}px white dividers)"
    )

    common_rules = (
        f"Recipe Name: {recipe_name}\n"
        f"Category: {category}\n"
        f"Total Recipe Time: {total_time_str}\n"
        f"Total Steps: {len(steps)} (Scaling: {layout.panels_per_sheet} panels/sheet, {layout.total_panels} total panels across 3 sheets)\n"
        f"Ingredients: {ing_summary}.\n"
        f"Layout & Scaling: Create {grid_desc}.\n"
        "Visual Consistency Rules: Use realistic culinary photography style, natural warm kitchen lighting, "
        "consistent cookware and surface across every panel, clear visual separation between panels with solid "
        "white borders so each panel can be cropped cleanly without clipping. Sequential order left-to-right, top-to-bottom. "
        "Do not skip or duplicate any step.\n\n"
    )

    def step_time_tag(s: Dict) -> str:
        d = int(s.get("duration_seconds") or 0)
        return f" [Time: {format_seconds_human(d)}]" if d > 0 else ""

    text_step_blocks = "\n\n".join(
        f"Step {s['step_number']:02d} — {s['title']}\n"
        f"Time: {format_seconds_human(int(s.get('duration_seconds') or 0)) if int(s.get('duration_seconds') or 0) > 0 else 'As needed'}\n"
        f"Goal (Expected Version): {s['goal_text']}\n"
        f"Avoid: {s['avoid_text']}\n"
        f"Original Process:\n{s['original_process_text']}"
        for s in steps
    )

    text_structure_prompt = (
        "PROMPT TYPE: STRUCTURED RECIPE TEXT & 2D SCALING SPECIFICATION\n"
        f"Recipe Name: {recipe_name}\n"
        f"Category: {category}\n"
        f"Total Time: {total_time_str}\n"
        f"Total Steps: {len(steps)}\n\n"
        "2D SCALING & DATASET SUMMARY:\n"
        f"- Panels per sheet: {layout.panels_per_sheet} ({layout.cols} columns x {layout.rows} rows)\n"
        f"- Total image panels required: {layout.total_panels} (Goal: {len(steps)}, Avoid: {len(steps)}, Original Process: {len(steps)})\n"
        f"- Sheet dimensions: {layout.sheet_width_px} x {layout.sheet_height_px} px "
        f"(Panel: {layout.panel_width_px} x {layout.panel_height_px} px, Aspect: {layout.aspect_ratio}, Gap: {layout.gap_px} px)\n\n"
        "INGREDIENTS TABLE:\n"
        "| Ingredient | Quantity | Unit |\n"
        f"{ing_table_lines}\n\n"
        "STRUCTURED STEPS (with Time, Goal / Expected Version, Avoid, Original Process):\n"
        f"{text_step_blocks}"
    )

    goal_lines = [
        f"Panel {s['step_number']:02d} ({s['title']}){step_time_tag(s)}: Show the ideal target cooking result (expected version) — "
        f"{s['goal_text'].replace(chr(10), ' ')}"
        for s in steps
    ]
    avoid_lines = [
        f"Panel {s['step_number']:02d} ({s['title']}){step_time_tag(s)}: Show the culinary mistake to avoid — "
        f"{s['avoid_text'].replace(chr(10), ' ')}"
        for s in steps
    ]
    original_lines = [
        f"Panel {s['step_number']:02d} ({s['title']}){step_time_tag(s)}: Show the active cooking process — "
        f"{s['original_process_text'].replace(chr(10), ' ')}"
        for s in steps
    ]

    goal_prompt = (
        "PROMPT TYPE: GOAL SHEET (Expected Positive Cooking Results)\n"
        + common_rules
        + "Panel-by-Panel Expected Results:\n"
        + "\n".join(goal_lines)
    )

    avoid_prompt = (
        "PROMPT TYPE: AVOID SHEET (Common Mistakes & Unwanted Results)\n"
        + common_rules
        + "Panel-by-Panel Mistakes to Depict Clearly:\n"
        + "\n".join(avoid_lines)
    )

    original_prompt = (
        "PROMPT TYPE: ORIGINAL PROCESS SHEET (Step-by-Step Cooking Actions)\n"
        + common_rules
        + "Panel-by-Panel Cooking Actions (include hands, utensils, ingredients, timing):\n"
        + "\n".join(original_lines)
    )

    word_three_sheets_prompt = (
        "PROMPT TYPE: WORD (.DOCX) 3-IMAGE COMBINED SHEET CONSTRUCTION PROMPT\n"
        "Purpose: Build ONE structured Word (.docx) document that combines the recipe metadata, ingredients, "
        "scaling summary, and ALL THREE generated image sheets (Goal, Avoid, Original Process) so you can upload "
        "that single Word file in Step 4 and have Recipe Studio automatically detect all 3 sheets.\n\n"
        "1. WORD DOCUMENT HEADER & METADATA:\n"
        f"Recipe name: {recipe_name}\n"
        f"Category: {category}\n"
        f"Total time: {total_time_str}\n"
        f"Total steps: {len(steps)} | 2D Scaling: {layout.cols} cols x {layout.rows} rows "
        f"({layout.sheet_width_px}x{layout.sheet_height_px} px per sheet, {layout.total_panels} total panels)\n\n"
        "2. INGREDIENTS TABLE (in Word):\n"
        "| Ingredient | Quantity | Unit |\n"
        f"{ing_table_lines}\n\n"
        "3. THREE LABELED IMAGE SHEET SECTIONS (insert each generated sheet image directly under its heading):\n"
        "--- SECTION 1 ---\n"
        "Heading: Goal Image Sheet\n"
        "[Insert Goal Sheet Image Here — "
        f"{layout.panels_per_sheet} panels in {layout.cols}x{layout.rows} grid]\n"
        + "\n".join(goal_lines)
        + "\n\n--- SECTION 2 ---\n"
        "Heading: Avoid Image Sheet\n"
        "[Insert Avoid Sheet Image Here — "
        f"{layout.panels_per_sheet} panels in {layout.cols}x{layout.rows} grid]\n"
        + "\n".join(avoid_lines)
        + "\n\n--- SECTION 3 ---\n"
        "Heading: Original Process Image Sheet\n"
        "[Insert Original Process Sheet Image Here — "
        f"{layout.panels_per_sheet} panels in {layout.cols}x{layout.rows} grid]\n"
        + "\n".join(original_lines)
    )

    return {
        "text_structure": text_structure_prompt,
        "goal": goal_prompt,
        "avoid": avoid_prompt,
        "original": original_prompt,
        "word_three_sheets": word_three_sheets_prompt,
    }
