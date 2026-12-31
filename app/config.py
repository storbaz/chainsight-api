from pydantic_settings import BaseSettings
from pydantic import ConfigDict


class Settings(BaseSettings):
    model_config = ConfigDict(env_file=".env", env_file_encoding="utf-8")

    APP_NAME: str = "ChainSight API"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = False

    COINLORE_BASE_URL: str = "https://api.coinlore.net/api/v2"
    ECB_RATES_BASE_URL: str = "https://api.frankfurter.dev/v1"
    DEFILLAMA_BASE_URL: str = "https://api.llama.fi"
    DEFILLAMA_YIELDS_URL: str = "https://yields.llama.fi"
    DEFILLAMA_STABLECOINS_URL: str = "https://stablecoins.llama.fi"
    FEAR_GREED_URL: str = "https://api.alternative.me/fng/"

    ADMIN_API_KEY: str = ""
    RAPIDAPI_PROXY_SECRET: str = ""
    DATABASE_URL: str = ""

    # For calls that do not come through RapidAPI: widgets, the extension and anybody using the origin.
    DIRECT_LIMIT_PER_MINUTE: int = 60
    DIRECT_LIMIT_PER_DAY: int = 300

    CACHE_TTL: int = 60


settings = Settings()
