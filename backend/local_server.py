"""GPU 없이 내 컴퓨터에서 API와 미니앱 흐름을 시험하는 서버.

    cd backend
    pip install -r requirements-local.txt
    FORCE_PROVIDER=mock uvicorn local_server:app --reload --port 8000

FORCE_PROVIDER=mock 이면 8초짜리 가짜 멜로디가 나오고, 가사 LLM 설정(.env의 LYRICS_*, MODAL_PROXY_TOKEN_*)이 있으면 가사는 진짜 LLM으로 만듭니다.
FORCE_PROVIDER=deapi / fal 로 외부 API를 바로 시험할 수도 있습니다(키 필요, 과금됨).
"""

from __future__ import annotations

import os
from pathlib import Path

from gift_song.api import create_app
from gift_song.config import Settings
from gift_song.pipeline import LocalJobRunner


def _load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(Path(__file__).parent / ".env")
os.environ.setdefault("FORCE_PROVIDER", "mock")
settings = Settings()
app = create_app(settings, LocalJobRunner(settings))
