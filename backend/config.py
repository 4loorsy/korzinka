import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Settings:
    bot_token: str
    orders_chat_id: str
    data_dir: Path
    provider_token: str = ""
    reviews_channel: str = "@korzinkabotreviews"
    mini_app_url: str = ""
    init_data_max_age: int = 3600
    allowed_origins: tuple = ()

    @classmethod
    def from_env(cls):
        load_dotenv(ROOT / ".env")
        token = os.environ.get("BOT_TOKEN", "").strip()
        chat = os.environ.get("ORDERS_CHAT_ID", "").strip()
        if not token or not chat:
            raise RuntimeError("Заполните BOT_TOKEN и ORDERS_CHAT_ID в .env")
        data_dir = Path(os.environ.get("DATA_DIR", str(ROOT / "data"))).resolve()
        data_dir.mkdir(parents=True, exist_ok=True)
        url = os.environ.get("MINI_APP_URL", "").strip().rstrip("/")
        if url and (urlparse(url).scheme != "https" or not urlparse(url).netloc):
            raise RuntimeError("MINI_APP_URL должен быть полным HTTPS-адресом")
        origins = set(filter(None, (part.strip().rstrip("/") for part in os.environ.get("ALLOWED_ORIGINS", "").split(","))))
        if url:
            parsed = urlparse(url)
            origins.add(f"{parsed.scheme}://{parsed.netloc}")
        if "*" in origins:
            raise RuntimeError("ALLOWED_ORIGINS должен содержать конкретные адреса сайтов")
        return cls(token, chat, data_dir,
                   os.environ.get("PAYMENT_PROVIDER_TOKEN", ""),
                   os.environ.get("REVIEWS_CHANNEL", "@korzinkabotreviews"), url,
                   int(os.environ.get("INIT_DATA_MAX_AGE", "3600")), tuple(origins))
