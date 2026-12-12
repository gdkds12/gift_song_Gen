"""Modal 밖에서 음악을 만드는 곳: 외부 ACE-Step 1.5 API(초과분용)와 로컬 테스트용 가짜 음악.

Modal GPU 생성은 modal_app.py의 MusicModel이 맡습니다.
모든 함수는 {"audio": bytes, "content_type", "duration_s", "cost_usd", "provider"} 를 돌려줍니다.
"""

from __future__ import annotations

import io
import math
import struct
import time
import wave

import httpx

from .config import Settings

# deAPI 가격: dev.to의 deAPI 글(2026-06-18 가격 API 기준) Turbo 1분 $0.0009, 3분 $0.002.
# 공식 가격표로 확인하지 못해서 1분 값으로 보수적으로 잡습니다.
DEAPI_USD_PER_MINUTE = 0.0009
# fal.ai fal-ai/ace-step-1.5 모델 페이지: 오디오 1초당 $0.0003, thinking을 켜면 2배.
FAL_USD_PER_SECOND = 0.0003


class ProviderError(RuntimeError):
    pass


def generate_external(provider: str, caption: str, lyrics: str, duration_s: int, bpm: int | None,
                      settings: Settings, timeout_s: float = 600) -> dict:
    if provider == "deapi":
        return _deapi(caption, lyrics, duration_s, bpm, settings, timeout_s)
    if provider == "fal":
        return _fal(caption, lyrics, duration_s, bpm, settings, timeout_s)
    if provider == "mock":
        return mock_song(duration_s=8)
    raise ProviderError(f"모르는 외부 음악 API: {provider}")


def _download(client: httpx.Client, url: str) -> bytes:
    r = client.get(url, follow_redirects=True)
    r.raise_for_status()
    return r.content


def _deapi(caption, lyrics, duration_s, bpm, settings: Settings, timeout_s) -> dict:
    """deAPI txt2music. 요청 형식은 dev.to의 deAPI 글을 따랐고, 실제 호출로는 확인하지 못했습니다."""
    if not settings.deapi_api_key:
        raise ProviderError("DEAPI_API_KEY가 없습니다")
    base = "https://api.deapi.ai/api/v1/client"
    headers = {"Authorization": f"Bearer {settings.deapi_api_key}", "Accept": "application/json"}
    data = {
        "model": settings.deapi_model,
        "caption": caption,
        "lyrics": lyrics,
        "duration": str(duration_s),
        "inference_steps": "8",
        "guidance_scale": "1",
        "seed": "-1",
        "format": "mp3",
    }
    if bpm:
        data["bpm"] = str(bpm)
    with httpx.Client(timeout=60) as client:
        r = client.post(f"{base}/txt2music", headers=headers, data=data)
        r.raise_for_status()
        request_id = r.json()["data"]["request_id"]
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            time.sleep(4)
            status = client.get(f"{base}/request-status/{request_id}", headers=headers).json().get("data", {})
            state = status.get("status")
            if state == "done":
                audio = _download(client, status["result_url"])
                return {
                    "audio": audio,
                    "content_type": "audio/mpeg",
                    "duration_s": float(duration_s),
                    "cost_usd": DEAPI_USD_PER_MINUTE * max(duration_s, 60) / 60,
                    "provider": "deapi",
                }
            if state == "error":
                raise ProviderError(f"deAPI 오류: {status.get('error')}")
    raise ProviderError("deAPI 시간 초과")


def _fal(caption, lyrics, duration_s, bpm, settings: Settings, timeout_s, thinking: bool = True) -> dict:
    """fal.ai 큐 API. thinking=True는 Modal 쪽과 같은 품질 설정이지만 값이 2배입니다."""
    if not settings.fal_key:
        raise ProviderError("FAL_KEY가 없습니다")
    base = "https://queue.fal.run/fal-ai/ace-step-1.5"
    headers = {"Authorization": f"Key {settings.fal_key}"}
    body = {
        "prompt": caption[:512],
        "lyrics": lyrics,
        "duration": duration_s,
        "thinking": thinking,
        "vocal_language": "ko",
        "num_inference_steps": 8,
        "shift": 3,
    }
    if bpm:
        body["bpm"] = bpm
    with httpx.Client(timeout=60) as client:
        r = client.post(base, headers=headers, json=body)
        r.raise_for_status()
        request_id = r.json()["request_id"]
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            time.sleep(3)
            status = client.get(f"{base}/requests/{request_id}/status", headers=headers).json()
            if status.get("status") == "COMPLETED":
                result = client.get(f"{base}/requests/{request_id}", headers=headers).json()
                audio_info = result["audio"]
                return {
                    "audio": _download(client, audio_info["url"]),
                    "content_type": audio_info.get("content_type", "audio/flac"),
                    "duration_s": float(result.get("duration") or duration_s),
                    "cost_usd": FAL_USD_PER_SECOND * duration_s * (2 if thinking else 1),
                    "provider": "fal",
                }
            if status.get("status") in ("FAILED", "ERROR"):
                raise ProviderError(f"fal 오류: {status}")
    raise ProviderError("fal 시간 초과")


def mock_song(duration_s: int = 8) -> dict:
    """GPU 없이 흐름을 시험하는 가짜 노래(짧은 멜로디 WAV)."""
    rate = 22050
    notes = [262, 294, 330, 349, 392, 440, 494, 523]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = bytearray()
        for i in range(duration_s * rate):
            freq = notes[(i // (rate // 2)) % len(notes)]
            value = int(8000 * math.sin(2 * math.pi * freq * i / rate))
            frames += struct.pack("<h", value)
        w.writeframes(bytes(frames))
    return {
        "audio": buf.getvalue(),
        "content_type": "audio/wav",
        "duration_s": float(duration_s),
        "cost_usd": 0.0,
        "provider": "mock",
    }
