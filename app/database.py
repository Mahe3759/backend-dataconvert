import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator

from .config import DB_PATH, bootstrap_data_dir, rebase_dataset_path


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_stored_paths(conn: sqlite3.Connection) -> None:
    """Ensure DB file paths (saved on Windows or another machine) point to current DATASET_DIR."""
    for table, col in (
        ("recipes", "source_document_path"),
        ("image_sheets", "file_path"),
        ("cropped_images", "file_path"),
    ):
        rows = conn.execute(f"SELECT id, {col} FROM {table} WHERE {col} IS NOT NULL").fetchall()
        for row_id, old_val in rows:
            new_val = rebase_dataset_path(old_val)
            if new_val and new_val != old_val:
                conn.execute(f"UPDATE {table} SET {col} = ? WHERE id = ?", (new_val, row_id))


def init_db() -> None:
    bootstrap_data_dir()
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS recipes (
                id TEXT PRIMARY KEY,
                slug TEXT NOT NULL,
                name TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'Breakfast',
                status TEXT NOT NULL DEFAULT 'draft',
                text_approved INTEGER NOT NULL DEFAULT 0,
                total_time_seconds INTEGER NOT NULL DEFAULT 0,
                source_document_path TEXT,
                source_document_name TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ingredients (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recipe_id TEXT NOT NULL,
                sort_order INTEGER NOT NULL,
                name TEXT NOT NULL,
                quantity TEXT NOT NULL DEFAULT '',
                unit TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (recipe_id) REFERENCES recipes(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS recipe_steps (
                id TEXT PRIMARY KEY,
                recipe_id TEXT NOT NULL,
                step_number INTEGER NOT NULL,
                title TEXT NOT NULL,
                duration_seconds INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (recipe_id) REFERENCES recipes(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS step_instructions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                step_id TEXT NOT NULL UNIQUE,
                goal_text TEXT NOT NULL DEFAULT '',
                avoid_text TEXT NOT NULL DEFAULT '',
                original_process_text TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (step_id) REFERENCES recipe_steps(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS image_sheets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recipe_id TEXT NOT NULL,
                category TEXT NOT NULL CHECK (category IN ('goal', 'avoid', 'original')),
                file_path TEXT NOT NULL,
                width INTEGER NOT NULL,
                height INTEGER NOT NULL,
                cols INTEGER NOT NULL DEFAULT 3,
                rows INTEGER NOT NULL DEFAULT 3,
                uploaded_at TEXT NOT NULL,
                UNIQUE(recipe_id, category),
                FOREIGN KEY (recipe_id) REFERENCES recipes(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS cropped_images (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recipe_id TEXT NOT NULL,
                step_id TEXT NOT NULL,
                category TEXT NOT NULL CHECK (category IN ('goal', 'avoid', 'original')),
                file_path TEXT NOT NULL,
                width INTEGER NOT NULL,
                height INTEGER NOT NULL,
                phash TEXT NOT NULL DEFAULT '',
                confirmed INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                UNIQUE(step_id, category),
                FOREIGN KEY (recipe_id) REFERENCES recipes(id) ON DELETE CASCADE,
                FOREIGN KEY (step_id) REFERENCES recipe_steps(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS crop_coordinates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cropped_image_id INTEGER NOT NULL UNIQUE,
                x REAL NOT NULL,
                y REAL NOT NULL,
                width REAL NOT NULL,
                height REAL NOT NULL,
                FOREIGN KEY (cropped_image_id) REFERENCES cropped_images(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS verification (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recipe_id TEXT NOT NULL UNIQUE,
                text_approved INTEGER NOT NULL DEFAULT 0,
                ingredients_verified INTEGER NOT NULL DEFAULT 0,
                sheets_uploaded INTEGER NOT NULL DEFAULT 0,
                all_panels_mapped INTEGER NOT NULL DEFAULT 0,
                no_duplicates_confirmed INTEGER NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '',
                verified_at TEXT,
                FOREIGN KEY (recipe_id) REFERENCES recipes(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS prompts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recipe_id TEXT NOT NULL,
                category TEXT NOT NULL CHECK (category IN ('text_structure', 'goal', 'avoid', 'original', 'word_three_sheets')),
                prompt_text TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(recipe_id, category),
                FOREIGN KEY (recipe_id) REFERENCES recipes(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        # Safe column migration for existing databases
        cols = {r[1] for r in conn.execute("PRAGMA table_info(recipes)").fetchall()}
        if "total_time_seconds" not in cols:
            conn.execute("ALTER TABLE recipes ADD COLUMN total_time_seconds INTEGER NOT NULL DEFAULT 0")

        # Migrate prompts table if old CHECK constraint lacks 'word_three_sheets'
        tbl_sql_row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='prompts'"
        ).fetchone()
        if tbl_sql_row and "'word_three_sheets'" not in (tbl_sql_row[0] or ""):
            conn.executescript(
                """
                CREATE TABLE prompts_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    recipe_id TEXT NOT NULL,
                    category TEXT NOT NULL CHECK (category IN ('text_structure', 'goal', 'avoid', 'original', 'word_three_sheets')),
                    prompt_text TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(recipe_id, category),
                    FOREIGN KEY (recipe_id) REFERENCES recipes(id) ON DELETE CASCADE
                );
                INSERT INTO prompts_new (id, recipe_id, category, prompt_text, updated_at)
                SELECT id, recipe_id, category, prompt_text, updated_at FROM prompts;
                DROP TABLE prompts;
                ALTER TABLE prompts_new RENAME TO prompts;
                """
            )

        _normalize_stored_paths(conn)


@contextmanager
def get_db() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
