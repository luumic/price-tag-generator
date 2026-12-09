from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Application settings, overridable via environment variables (APP_ prefix) or a .env file."""

    model_config = SettingsConfigDict(env_file=".env", env_prefix="APP_", extra="ignore")

    app_name: str = "Price Tag Generator"
    debug: bool = False
    products_file: Path = BASE_DIR / "samples" / "products.json"
    templates_dir: Path = BASE_DIR / "templates"
    assets_dir: Path = BASE_DIR / "assets"
    # Sum of all copies in one print request (rule 24); to be confirmed by benchmarks.
    max_tags_per_request: int = 5000

    # --- sign-in for the template editor (secrets come from the environment, never the repo)
    # The editor account. Without a password nobody can sign in, and creating or editing
    # templates is refused; printing and reading stay open.
    admin_username: str = "admin"
    admin_password: SecretStr | None = None
    # Key that signs session cookies. Without one a random key is generated at startup,
    # so sessions end when the server restarts.
    session_secret: SecretStr | None = None
    session_max_age_seconds: int = 8 * 60 * 60
    # Send the session cookie over HTTPS only. Turn on when the site is served over HTTPS.
    cookie_secure: bool = False
