from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    api_key: str = ""
    database_url: str = "sqlite:///./app.db"
    fernet_key: str = ""
    vk_token: str = ""
    vk_api_version: str = "5.199"
    vk_confirmation_code: str = ""
    vk_secret: str = ""
    digest_hour: int = 9
    digest_minute: int = 0


settings = Settings()