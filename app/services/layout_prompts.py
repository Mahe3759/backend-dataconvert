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


def build_word_structure_template_prompt(
    step_count: int = 9,
    dish_name: str = "<Dish Name>",
    servings: int = 2,
    cuisine: str = "Authentic Regional",
) -> str:
    layout = compute_layout_preview(max(1, step_count))
    clean_dish = (dish_name or "").strip() or "<Dish Name>"
    clean_cuisine = (cuisine or "").strip() or "Authentic Regional"
    empty_slots = (layout.cols * layout.rows) - layout.panels_per_sheet
    trailing_rule = (
        "All grid slots filled 1-to-1 (0 blank cells)."
        if empty_slots <= 0
        else f"Leave the last {empty_slots} trailing bottom-right slot(s) blank white."
    )
    return (
        f"CULINARY FLOW, TECHNIQUE & WORD / TEXT STRUCTURE PROMPT ({step_count} STEPS)\n"
        f"Act as a master culinary instructor and recipe developer. "
        f"Write an authentic, technically precise recipe for {clean_dish} containing STRICTLY {step_count} sequential cooking steps.\n\n"
        "STRICT SCALING & COUNT LOCK (MANDATORY):\n"
        f"- EXACT STEP COUNT: Output EXACTLY {step_count} steps numbered Step 01 through Step {step_count:02d}. "
        f"Do NOT output fewer steps, do NOT exceed Step {step_count:02d}, and do NOT merge or split steps.\n"
        f"- 1-TO-1 2D SCALING ALIGNMENT: Each step maps strictly to 1 Goal panel + 1 Avoid panel + 1 Original Process panel "
        f"({layout.panels_per_sheet} panels/sheet, {layout.cols} columns x {layout.rows} rows, {layout.sheet_width_px}x{layout.sheet_height_px} px, "
        f"{layout.panel_width_px}x{layout.panel_height_px} px/panel, {layout.gap_px}px gap; {layout.total_panels} total panels). {trailing_rule}\n"
        f"- STRICT SERVING & 3-COLUMN TABLE SCALING: Format ingredients in a 3-column table (`Ingredient` | `Quantity` | `Unit`) "
        f"scaled accurately for EXACTLY {max(1, servings)} serving(s). Keep numeric/amount in Quantity and descriptive unit/notes in Unit.\n"
        f"- NO TRAILING IMAGE NOTES: End the document IMMEDIATELY after the final Step {step_count:02d} Original Process lines. "
        "Do NOT add 'Image-Sheet Production Notes', image conversion text, or extra sections after the last step.\n\n"
        "COOKING FLOW, TECHNIQUE & DETAIL REQUIREMENTS:\n"
        f"- Cuisine Authenticity: Preserve traditional {clean_cuisine} cooking methods, ingredient order, and utensil usage.\n"
        "- Logical Cooking Flow: Ensure smooth step-to-step progression (prep -> heat setup -> tempering/aromatics -> primary cooking -> finishing/resting) "
        "so each step naturally continues the food state and cookware from the previous step.\n"
        "- Culinary Technique & Heat Control: State exact techniques (dry-roast, temper/crackle, sauté until translucent, simmer covered), "
        "utensil motions (continuous circular stirring, folding, gentle pressing), and exact flame/heat transitions.\n"
        "- Sensory & Visual Doneness Indicators: Describe observable visual cues (exact colour shade, oil separation, steam, bubbling, texture), "
        "aroma shifts, and exact timing windows for every step.\n\n"
        "OUTPUT FORMAT (use this exact structure in your Word .docx or PDF file):\n"
        f"Recipe name: {clean_dish}\n"
        f"Category: {clean_cuisine}\n"
        f"Servings: {max(1, servings)}\n"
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
        "Goal: <Expected visual result, colour, texture, aroma, and doneness indicator>\n"
        "Avoid: <Observable technique mistakes, wrong heat/moisture issues, and safety hazards>\n"
        "Original Process:\n"
        "<Heat level + exact culinary technique & utensil motion line 1>\n"
        "<State transition from previous step + visual cooking detail line 2>\n"
    )


