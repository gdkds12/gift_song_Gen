"""곡 하나 만들기: 가사 -> 음악. Modal 함수(produce_song)와 로컬 실행이 같은 코드를 씁니다."""

from __future__ import annotations

import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable

from .config import Settings
from .lyrics import caption_for, write_lyrics
from .music_providers import generate_external

# Modal GPU로 만드는 함수: (caption, lyrics, duration_s, bpm) -> 결과 dict
ModalGenerate = Callable[[str, str, int, int | None], dict]


def produce(form: dict, provider: str, settings: Settings, modal_generate: ModalGenerate | None = None) -> dict:
    lyric = write_lyrics(form, settings)
    caption, bpm = caption_for(form)
    duration = settings.song_duration_s
    if provider == "modal":
        if modal_generate is None:
            raise RuntimeError("Modal 생성 함수가 연결되지 않았습니다")
        audio = modal_generate(caption, lyric["lyrics"], duration, bpm)
    else:
        audio = generate_external(provider, caption, lyric["lyrics"], duration, bpm, settings)
    return {
        "title": lyric["title"],
        "lyrics": lyric["lyrics"],
        "lyrics_source": lyric["source"],
        "lyrics_error": lyric.get("error"),
        "caption": caption,
        **audio,
    }


class LocalJobRunner:
    """로컬 개발용: 같은 프로세스의 스레드에서 곡을 만듭니다(Modal GPU 없음)."""

    supports_modal = False

    def __init__(self, settings: Settings, workers: int = 2):
        self.settings = settings
        self.pool = ThreadPoolExecutor(max_workers=workers)
        self.jobs: dict[str, Future] = {}

    def submit(self, form: dict, provider: str) -> str:
        job_id = uuid.uuid4().hex
        self.jobs[job_id] = self.pool.submit(produce, form, provider, self.settings)
        return job_id

    def poll(self, job_id: str) -> tuple[str, dict | str | None]:
        future = self.jobs.get(job_id)
        if future is None:
            return "failed", "작업을 찾을 수 없습니다(서버가 다시 시작됨)"
        if not future.done():
            return "pending", None
        self.jobs.pop(job_id, None)
        error = future.exception()
        if error:
            return "failed", f"{type(error).__name__}: {error}"
        return "done", future.result()
