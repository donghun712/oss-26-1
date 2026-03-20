import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / '.env')


def _default_allowed_hosts() -> tuple[str, ...]:
    raw = os.getenv('PUBLIC_DATA_ALLOWED_HOSTS', 'apis.data.go.kr')
    hosts = [host.strip().lower() for host in raw.split(',') if host.strip()]
    return tuple(hosts) if hosts else ('apis.data.go.kr',)


@dataclass(frozen=True)
class Settings:
    public_data_api_key: str = os.getenv('PUBLIC_DATA_API_KEY', '')
    public_data_allowed_hosts: tuple[str, ...] = field(default_factory=_default_allowed_hosts)


settings = Settings()
