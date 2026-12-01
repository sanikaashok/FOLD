import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


class Config:
    SECRET_KEY = os.environ.get("KAAMSETU_SECRET_KEY", "kaamsetu-dev-secret-change-in-prod-2026")
    DATABASE_PATH = str(BASE_DIR / "kaamsetu.db")
    UPLOAD_FOLDER = str(BASE_DIR / "static" / "uploads")
    MAX_CONTENT_LENGTH = 3 * 1024 * 1024  # 3 MB max profile photo
    ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
