from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="OCMER_",
        extra="ignore",
    )

    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "llama3.2:3b"
    ollama_timeout_seconds: float = Field(default=10.0, gt=0)
    ollama_generation_timeout_seconds: float = Field(default=120.0, gt=0)

    # Range lifecycle (environment creation)
    target_image: str = "ocmer-linux-target:latest"
    compose_file: Path = _REPO_ROOT / "compose.yaml"
    data_dir: Path = _REPO_ROOT / "data"


settings = Settings()