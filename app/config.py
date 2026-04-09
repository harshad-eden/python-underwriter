from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    DATABASE_URL: str
    NEXTJS_INTERNAL_URL: str = "http://localhost:3000"
    SALES_API_URL: str = ""
    SALES_TOKEN: str = ""
    CAS_API_URL: str = ""
    CAS_TOKEN: str = ""

    class Config:
        env_file = ".env"


settings = Settings()