def generate_recipe_prompts(
    recipe: Dict,
    ingredients: List[Dict],
    steps: List[Dict],
    layout: LayoutPreviewResponse,
    quality_tier: str = "hd",
    servings: int = 2,
    generation_mode: str = "sheet",
) -> Dict[str, str]:
    recipe_name = recipe["name"]
    category = recipe.get("category", "Cooking")
    total_time_sec = int(recipe.get("total_time_seconds") or 0)
    if total_time_sec == 0:
        total_time_sec = sum(int(s.get("duration_seconds") or 0) for s in steps)
    total_time_str = format_seconds_human(total_time_sec) if total_time_sec > 0 else "Not specified"

    quality_map = {
        "standard": "Standard Studio Quality (512px per panel, crisp lighting & clear textures)",
        "hd": "HD Food Photography Quality (1024px per panel / 3072x3072 px for 3x3 sheet, ultra-sharp ingredient detail)",
        "ultra_hd": "Ultra-HD 4K Editorial Food Photography (1536px+ per panel, studio macro food textures & natural steam)",
    }
    quality_desc = quality_map.get(quality_tier, quality_map["hd"])

    ing_summary = ", ".join(
        f"{ing['name']} ({(ing['quantity'] + ' ' + ing['unit']).strip()})".strip()
        for ing in ingredients
    )
    ing_table_lines = "\n".join(
        f"| {ing['name']} | {ing['quantity'] or '-'} | {ing['unit'] or '-'} |"
        for ing in ingredients
    )

    empty_slots = max(0, (layout.cols * layout.rows) - layout.panels_per_sheet)
    trailing_slot_rule = (
        "All grid slots are active (0 blank cells)."
        if empty_slots == 0
        else f"Leave ONLY the final {empty_slots} trailing bottom-right grid cell(s) completely plain white."
    )

    strict_scaling_block = (
        "STRICT 2D SCALING & GRID LOCK (DO NOT DEVIATE):\n"
        f"- Exact Sheet Canvas: {layout.sheet_width_px} x {layout.sheet_height_px} px ({layout.aspect_ratio} panel aspect ratio).\n"
        f"- Exact Grid Geometry: {layout.cols} columns x {layout.rows} rows ({layout.panel_width_px} x {layout.panel_height_px} px per panel).\n"
        f"- Exact Panel Count: Draw EXACTLY {layout.panels_per_sheet} food panels (Panel 01 to Panel {layout.panels_per_sheet:02d}) "
        f"ordered strictly left-to-right, top-to-bottom. {trailing_slot_rule}\n"
        f"- Exact Divider Margins: Separate all adjacent panels with crisp {layout.gap_px}px solid white borders so every panel crops cleanly.\n"
        "- Strict 1-to-1 Rule: NEVER merge 2 steps into 1 panel, NEVER split 1 step across 2 panels, NEVER skip, duplicate, or reorder any step.\n"
    )

    grid_desc = (
        f"a clean {layout.cols}-column by {layout.rows}-row storyboard sheet containing EXACTLY "
        f"{layout.panels_per_sheet} separated rectangular panels ({layout.aspect_ratio} aspect ratio, "
        f"{layout.sheet_width_px}x{layout.sheet_height_px} px exact sheet, "
        f"{layout.panel_width_px}x{layout.panel_height_px} px per panel, {layout.gap_px}px solid white dividers)"
    )

    master_image_quality_block = (
        "MASTER IMAGE QUALITY, DISH VERSION & TECHNIQUE PROMPT:\n"
        f"- Exact Dish & Dataset Version Lock: Every panel must accurately depict '{recipe_name}' ({category}) using ONLY "
        f"its exact recipe ingredients ({ing_summary}) in the correct culinary form for this dataset—never substitute a different dish or preparation style.\n"
        f"- Resolution & Style: {quality_desc}. Photorealistic culinary instructional photography.\n"
        "- Cooking Flow & Visual Progression: Depict the exact physical transformation of ingredients step by step "
        "(colour shift, moisture reduction, bubbling, grain/batter/dough texture, and steam) in strict chronological flow.\n"
        "- Culinary Technique Visibility: Clearly show hand posture, utensil angle (spatula stirring, ladling, tempering, "
        "shaping, straining), flame/heat state, and cookware depth.\n"
        "- Consistency Identity: Keep the exact same cookware, stove/prep counter, kitchen lighting, camera angle "
        "(45-degree overhead instructional view), and realistic human hands across every panel.\n"
        "- Composition: Centre the active cooking zone inside each panel boundary with clean margins so no subject or utensil is clipped.\n"
        "- NEGATIVE PROMPT: No cartoons, illustrations, plastic textures, distorted hands, extra fingers, duplicate utensils, "
        "watermarks, logos, random text, merged panels, extra panels, wrong dish version, or unrequested ingredients.\n"
    )

    mode_banner = (
        f"GENERATION STRATEGY (Individual Panels — {layout.panel_width_px}x{layout.panel_height_px} px each): "
        f"Generate EXACTLY {layout.panels_per_sheet} individual {layout.aspect_ratio} panels (Panel 01 to Panel {layout.panels_per_sheet:02d}) "
        f"and assemble into a {layout.cols}x{layout.rows} sheet ({layout.sheet_width_px}x{layout.sheet_height_px} px, {layout.gap_px}px white gap).\n"
        if generation_mode == "individual_panels"
        else f"GENERATION STRATEGY (Full Sheet Grid): Arrange into {grid_desc}, sequential left-to-right, top-to-bottom.\n"
    )

    common_rules = (
        f"Recipe Name: {recipe_name}\n"
        f"Category: {category} | Servings Target: {max(1, servings)}\n"
        f"Total Recipe Time: {total_time_str}\n"
        f"Total Steps: {len(steps)} (Scaling: {layout.panels_per_sheet} panels/sheet, {layout.total_panels} total panels across 3 sheets)\n"
        f"Ingredients: {ing_summary}.\n"
        f"{mode_banner}\n"
        f"{strict_scaling_block}\n"
        f"{master_image_quality_block}\n"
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
        "CULINARY ROLE: Master chef & culinary instructor documenting authentic technique, heat control, and sequential cooking flow.\n"
        f"Servings: {max(1, servings)}\n"
        f"Recipe Name: {recipe_name}\n"
        f"Category: {category}\n"
        f"Total Time: {total_time_str}\n"
        f"Total Steps: {len(steps)}\n\n"
        "STRICT SCALING, FLOW & TECHNIQUE RULES:\n"
        f"- Maintain EXACTLY {len(steps)} steps (Step 01 to Step {len(steps):02d}) aligned 1-to-1 with the {layout.cols}x{layout.rows} image grids.\n"
        "- Maintain unbroken step-to-step continuity of vessel, heat level, moisture, and texture.\n"
        "- Detail exact culinary actions, utensil movement, timings, and observable sensory doneness cues (colour, aroma, consistency).\n\n"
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

    def format_panel_list(lines: List[str]) -> str:
        if generation_mode == "individual_panels":
            return "\n\n".join(
                f"--- {ln}\n"
                f"[Exact size: {layout.panel_width_px}x{layout.panel_height_px} px ({layout.aspect_ratio}) | "
                f"Photorealistic {quality_tier.upper()} culinary technique photo for '{recipe_name}', "
                "continuous cookware/lighting/camera angle, clear food state transition & utensil technique, "
                "centred subject, no watermarks/cartoons/distorted hands/random text]"
                for ln in lines
            )
        return "\n".join(lines)

    def step_grid_tag(idx: int) -> str:
        r = (idx // max(1, layout.cols)) + 1
        c = (idx % max(1, layout.cols)) + 1
        return f"Row {r}, Col {c}"

    def step_flow_hint(idx: int) -> str:
        if idx == 0:
            return "initial stage"
        prev_title = steps[idx - 1]["title"]
        return f"continuing from Step {steps[idx - 1]['step_number']:02d} ({prev_title})"

    goal_lines = [
        f"Panel {s['step_number']:02d} [{step_grid_tag(idx)}] ({s['title']}){step_time_tag(s)} [{step_flow_hint(idx)}]: "
        f"Show the exact target cooking result, colour, texture, and doneness — {s['goal_text'].replace(chr(10), ' ')}"
        for idx, s in enumerate(steps)
    ]
    avoid_lines = [
        f"Panel {s['step_number']:02d} [{step_grid_tag(idx)}] ({s['title']}){step_time_tag(s)} [{step_flow_hint(idx)}]: "
        f"Show the observable culinary mistake and defective food texture/heat error to avoid — {s['avoid_text'].replace(chr(10), ' ')}"
        for idx, s in enumerate(steps)
    ]
    original_lines = [
        f"Panel {s['step_number']:02d} [{step_grid_tag(idx)}] ({s['title']}){step_time_tag(s)} [{step_flow_hint(idx)}]: "
        f"Show the exact cooking technique in action (hand grip, utensil movement, heat/flame state, ingredient interaction) — "
        f"{s['original_process_text'].replace(chr(10), ' ')}"
        for idx, s in enumerate(steps)
    ]

    goal_prompt = (
        "PROMPT TYPE: GOAL SHEET (Expected Positive Cooking Results)\n"
        + common_rules
        + "Panel-by-Panel Expected Results:\n"
        + format_panel_list(goal_lines)
    )

    avoid_prompt = (
        "PROMPT TYPE: AVOID SHEET (Common Mistakes & Unwanted Results)\n"
        + common_rules
        + "Panel-by-Panel Mistakes to Depict Clearly:\n"
        + format_panel_list(avoid_lines)
    )

    original_prompt = (
        "PROMPT TYPE: ORIGINAL PROCESS SHEET (Step-by-Step Cooking Actions)\n"
        + common_rules
        + "Panel-by-Panel Cooking Actions (include hands, utensils, ingredients, heat level, timing):\n"
        + format_panel_list(original_lines)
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
        "3. VISUAL QUALITY & CONSISTENCY STANDARD:\n"
        f"{master_image_quality_block}\n"
        "4. THREE LABELED IMAGE SHEET SECTIONS (insert each generated sheet image directly under its heading):\n"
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
