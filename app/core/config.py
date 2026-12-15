from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    database_url: str = Field(
        default="postgresql+psycopg://movexa:movexa@localhost:5432/movexa",
        validation_alias="DATABASE_URL",
    )
    secret_key: str = Field(validation_alias="SECRET_KEY", min_length=1, repr=False)
    jwt_algorithm: str = Field(
        default="HS256",
        validation_alias=AliasChoices("ALGORITHM", "JWT_ALGORITHM"),
    )
    access_token_minutes: int = Field(
        default=30,
        validation_alias=AliasChoices(
            "ACCESS_TOKEN_EXPIRE_MINUTES", "ACCESS_TOKEN_MINUTES"
        ),
        gt=0,
    )
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    super_admin_email: str | None = None
    super_admin_password: str | None = None
    super_admin_name: str = "Super Admin"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
