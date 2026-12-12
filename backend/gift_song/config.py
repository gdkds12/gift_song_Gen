"""환경변수 설정. 비밀값(API 키 등)은 코드에 넣지 않고 backend/.env 또는 Modal Secret으로만 받습니다."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _int(name: str, default: int) -> int:
    value = os.environ.get(name, "").strip()
    return int(value) if value else default


def _float(name: str, default: float) -> float:
    value = os.environ.get(name, "").strip()
    return float(value) if value else default


def _str(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


@dataclass
class Settings:
    # 저장소
    db_path: str = field(default_factory=lambda: _str("DB_PATH", "./data/gift_song.db"))
    audio_dir: str = field(default_factory=lambda: _str("AUDIO_DIR", "./data/audio"))

    # 무료 사용량
    free_songs_per_device: int = field(default_factory=lambda: _int("FREE_SONGS_PER_DEVICE", 3))
    invite_bonus_songs: int = field(default_factory=lambda: _int("INVITE_BONUS_SONGS", 2))  # 초대한 사람이 받는 곡 수
    invite_reward_max: int = field(default_factory=lambda: _int("INVITE_REWARD_MAX", 3))  # 보상받는 초대 인원 상한
    invitee_bonus_songs: int = field(default_factory=lambda: _int("INVITEE_BONUS_SONGS", 0))  # 초대받은 사람이 받는 곡 수
    max_pending_jobs: int = field(default_factory=lambda: _int("MAX_PENDING_JOBS", 20))  # 동시에 만드는 곡 상한(전체)

    # 곡
    song_duration_s: int = field(default_factory=lambda: _int("SONG_DURATION_S", 120))

    # 비용 라우팅: Modal 이번 달 추정 사용액이 예산에 닿으면 외부 API로 넘김
    modal_monthly_budget_usd: float = field(default_factory=lambda: _float("MODAL_MONTHLY_BUDGET_USD", 25.0))
    external_music_provider: str = field(default_factory=lambda: _str("EXTERNAL_MUSIC_PROVIDER", "none"))  # none|deapi|fal
    force_provider: str = field(default_factory=lambda: _str("FORCE_PROVIDER", ""))  # 테스트용: modal|deapi|fal|mock

    # 외부 음악 API 키
    deapi_api_key: str = field(default_factory=lambda: _str("DEAPI_API_KEY"))
    deapi_model: str = field(default_factory=lambda: _str("DEAPI_MODEL", "AceStep_1_5_Turbo"))
    fal_key: str = field(default_factory=lambda: _str("FAL_KEY"))

    # 가사 LLM (OpenAI 호환 Chat Completions). 키가 없으면 템플릿 가사로 대신함.
    # 기본값: Modal Model APIs의 공유 엔드포인트 중 가장 싼 Qwen4 35B A3B (입력 $0.06 / 출력 $0.36, 100만 토큰당).
    # 주소는 `modal endpoint create --shared --model Qwen/Qwen4-35B-A3B` 뒤 대시보드에 나오는 값 + /v1.
    lyrics_base_url: str = field(default_factory=lambda: _str("LYRICS_BASE_URL"))
    lyrics_api_key: str = field(default_factory=lambda: _str("LYRICS_API_KEY"))
    lyrics_model: str = field(default_factory=lambda: _str("LYRICS_MODEL", "Qwen/Qwen4-35B-A3B"))
    # Modal 프록시 토큰(wk-… / ws-…). LYRICS_API_KEY가 비어 있으면 둘을 "ID.SECRET"으로 붙여 Bearer로 씀.
    modal_proxy_token_id: str = field(default_factory=lambda: _str("MODAL_PROXY_TOKEN_ID"))
    modal_proxy_token_secret: str = field(default_factory=lambda: _str("MODAL_PROXY_TOKEN_SECRET"))
    # Qwen 계열의 생각(추론) 모드를 끄는 옵션을 요청에 넣을지. 가사는 생각 없이도 충분하고, 끄면 빠르고 출력 토큰이 줄어듦.
    lyrics_disable_thinking: bool = field(default_factory=lambda: _str("LYRICS_DISABLE_THINKING", "1") not in ("0", "false", "no"))

    def lyrics_bearer(self) -> str:
        if self.lyrics_api_key:
            return self.lyrics_api_key
        if self.modal_proxy_token_id and self.modal_proxy_token_secret:
            return f"{self.modal_proxy_token_id}.{self.modal_proxy_token_secret}"
        return ""

    # 기기 ID를 그대로 저장하지 않고 이 값으로 해시해서 저장
    device_hash_salt: str = field(default_factory=lambda: _str("DEVICE_HASH_SALT", "dev-only-salt-change-me"))

    # 토스 미니앱 / 공개 주소
    toss_app_name: str = field(default_factory=lambda: _str("TOSS_APP_NAME", "gift-song"))
    public_base_url: str = field(default_factory=lambda: _str("PUBLIC_BASE_URL"))  # 선물 링크 앞부분. 비면 요청 주소 사용
    extra_cors_origins: str = field(default_factory=lambda: _str("CORS_ORIGINS"))  # 쉼표로 구분

    def cors_origins(self) -> list[str]:
        name = self.toss_app_name
        origins = [
            f"https://{name}.apps.tossmini.com",  # 실서비스 (SDK 3.1.0+)
            f"https://{name}.private-apps.tossmini.com",  # 콘솔 QR 테스트
            f"https://{name}.web.tossmini.com",  # SDK 3.0.x
            f"https://{name}.private-web.tossmini.com",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
        origins += [o.strip() for o in self.extra_cors_origins.split(",") if o.strip()]
        return origins


# Modal 가격표 (modal.com/pricing, 2026-12-12 확인). 초당 USD.
MODAL_GPU_PRICE_PER_SEC = {
    "T4": 0.000150,
    "L4": 0.000206,
    "A10": 0.000275,
    "L40S": 0.000553,
}
MODAL_CPU_PRICE_PER_CORE_SEC = 0.0000131
MODAL_MEMORY_PRICE_PER_GIB_SEC = 0.00000222
KRW_PER_USD = 1400


def modal_rate_per_sec(gpu_name: str, cpu_cores: float, memory_gib: float) -> float:
    """GPU 이름(torch가 돌려준 이름도 됨)으로 초당 비용을 추정합니다."""
    upper = gpu_name.upper()
    price = MODAL_GPU_PRICE_PER_SEC["L40S"]  # 모르는 이름이면 기본 GPU(L40S) 값으로
    # 긴 이름부터 비교 ("NVIDIA L40S"가 "L4"로 잘못 잡히지 않게)
    for key, value in sorted(MODAL_GPU_PRICE_PER_SEC.items(), key=lambda kv: -len(kv[0])):
        if key in upper:
            price = value
            break
    return price + cpu_cores * MODAL_CPU_PRICE_PER_CORE_SEC + memory_gib * MODAL_MEMORY_PRICE_PER_GIB_SEC
