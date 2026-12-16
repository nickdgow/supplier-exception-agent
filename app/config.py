from datetime import date
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://sea:sea@localhost:5432/sea"
    # Simulation clock (PRD §5): all "at risk" math runs against this date, never date.today().
    sim_date: date = date(2027, 2, 10)
    dock_to_build_days: int = 5
    anthropic_api_key: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
