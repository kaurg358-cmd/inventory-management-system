import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

class Config:
    """Application configuration loaded from environment variables."""

    SECRET_KEY = os.environ.get("SECRET_KEY") or "dev-only-change-in-production-ims-secret"
    IS_VERCEL = os.environ.get("VERCEL") == "1"
    ENV = os.environ.get("FLASK_ENV", "production" if IS_VERCEL else "development")

    SQLITE_DB_PATH = os.environ.get(
        "SQLITE_DB_PATH",
        str(BASE_DIR / "data" / "inventory.db"),
    )
    TURSO_DATABASE_URL = os.environ.get("TURSO_DATABASE_URL", "").strip()
    TURSO_AUTH_TOKEN = os.environ.get("TURSO_AUTH_TOKEN", "").strip()
    POSTGRES_URL = (
        os.environ.get("POSTGRES_URL")
        or os.environ.get("POSTGRES_PRISMA_URL")
        or os.environ.get("DATABASE_URL")
        or ""
    ).strip()

    AUTO_SEED_DEMO = os.environ.get("AUTO_SEED_DEMO", "true").lower() in {"1", "true", "yes"}

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = (
        os.environ.get("SESSION_COOKIE_SECURE", "true" if IS_VERCEL else "false").lower()
        in {"1", "true", "yes"}
    )
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 8

    DEFAULT_DEMAND_LOOKBACK_DAYS = 30
