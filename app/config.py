import os
import shutil
from pathlib import Path

_APP_PARENT = Path(__file__).resolve().parent.parent  # backend/ locally or /app in Docker
BASE_DIR = (
    _APP_PARENT
    if (_APP_PARENT / "data").exists()
    or (_APP_PARENT / "samples").exists()
    or not (_APP_PARENT.parent / "backend").exists()
    else _APP_PARENT.parent
)
BUNDLED_DATA_DIR = BASE_DIR / "data"
DATA_DIR = Path(os.getenv("DATA_DIR") or BUNDLED_DATA_DIR)
DATASET_DIR = DATA_DIR / "recipe_dataset"
DB_PATH = DATA_DIR / "recipe_studio.db"
SAMPLES_DIR = BASE_DIR / "samples"

DATASET_DIR.mkdir(parents=True, exist_ok=True)
SAMPLES_DIR.mkdir(parents=True, exist_ok=True)


def bootstrap_data_dir() -> None:
    """Copy bundled repo data into DATA_DIR on first boot when a fresh Railway volume is mounted."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DATASET_DIR.mkdir(parents=True, exist_ok=True)
    if (
        DATA_DIR.resolve() != BUNDLED_DATA_DIR.resolve()
        and not DB_PATH.exists()
        and (BUNDLED_DATA_DIR / "recipe_studio.db").exists()
    ):
        shutil.copy2(BUNDLED_DATA_DIR / "recipe_studio.db", DB_PATH)
        bundled_ds = BUNDLED_DATA_DIR / "recipe_dataset"
        if bundled_ds.exists():
            shutil.copytree(bundled_ds, DATASET_DIR, dirs_exist_ok=True)


def rebase_dataset_path(stored_path: str | None) -> str | None:
    """Convert stored Windows/old dataset paths to the active DATASET_DIR path."""
    if not stored_path:
        return stored_path
    normalized = stored_path.replace("\\", "/")
    marker = "recipe_dataset/"
    if marker in normalized:
        rel = normalized.split(marker, 1)[1].lstrip("/")
        candidate = DATASET_DIR / Path(rel)
        return str(candidate)
    return stored_path


DEFAULT_MIN_PANEL_RESOLUTION = 512
DEFAULT_PANEL_GAP_PX = 24
DEFAULT_JPEG_QUALITY = 92
CATEGORIES = ["goal", "avoid", "original"]
PROMPT_CATEGORIES = ["text_structure", "goal", "avoid", "original", "word_three_sheets"]
