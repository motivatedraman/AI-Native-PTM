import os
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import List

_WEAK_AUTH_PASSWORDS = {"admin123", "password", "password123", "change-me", "changeme"}
_WEAK_JWT_SECRETS = {
    "super-secret-jwt-key-nexus-os-secure-production-32-chars-long",
    "dev-secret-key-replace-in-production-nexus-os-32chars",
    "change-this-in-production-to-a-secure-random-string",
}
_PLACEHOLDER_PREFIXES = ("change-me", "changeme", "replace-", "your-", "generate-", "dev-secret")
_MIN_JWT_SECRET_LEN = 32
_SUPPORTED_AI_PROVIDERS = ("gemini", "openai", "mock")

# Resolve the project root (parent of backend/) so .env is found regardless of CWD
_env_file = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    ".env"
)
if not os.path.exists(_env_file):
    _env_file = ".env"

class Settings(BaseSettings):
    PROJECT_NAME: str = "AI-Native Personal Task Manager"
    DATABASE_URL: str = "sqlite:///./data/app.db"
    AI_PROVIDER: str = "gemini"
    AI_API_KEY: str = ""
    GEMINI_API_KEY: str = ""
    AI_MODEL: str = "gemini-3.5-flash-lite"
    AVAILABLE_START_HOUR: int = 6
    AVAILABLE_END_HOUR: int = 22

    # The timezone whose calendar days the app treats as "today". Read once
    # by services/npt.py instead of being re-spelled as a +05:45 offset in
    # several modules. Storage is always UTC; this only decides which
    # calendar day a timestamp belongs to.
    APP_TIMEZONE: str = "Asia/Kathmandu"

    CORS_ORIGINS: str = "http://localhost:5173,http://localhost:3000,http://127.0.0.1:5173"

    # Single-user Authentication. Secrets must be supplied via env/.env.
    AUTH_USERNAME: str = "raman"
    AUTH_PASSWORD: str = ""
    JWT_SECRET: str = ""
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_DAYS: int = 30
    
    @property
    def cors_origin_list(self) -> List[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    def get_auth_username(self) -> str:
        raw = os.environ.get("AUTH_USERNAME") or self.AUTH_USERNAME or "raman"
        clean = str(raw).strip().strip('"').strip("'")
        return clean if clean else "raman"

    def get_auth_password(self) -> str:
        raw = os.environ.get("AUTH_PASSWORD") or self.AUTH_PASSWORD or ""
        return str(raw).strip().strip('"').strip("'")

    def get_jwt_secret(self) -> str:
        raw = os.environ.get("JWT_SECRET") or self.JWT_SECRET or ""
        return str(raw).strip().strip('"').strip("'")

    def validate_auth_config(self) -> None:
        password = self.get_auth_password()
        password_lower = password.lower()
        if (
            not password
            or len(password) < 8
            or password_lower in _WEAK_AUTH_PASSWORDS
            or password_lower.startswith(_PLACEHOLDER_PREFIXES)
        ):
            raise RuntimeError(
                "AUTH_PASSWORD must be set to a strong value (8+ characters, not a known default)."
            )
        secret = self.get_jwt_secret()
        secret_lower = secret.lower()
        if (
            len(secret) < _MIN_JWT_SECRET_LEN
            or secret in _WEAK_JWT_SECRETS
            or secret_lower in _WEAK_AUTH_PASSWORDS
            or secret_lower.startswith(_PLACEHOLDER_PREFIXES)
        ):
            raise RuntimeError(
                "JWT_SECRET must be set to a random value of at least 32 characters."
            )

    def get_database_url(self) -> str:
        url = (os.environ.get("DATABASE_URL") or self.DATABASE_URL).strip().strip('"').strip("'")
        # Render PostgreSQL URL compatibility (postgres:// -> postgresql://)
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql://", 1)
        return url

    def get_engine_url(self) -> str:
        """The URL actually handed to create_engine(), fully normalized.

        Single source of truth on purpose. This normalisation used to live
        in database.py only, so alembic built its own engine from the raw
        URL and every migration died with
        "ModuleNotFoundError: No module named 'psycopg'".
        """
        url = self.get_database_url()

        if not url.startswith(("sqlite", "postgresql")):
            return url

        if url.startswith("sqlite"):
            return url

        # Hosted Postgres (Neon, Supabase, Render) rejects plaintext.
        if "sslmode" not in url:
            url = url + ("&" if "?" in url else "?") + "sslmode=require"

        # SQLAlchemy 2 resolves a bare postgresql:// to psycopg3, but this
        # project installs psycopg2-binary. Pin it or the import explodes.
        if url.startswith("postgresql://"):
            url = url.replace("postgresql://", "postgresql+psycopg2://", 1)

        return url

    def get_ai_provider(self) -> str:
        raw = os.environ.get("AI_PROVIDER") or self.AI_PROVIDER or "gemini"
        clean = str(raw).strip().strip('"').strip("'").lower()
        provider = clean if clean else "gemini"
        if provider not in _SUPPORTED_AI_PROVIDERS:
            raise RuntimeError(
                f"Unsupported AI_PROVIDER {provider!r}; use one of: {', '.join(_SUPPORTED_AI_PROVIDERS)}."
            )
        return provider

    def get_ai_model(self) -> str:
        raw = os.environ.get("AI_MODEL") or self.AI_MODEL or ""
        clean = str(raw).strip().strip('"').strip("'")
        if clean:
            return clean
        provider = self.get_ai_provider()
        if provider == "openai":
            return "gpt-4o-mini"
        return "gemini-3.5-flash-lite"

    def get_ai_api_key(self) -> str:
        provider = self.get_ai_provider()
        # Check standard and provider-specific environment variables
        key = os.environ.get("AI_API_KEY", "").strip().strip('"').strip("'")
        if not key:
            key = os.environ.get("GEMINI_API_KEY", "").strip().strip('"').strip("'")
        if not key:
            key = os.environ.get("GOOGLE_API_KEY", "").strip().strip('"').strip("'")
        if not key and provider == "openai":
            key = os.environ.get("OPENAI_API_KEY", "").strip().strip('"').strip("'")
        if not key:
            key = self.AI_API_KEY.strip().strip('"').strip("'")
        if not key and self.GEMINI_API_KEY:
            key = self.GEMINI_API_KEY.strip().strip('"').strip("'")
        return key

    model_config = SettingsConfigDict(
        env_file=_env_file,
        env_file_encoding="utf-8",
        extra="ignore"
    )

settings = Settings()
