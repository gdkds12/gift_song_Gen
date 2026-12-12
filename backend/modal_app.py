"""선물 노래 MVP의 Modal 앱.

구성
- MusicModel (GPU L40S): ACE-Step 1.5 turbo + 5Hz LM 1.7B. 12/12 테스트(gift_song_test.py)와 같은 GPU·이미지·설정.
- produce_song (CPU): 가사 LLM 호출 -> MusicModel 또는 외부 API로 곡 생성. 결과를 돌려주기만 하고 저장은 안 함.
- web (CPU): 토스 미니앱이 부르는 FastAPI. SQLite와 오디오 파일을 볼륨 gift-song-data에 저장하는 유일한 곳.

명령 (backend/ 폴더에서, 자세한 내용은 README)
    modal run modal_app.py::download            # 가중치 받기 (이미 테스트 때 받았으면 건너뜀)
    modal run modal_app.py::smoke               # 곡 하나 만들어 ./outputs/ 에 저장 (배포 없이)
    modal serve modal_app.py                    # 임시 주소로 API 띄우기 (Ctrl+C로 끔)
    modal deploy modal_app.py                   # 고정 주소로 배포

12/12 L40S 실측(120초 곡): 생성 8.5초, 모델 로딩 47.5초(컨테이너 준비 약 57초).
곡당 원가는 컨테이너가 떠 있으면 약 7~10원, 혼자 새로 띄우면 약 71~74원(대기 10초 기준).
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import modal

_MODULE_IMPORTED_AT = time.time()  # 컨테이너가 이 모듈을 불러온 시각 ≈ 컨테이너 시작 시각

APP_NAME = "gift-song-mvp"
HERE = Path(__file__).parent

# ---- ACE-Step 1.5: gift_song_test.py에서 12/12 실제로 돌려 본 것과 같은 커밋·이미지·볼륨 ----
WEIGHTS_VOLUME = "ace-gift-song-cache"  # 테스트 때 가중치를 받아 둔 볼륨을 그대로 씀
CACHE = "/cache"
V15_REPO = "https://github.com/ace-step/ACE-Step-1.5.git"
V15_COMMIT = "ca1e85fe9430179831e6bc6be790c332190a3866"
V15_CHECKPOINTS = f"{CACHE}/v15/checkpoints"
V15_DIT = "acestep-v15-turbo"
V15_LM = "acestep-5Hz-lm-1.7B"

GPU = os.environ.get("GIFT_SONG_GPU", "L40S")
MUSIC_CPU = float(os.environ.get("GIFT_SONG_CPU", "4"))
MUSIC_MEMORY_GIB = int(os.environ.get("GIFT_SONG_MEMORY_GIB", "32"))
# 곡이 끝난 뒤 GPU 컨테이너를 켜 두는 시간. 길면 이어서 오는 곡이 로딩(약 1분) 없이 바로 나오지만, 기다리는 시간도 과금됨.
# 테스트와 같은 10초. 사용자가 몰리는 시간대에는 60~120초로 늘리면 곡당 원가가 웜 쪽(7~10원)에 가까워짐.
MUSIC_SCALEDOWN_S = int(os.environ.get("GIFT_SONG_SCALEDOWN_S", "10"))
LM_BACKEND = os.environ.get("GIFT_SONG_LM_BACKEND", "vllm")  # vllm | pt

DATA_VOLUME = "gift-song-data"
DATA = "/data"

app = modal.App(APP_NAME)
weights = modal.Volume.from_name(WEIGHTS_VOLUME, create_if_missing=True)
data = modal.Volume.from_name(DATA_VOLUME, create_if_missing=True)
# backend/.env 를 배포할 때 읽어 Secret으로 올립니다(.env는 git에 올리지 않음).
env_secret = modal.Secret.from_dotenv(__file__)

music_image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("git", "build-essential", "curl", "ffmpeg", "libsndfile1")
    .pip_install("uv")
    .run_commands(
        f"git clone {V15_REPO} /app && cd /app && git checkout {V15_COMMIT}",
        "cd /app && uv export --frozen --no-dev --no-hashes --no-emit-project -o /tmp/requirements.txt",
        "cd /app && uv pip install --system --index-strategy unsafe-best-match"
        " --extra-index-url https://download.pytorch.org/whl/cu128 -r /tmp/requirements.txt",
    )
    .env(
        {
            "PYTHONPATH": "/app",
            "HF_HOME": f"{CACHE}/hf",
            "ACESTEP_CHECKPOINTS_DIR": V15_CHECKPOINTS,
            "PYTHONUNBUFFERED": "1",
        }
    )
    .add_local_python_source("gift_song")
)

web_image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("fastapi>=0.115", "httpx>=0.27", "pydantic>=2.7")
    .env({"DB_PATH": f"{DATA}/gift_song.db", "AUDIO_DIR": f"{DATA}/audio", "PYTHONUNBUFFERED": "1"})
    .add_local_python_source("gift_song")
)


# ---------------------------------------------------------------------------
# GPU: ACE-Step 1.5
# ---------------------------------------------------------------------------


@app.function(image=music_image, volumes={CACHE: weights}, timeout=3600, cpu=2, memory=4096)
def download_weights():
    from acestep.model_downloader import ensure_main_model

    Path(V15_CHECKPOINTS).mkdir(parents=True, exist_ok=True)
    ok, message = ensure_main_model(Path(V15_CHECKPOINTS), prefer_source="huggingface")
    print(message)
    if not ok:
        raise RuntimeError(f"ACE-Step 1.5 다운로드 실패: {message}")
    weights.commit()


@app.cls(
    image=music_image,
    gpu=GPU,
    volumes={CACHE: weights},
    cpu=MUSIC_CPU,
    memory=MUSIC_MEMORY_GIB * 1024,
    timeout=900,
    scaledown_window=MUSIC_SCALEDOWN_S,
    max_containers=int(os.environ.get("GIFT_SONG_MAX_GPUS", "2")),
)
class MusicModel:
    @modal.enter()
    def load(self):
        import torch
        from acestep.handler import AceStepHandler
        from acestep.llm_inference import LLMHandler

        if not (Path(V15_CHECKPOINTS) / V15_DIT).is_dir():
            raise RuntimeError("가중치가 없습니다. 먼저 modal run modal_app.py::download 를 실행하세요.")
        t0 = time.time()
        self.dit = AceStepHandler()
        status, ok = self.dit.initialize_service(
            project_root="/app", config_path=V15_DIT, device="cuda", offload_to_cpu=False
        )
        if not ok:
            raise RuntimeError(f"DiT 로딩 실패: {status}")
        self.llm = LLMHandler()
        status, ok = self.llm.initialize(
            checkpoint_dir=V15_CHECKPOINTS, lm_model_path=V15_LM, backend=LM_BACKEND, device="cuda",
            offload_to_cpu=False,
        )
        if not ok:
            raise RuntimeError(f"LM 로딩 실패: {status}")
        self.gpu_name = torch.cuda.get_device_name(0)
        self.load_s = time.time() - t0
        self.cold_s = time.time() - _MODULE_IMPORTED_AT
        self.first_call = True

    @modal.method()
    def generate(self, caption: str, lyrics: str, duration_s: int, bpm: int | None) -> dict:
        import subprocess
        import tempfile

        from acestep.inference import GenerationConfig, GenerationParams, generate_music
        from gift_song.config import KRW_PER_USD, modal_rate_per_sec

        t0 = time.time()
        params = GenerationParams(
            task_type="text2music",
            thinking=True,
            caption=caption,
            lyrics=lyrics,
            bpm=bpm,
            vocal_language="ko",
            duration=float(duration_s),
            inference_steps=8,  # turbo 기본값
            shift=3.0,
            guidance_scale=1.0,
            seed=-1,
        )
        config = GenerationConfig(batch_size=1, use_random_seed=True, audio_format="wav")
        out_dir = Path(tempfile.mkdtemp())
        result = generate_music(self.dit, self.llm, params=params, config=config, save_dir=str(out_dir))
        if not result.success or not result.audios:
            raise RuntimeError(result.error or result.status_message)
        audio = result.audios[0]
        wav = Path(audio["path"])
        mp3 = wav.with_suffix(".mp3")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-b:a", "128k", str(mp3)], check=True)
        tensor = audio.get("tensor")
        length = tensor.shape[-1] / audio["sample_rate"] if tensor is not None else float(duration_s)
        gen_s = time.time() - t0

        # 예산 계산용 추정 원가: 생성 시간 + (이 컨테이너의 첫 곡이면 시작~로딩 시간) + 끝난 뒤 대기 시간
        billed_s = gen_s + (self.cold_s if self.first_call else 0) + MUSIC_SCALEDOWN_S
        cost = billed_s * modal_rate_per_sec(self.gpu_name, MUSIC_CPU, MUSIC_MEMORY_GIB)
        timings = {
            "gpu": self.gpu_name,
            "generate_s": round(gen_s, 1),
            "cold_start_s": round(self.cold_s, 1) if self.first_call else 0,
            "model_load_s": round(self.load_s, 1),
            "cost_krw_est": round(cost * KRW_PER_USD, 1),
        }
        self.first_call = False
        print(f"[music] {timings}")
        return {
            "audio": mp3.read_bytes(),
            "content_type": "audio/mpeg",
            "duration_s": round(length, 1),
            "cost_usd": cost,
            "provider": "modal",
            "timings": timings,
        }


# ---------------------------------------------------------------------------
# CPU: 곡 하나 만들기 (가사 -> 음악)
# ---------------------------------------------------------------------------


@app.function(image=web_image, secrets=[env_secret], cpu=0.25, memory=512, timeout=900, retries=0)
def produce_song(form: dict, provider: str) -> dict:
    from gift_song.config import Settings
    from gift_song.pipeline import produce

    def modal_generate(caption, lyrics, duration_s, bpm):
        return MusicModel().generate.remote(caption, lyrics, duration_s, bpm)

    return produce(form, provider, Settings(), modal_generate=modal_generate)


class ModalJobRunner:
    supports_modal = True

    def submit(self, form: dict, provider: str) -> str:
        return produce_song.spawn(form, provider).object_id

    def poll(self, call_id: str):
        try:
            return "done", modal.FunctionCall.from_id(call_id).get(timeout=0)
        except modal.exception.OutputExpiredError:
            return "failed", "결과가 만료됨"
        except TimeoutError:  # 파이썬 기본 TimeoutError = 아직 안 끝남
            return "pending", None
        except Exception as error:  # produce_song 안에서 난 오류
            return "failed", f"{type(error).__name__}: {error}"


# ---------------------------------------------------------------------------
# 웹 API
# ---------------------------------------------------------------------------


@app.function(
    image=web_image,
    secrets=[env_secret],
    volumes={DATA: data},
    cpu=0.5,
    memory=1024,
    max_containers=1,  # SQLite를 쓰는 컨테이너는 하나만
    scaledown_window=300,
    timeout=600,
)
@modal.concurrent(max_inputs=50)
@modal.asgi_app()
def web():
    from gift_song.api import create_app
    from gift_song.config import Settings

    settings = Settings()

    def commit():
        try:
            data.commit()
        except Exception as error:  # commit 실패가 요청을 막지 않게
            print(f"[web] volume commit 실패: {error}")

    estimate = float(os.environ.get("MODAL_SONG_ESTIMATE_USD", "0.055"))
    return create_app(settings, ModalJobRunner(), commit=commit, modal_song_estimate_usd=estimate)


# ---------------------------------------------------------------------------
# 로컬에서 실행하는 명령
# ---------------------------------------------------------------------------


@app.local_entrypoint()
def download():
    download_weights.remote()


@app.local_entrypoint()
def smoke(
    name: str = "서연",
    relationship: str = "친구",
    occasion: str = "birthday",
    style: str = "acoustic",
    vocal: str = "female",
    story: str = "대학 동기, 시험 기간마다 같이 밤새 공부했고 요즘 취업 준비로 지쳐 있음",
    provider: str = "modal",
    count: int = 1,
):
    """배포 없이 곡을 만들어 ./outputs/ 에 저장합니다. --count 2 이상이면 두 번째 곡부터 웜 상태 비용이 보입니다."""
    form = {
        "recipient_name": name,
        "relationship": relationship,
        "occasion": occasion,
        "style": style,
        "vocal": vocal,
        "story": story,
        "sender_name": "",
        "gift_message": "",
    }
    out = Path("outputs")
    out.mkdir(exist_ok=True)
    for i in range(count):
        t0 = time.time()
        result = produce_song.remote(form, provider)
        ext = {"audio/mpeg": "mp3", "audio/wav": "wav", "audio/flac": "flac"}.get(result["content_type"], "bin")
        path = out / f"{time.strftime('%Y%m%d-%H%M%S')}_{style}_{i + 1}.{ext}"
        path.write_bytes(result["audio"])
        print(f"\n=== {i + 1}번째 곡: {result['title']} ({result['lyrics_source']}) ===")
        if result.get("lyrics_error"):
            print(f"가사 LLM 오류로 템플릿 사용: {result['lyrics_error']}")
        print(result["lyrics"])
        print(f"\n파일: {path}  길이 {result['duration_s']}초  전체 대기 {time.time() - t0:.1f}초")
        print(f"측정: {result.get('timings')}")
