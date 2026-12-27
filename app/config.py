from functools import lru_cache
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")
    telegram_bot_token: str = ""
    database_url: str = ""
    gemini_api_key: str = Field(default="", validation_alias=AliasChoices("NEXUS_GEMINI_API_KEY", "GEMINI_API_KEY"))
    gemini_model: str = "gemini-3.5-flash-lite"
    mistral_api_key: str = ""
    mistral_model: str = "mistral-small-latest"
    vaaya_api_key: str = Field(default="", validation_alias=AliasChoices("VAAYA_API_KEY", "NEXUS_VAAYA_API_KEY"))
    groq_api_key: str = Field(default="", validation_alias=AliasChoices("GROQ_API_KEY"))
    groq_model: str = "openai/gpt-oss-120b"
    nvidia_api_key: str = Field(default="", validation_alias=AliasChoices("NVIDIA_API_KEY", "NVIDIA_NIM_API_KEY"))
    nvidia_model: str = "nvidia/nemotron-3-super-120b-a12b"
    tavily_api_key: str = Field(default="", validation_alias=AliasChoices("TAVILY_API_KEY"))
    codex_worker_url: str = Field(default="", validation_alias=AliasChoices("CODEX_WORKER_URL", "NEXUS_CODEX_WORKER_URL"))
    codex_worker_token: str = Field(default="", validation_alias=AliasChoices("NEXUS_CODEX_WORKER_TOKEN"))
    allowed_telegram_ids: str = ""
    admin_telegram_id: int = Field(default=0, validation_alias=AliasChoices("NEXUS_ADMIN_TELEGRAM_ID", "ADMIN_TELEGRAM_ID"))
    dev_mode: bool = False

    @property
    def allowed_ids(self) -> set[int]:
        return {int(x.strip()) for x in self.allowed_telegram_ids.split(",") if x.strip().isdigit()}

@lru_cache
def get_settings() -> Settings:
    return Settings()
