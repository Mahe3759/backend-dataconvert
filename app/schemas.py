from typing import List, Literal, Optional
from pydantic import BaseModel, Field


CategoryLiteral = Literal["goal", "avoid", "original"]
PromptCategoryLiteral = Literal["text_structure", "goal", "avoid", "original", "word_three_sheets"]


class IngredientIn(BaseModel):
    name: str
    quantity: str = ""
    unit: str = ""


class IngredientOut(IngredientIn):
    id: int
    sort_order: int


class StepIn(BaseModel):
    id: Optional[str] = None
    step_number: int
    title: str
    duration_seconds: int = Field(default=0, ge=0, le=86400)
    goal_text: str = ""
    avoid_text: str = ""
    original_process_text: str = ""


class StepOut(StepIn):
    id: str


class CropCoordinate(BaseModel):
    x: float = Field(ge=0.0, le=1.0)
    y: float = Field(ge=0.0, le=1.0)
    width: float = Field(gt=0.0, le=1.0)
    height: float = Field(gt=0.0, le=1.0)


class CroppedImageOut(BaseModel):
    id: int
    step_id: str
    step_number: int
    category: CategoryLiteral
    image_url: str
    width: int
    height: int
    phash: str
    confirmed: bool
    coords: CropCoordinate


class ImageSheetOut(BaseModel):
    category: CategoryLiteral
    image_url: str
    download_url: Optional[str] = None
    file_name: Optional[str] = None
    width: int
    height: int
    file_size_bytes: int = 0
    cols: int
    rows: int
    uploaded_at: str


class RecipeUpdate(BaseModel):
    name: str
    category: str = "Breakfast"
    total_time_seconds: int = Field(default=0, ge=0, le=864000)
    ingredients: List[IngredientIn]
    steps: List[StepIn]


class RecipeCreate(RecipeUpdate):
    pass


class RecipeSummary(BaseModel):
    id: str
    slug: str
    name: str
    category: str
    status: str
    text_approved: bool
    total_time_seconds: int = 0
    step_count: int
    ingredient_count: int
    expected_image_count: int
    cropped_image_count: int
    thumbnail_url: Optional[str] = None
    created_at: str
    updated_at: str


class VerificationRecord(BaseModel):
    text_approved: bool
    ingredients_verified: bool
    sheets_uploaded: bool
    all_panels_mapped: bool
    no_duplicates_confirmed: bool
    notes: str = ""
    verified_at: Optional[str] = None


class RecipeDetail(BaseModel):
    id: str
    slug: str
    name: str
    category: str
    status: str
    text_approved: bool
    total_time_seconds: int = 0
    source_document_name: Optional[str] = None
    source_document_url: Optional[str] = None
    ingredients: List[IngredientOut]
    steps: List[StepOut]
    sheets: List[ImageSheetOut]
    crops: List[CroppedImageOut]
    verification: Optional[VerificationRecord] = None
    created_at: str
    updated_at: str


class ValidationIssue(BaseModel):
    code: str
    severity: Literal["error", "warning"]
    field: str
    step_number: Optional[int] = None
    message: str


class ValidationResult(BaseModel):
    valid: bool
    errors: List[ValidationIssue]
    warnings: List[ValidationIssue]
    step_count: int
    expected_images: int
    sheets_uploaded: int
    crops_confirmed: int
    missing_crops: List[dict]
    duplicate_pairs: List[dict]


class LayoutConfig(BaseModel):
    step_count: int = Field(ge=1, le=100)
    cols: Optional[int] = Field(default=None, ge=1, le=20)
    rows: Optional[int] = Field(default=None, ge=1, le=20)
    aspect_ratio: Literal["1:1", "4:3", "16:9"] = "1:1"
    panel_width: int = Field(default=512, ge=256, le=2048)
    gap_px: int = Field(default=24, ge=0, le=128)


class LayoutCell(BaseModel):
    step_number: int
    row: int
    col: int
    x_px: int
    y_px: int
    width_px: int
    height_px: int
    norm_x: float
    norm_y: float
    norm_w: float
    norm_h: float


class LayoutPreviewResponse(BaseModel):
    step_count: int
    panels_per_sheet: int
    total_panels: int
    cols: int
    rows: int
    aspect_ratio: str
    panel_width_px: int
    panel_height_px: int
    gap_px: int
    sheet_width_px: int
    sheet_height_px: int
    min_recommended_width_px: int
    min_recommended_height_px: int
    guidelines: List[str]
    cells: List[LayoutCell]


class PromptItem(BaseModel):
    category: PromptCategoryLiteral
    title: str
    purpose: str
    prompt_text: str
    updated_at: str


class PromptsResponse(BaseModel):
    recipe_id: str
    prompts: List[PromptItem]


class PromptUpdate(BaseModel):
    prompt_text: str


class DetectedPanel(BaseModel):
    panel_index: int
    step_number: int
    coords: CropCoordinate
    confidence: float


class AutoDetectResponse(BaseModel):
    category: CategoryLiteral
    method: str
    panels: List[DetectedPanel]


class CropSaveRequest(BaseModel):
    step_id: str
    category: CategoryLiteral
    coords: CropCoordinate
    confirmed: bool = True


class CropRemapRequest(BaseModel):
    category: CategoryLiteral
    from_step_id: str
    to_step_id: str


class VerificationConfirmRequest(BaseModel):
    notes: str = ""
    allow_warnings: bool = False


class SettingsPayload(BaseModel):
    default_aspect_ratio: Literal["1:1", "4:3", "16:9"] = "1:1"
    default_panel_resolution: int = Field(default=512, ge=256, le=2048)
    default_gap_px: int = Field(default=24, ge=0, le=128)
    jpeg_quality: int = Field(default=92, ge=60, le=100)
    ai_provider: Literal["manual", "openai", "gemini"] = "manual"
    ai_api_key: str = ""


class CombineRecipesRequest(BaseModel):
    recipe_ids: List[str] = Field(min_length=1)
    combined_name: str = ""
    category: str = "Combined"
    save_as_recipe: bool = False
