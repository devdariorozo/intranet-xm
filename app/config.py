"""Configuración central: SOLO la conexión a la base de datos.

El resto de la configuración (app, SMTP, IA, semilla admin) se administra desde la
tabla `settings` de la BD — ver `app/appsettings.py`.
"""
import os
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = os.getenv("ENV_FILE", ".env")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore")

    # Base de datos
    # Forma 1: URL completa (opcional). Si se define, tiene prioridad sobre las partes.
    database_url: str = ""
    # Forma 2: por partes (recomendado en producción sin Docker: sin codificar la URL).
    db_engine: str = "mysql+pymysql"   # mysql+pymysql | postgresql+psycopg
    db_host: str = ""
    db_port: int = 3306
    db_user: str = ""
    db_password: str = ""
    db_name: str = ""

    @property
    def resolved_database_url(self) -> str:
        """URL de BD final. Prioridad: DATABASE_URL → variables por partes → SQLite."""
        if self.database_url:
            return self.database_url
        if not self.db_host:
            return "sqlite:///./data/pulse.db"
        from urllib.parse import quote_plus

        url = (
            f"{self.db_engine}://{quote_plus(self.db_user)}:{quote_plus(self.db_password)}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )
        if "mysql" in self.db_engine:
            url += "?charset=utf8mb4"
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
