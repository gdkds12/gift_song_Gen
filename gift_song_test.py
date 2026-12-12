"""선물 노래 테스트: ACE Music V1 Flash와 ACE-Step 1.5를 같은 가사로 Modal에서 비교합니다.

실행 예 (자세한 내용은 README.md):

    modal run gift_song_test.py::download                 # 가중치를 볼륨에 한 번만 받기 (CPU)
    modal run gift_song_test.py::main                     # 두 모델 모두, L40S, samples.json 전체
    modal run gift_song_test.py::main --models flash --gpu A100-80GB
    modal run gift_song_test.py::main --only ko_birthday_acoustic,en_birthday_indiepop

각 모델은 자기 컨테이너 하나에서 곡을 차례로 만듭니다. 그래서 첫 곡 전의 모델 로딩 시간이
콜드 스타트이고, 곡마다의 시간은 모델이 이미 올라간 상태(웜)의 생성 시간입니다.
결과 오디오는 볼륨(outputs/<run_id>/)과 로컬 ./ace_outputs/<run_id>/ 두 곳에 저장됩니다.

이 파일은 공식 저장소의 코드를 그대로 불러 씁니다.
- Flash: ACE-Music/ACE-Music-V1-Flash, acemusic/generate.py와 같은 Pipeline/Session 흐름
- 1.5:   ace-step/ACE-Step-1.5, run_generate_test.py와 같은 handler + generate_music 흐름
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import modal

# 컨테이너가 이 모듈을 처음 불러온 시각 = 컨테이너가 뜬 시각에 가장 가까운 값
_MODULE_IMPORTED_AT = time.time()

APP_NAME = "ace-gift-song-test"
VOLUME_NAME = "ace-gift-song-cache"
CACHE = "/cache"

FLASH_REPO = "https://github.com/ACE-Music/ACE-Music-V1-Flash.git"
FLASH_COMMIT = "7491a3ecc3639dda3e6367f4e5797a32d270650c"  # 2026-12-12에 확인한 커밋
FLASH_HF_REPO = "ACE-Music/ACE-Music-V1-Flash"
FLASH_MODELS = f"{CACHE}/flash/models"

V15_REPO = "https://github.com/ace-step/ACE-Step-1.5.git"
V15_COMMIT = "ca1e85fe9430179831e6bc6be790c332190a3866"  # 2026-12-12에 확인한 커밋
V15_CHECKPOINTS = f"{CACHE}/v15/checkpoints"
V15_DIT = "acestep-v15-turbo"
V15_LM = "acestep-5Hz-lm-1.7B"  # 메인 묶음(ACE-Step/Ace-Step1.5)에 들어 있음

# Modal 가격표 (modal.com/pricing, 2026-12-11 확인). 초당 USD.
GPU_PRICE_PER_SEC = {
    "L4": 0.000206,
    "A10": 0.000275,
    "L40S": 0.000553,
    "A100-40GB": 0.000608,
    "A100-80GB": 0.000747,
    "RTX-PRO-6000": 0.000942,
    "H100": 0.001192,
}
CPU_CORES = 4
MEMORY_GIB = 32
CPU_PRICE_PER_CORE_SEC = 0.0000131
MEMORY_PRICE_PER_GIB_SEC = 0.00000222
CPU_MEM_PRICE_PER_SEC = CPU_CORES * CPU_PRICE_PER_CORE_SEC + MEMORY_GIB * MEMORY_PRICE_PER_GIB_SEC
KRW_PER_USD = 1400
SCALEDOWN_SECONDS = 10  # 요청이 끝나고 컨테이너가 꺼지기까지 기다리는 시간 (이것도 과금됨)

app = modal.App(APP_NAME)
volume = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)

_COMMON_APT = ("git", "build-essential", "curl", "ffmpeg", "libsndfile1")

# Flash: Python 3.12 이상, PyTorch + vLLM extra (docs/INSTALL.md). 저장소의 uv.lock 버전 그대로 설치.
flash_image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install(*_COMMON_APT)
    .pip_install("uv")
    .run_commands(
        f"git clone {FLASH_REPO} /app && cd /app && git checkout {FLASH_COMMIT}",
        "cd /app && uv export --frozen --no-dev --no-hashes --no-emit-project"
        " --extra pytorch --extra vllm -o /tmp/requirements.txt",
        "cd /app && uv pip install --system -r /tmp/requirements.txt",
        "uv pip install --system huggingface_hub",
    )
    .env({"PYTHONPATH": "/app", "HF_HOME": f"{CACHE}/hf", "PYTHONUNBUFFERED": "1"})
)

# ACE-Step 1.5: Python 3.11 (리눅스용 flash-attn 휠이 cp311), torch 2.10.0+cu128은 PyTorch 인덱스에서.
v15_image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install(*_COMMON_APT)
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
)


# ---------------------------------------------------------------------------
# 1) 가중치 받기: GPU 없이 CPU 컨테이너에서 볼륨으로. 두 번째부터는 이미 있으면 건너뜁니다.
# ---------------------------------------------------------------------------


@app.function(image=flash_image, volumes={CACHE: volume}, timeout=3600, cpu=2, memory=4096)
def download_flash():
    from huggingface_hub import snapshot_download

    t0 = time.time()
    # lm(BF16) + dit + decoder만. drafter와 양자화 LM은 NVIDIA vLLM 기본 설정에서 쓰지 않음.
    snapshot_download(
        FLASH_HF_REPO,
        local_dir=FLASH_MODELS,
        allow_patterns=["lm/*", "dit/*", "decoder/*", "*.md", "LICENSE*"],
    )
    volume.commit()
    print(f"Flash 가중치 준비 완료: {FLASH_MODELS} ({time.time() - t0:.0f}초)")


@app.function(image=v15_image, volumes={CACHE: volume}, timeout=3600, cpu=2, memory=4096)
def download_v15():
    from acestep.model_downloader import ensure_main_model

    t0 = time.time()
    Path(V15_CHECKPOINTS).mkdir(parents=True, exist_ok=True)
    ok, message = ensure_main_model(Path(V15_CHECKPOINTS), prefer_source="huggingface")
    print(message)
    if not ok:
        raise RuntimeError(f"ACE-Step 1.5 다운로드 실패: {message}")
    for name in (V15_DIT, V15_LM):
        if not (Path(V15_CHECKPOINTS) / name).is_dir():
            raise RuntimeError(f"{name} 폴더가 없습니다: {V15_CHECKPOINTS}")
    volume.commit()
    print(f"ACE-Step 1.5 가중치 준비 완료: {V15_CHECKPOINTS} ({time.time() - t0:.0f}초)")


# ---------------------------------------------------------------------------
# 2) 생성 컨테이너
# ---------------------------------------------------------------------------


def _mp3_bytes(wav_path: Path) -> bytes:
    import subprocess

    mp3_path = wav_path.with_suffix(".mp3")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav_path), "-b:a", "192k", str(mp3_path)],
        check=True,
    )
    return mp3_path.read_bytes()


def _container_info(loaded_at: float, load_seconds: float) -> dict:
    import torch

    return {
        "gpu_name": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "none",
        "container_start_to_ready_s": round(loaded_at - _MODULE_IMPORTED_AT, 2),
        "model_load_s": round(load_seconds, 2),
    }


_CLS_OPTIONS = dict(
    gpu="L40S",
    volumes={CACHE: volume},
    timeout=3600,
    scaledown_window=SCALEDOWN_SECONDS,
    cpu=CPU_CORES,
    memory=MEMORY_GIB * 1024,
)


@app.cls(image=flash_image, **_CLS_OPTIONS)
class FlashModel:
    @modal.enter()
    def load(self):
        import argparse

        from acemusic.backend import add_model_arguments, worker_commands
        from acemusic.host.logging_setup import configure
        from acemusic.pipeline import Pipeline

        configure("cli")
        if not (Path(FLASH_MODELS) / "lm" / "config.json").is_file():
            raise RuntimeError("Flash 가중치가 없습니다. 먼저 modal run gift_song_test.py::download 를 실행하세요.")
        t0 = time.time()
        parser = argparse.ArgumentParser()
        add_model_arguments(parser)
        # NVIDIA: PyTorch가 DiT와 디코더를, vLLM이 언어 모델(BF16)을 맡는 기본 구성
        args = parser.parse_args(["--models", FLASH_MODELS, "--backend", "pytorch", "--lm-backend", "vllm"])
        self.logs = Path("/tmp/flash-logs")
        self.pipeline = Pipeline(worker_commands(args), self.logs, quiet=False)
        # 언어 모델 워커와 오디오 워커가 모두 "ready"를 보낼 때까지 기다림 = 모델 로딩 끝
        for worker in dict.fromkeys(self.pipeline.workers.values()):
            worker.wait_ready()
        self.loaded_at = time.time()
        self.load_seconds = self.loaded_at - t0

    @modal.method()
    def generate(self, samples: list[dict], run_id: str) -> dict:
        from acemusic.audio_output import committed_pcm, write_wav
        from acemusic.options import validate_options
        from acemusic.session import Session
        from acemusic.timeline import SAMPLE_RATE

        out_dir = Path(CACHE) / "outputs" / run_id / "flash"
        out_dir.mkdir(parents=True, exist_ok=True)
        sessions_root = Path("/tmp/flash-sessions")
        sessions_root.mkdir(parents=True, exist_ok=True)
        results = []
        for sample in samples:
            row = {"id": sample["id"], "model": "flash"}
            t0 = time.time()
            try:
                options = validate_options(
                    dict(
                        caption=sample["caption"],
                        lyrics=sample.get("lyrics", ""),
                        seed=sample.get("seed"),
                        duration=sample.get("duration"),
                        bpm=sample.get("bpm"),
                        keyscale=sample.get("keyscale") or None,
                        timesignature=sample.get("timesignature") or None,
                        abc=False,
                        music=True,
                        score=None,
                        sampler="ab3",
                        steps=15,
                        cfg_scale=1,
                        fixed_window=True,
                        streaming=True,
                    )
                )
                session = Session(sessions_root, options)
                self.pipeline.run(session)
                row["generate_s"] = round(time.time() - t0, 2)
                first = next((e for e in session.events if e.get("event") == "first_pcm"), None)
                row["first_audio_s"] = round(first["elapsed"], 2) if first and "elapsed" in first else None
                if session.status != "complete":
                    error = next(
                        (e.get("message", "") for e in reversed(session.events) if e.get("event") == "error"), ""
                    )
                    raise RuntimeError(f"{session.status}: {error}")
                audio = committed_pcm(session.pcm)
                if not len(audio):
                    raise RuntimeError("빈 오디오")
                wav_path = out_dir / f"{sample['id']}.wav"
                write_wav(audio, wav_path)
                row["audio_s"] = round(len(audio) / SAMPLE_RATE, 2)
                row["mp3"] = _mp3_bytes(wav_path)
                row["ok"] = True
            except Exception as error:  # 한 곡이 실패해도 나머지는 계속
                row.setdefault("generate_s", round(time.time() - t0, 2))
                row["ok"] = False
                row["error"] = f"{type(error).__name__}: {error}"
            results.append(row)
            print(f"[flash] {row['id']}: ok={row['ok']} {row.get('generate_s')}s gen, {row.get('audio_s')}s audio")
        volume.commit()
        return {"model": "flash", **_container_info(self.loaded_at, self.load_seconds), "songs": results}

    @modal.exit()
    def close(self):
        self.pipeline.close()


@app.cls(image=v15_image, **_CLS_OPTIONS)
class V15Model:
    @modal.enter()
    def load(self):
        from acestep.handler import AceStepHandler
        from acestep.llm_inference import LLMHandler

        if not (Path(V15_CHECKPOINTS) / V15_DIT).is_dir():
            raise RuntimeError("ACE-Step 1.5 가중치가 없습니다. 먼저 modal run gift_song_test.py::download 를 실행하세요.")
        t0 = time.time()
        self.dit = AceStepHandler()
        status, ok = self.dit.initialize_service(
            project_root="/app", config_path=V15_DIT, device="cuda", offload_to_cpu=False
        )
        if not ok:
            raise RuntimeError(f"DiT 로딩 실패: {status}")
        self.llm = LLMHandler()
        status, ok = self.llm.initialize(
            checkpoint_dir=V15_CHECKPOINTS, lm_model_path=V15_LM, backend="vllm", device="cuda", offload_to_cpu=False
        )
        if not ok:
            raise RuntimeError(f"LM 로딩 실패: {status}")
        self.loaded_at = time.time()
        self.load_seconds = self.loaded_at - t0

    @modal.method()
    def generate(self, samples: list[dict], run_id: str) -> dict:
        from acestep.inference import GenerationConfig, GenerationParams, generate_music

        out_dir = Path(CACHE) / "outputs" / run_id / "v15"
        out_dir.mkdir(parents=True, exist_ok=True)
        results = []
        for sample in samples:
            row = {"id": sample["id"], "model": "v15"}
            t0 = time.time()
            try:
                params = GenerationParams(
                    task_type="text2music",
                    thinking=True,
                    caption=sample["caption"],
                    lyrics=sample.get("lyrics", ""),
                    bpm=sample.get("bpm"),
                    keyscale=sample.get("keyscale", ""),
                    timesignature=str(sample.get("timesignature", "")),
                    vocal_language=sample.get("language", "unknown"),
                    duration=float(sample.get("duration") or -1),
                    inference_steps=8,  # turbo 기본값
                    shift=3.0,  # turbo 권장값
                    guidance_scale=1.0,
                    seed=int(sample.get("seed", -1)),
                )
                config = GenerationConfig(
                    batch_size=1, use_random_seed=False, seeds=[params.seed], audio_format="wav"
                )
                result = generate_music(self.dit, self.llm, params=params, config=config, save_dir=str(out_dir))
                row["generate_s"] = round(time.time() - t0, 2)
                row["first_audio_s"] = None  # 1.5는 곡 전체가 끝난 뒤에 오디오가 나옴
                if not result.success or not result.audios:
                    raise RuntimeError(result.error or result.status_message)
                audio = result.audios[0]
                tensor = audio.get("tensor")
                row["audio_s"] = round(tensor.shape[-1] / audio["sample_rate"], 2) if tensor is not None else None
                src = Path(audio["path"])
                wav_path = out_dir / f"{sample['id']}.wav"
                src.replace(wav_path)
                row["mp3"] = _mp3_bytes(wav_path)
                costs = result.extra_outputs.get("time_costs", {})
                row["lm_s"] = round(costs.get("lm_total_time", 0.0), 2)
                row["dit_s"] = round(costs.get("dit_total_time_cost", 0.0), 2)
                row["ok"] = True
            except Exception as error:
                row.setdefault("generate_s", round(time.time() - t0, 2))
                row["ok"] = False
                row["error"] = f"{type(error).__name__}: {error}"
            results.append(row)
            print(f"[v15] {row['id']}: ok={row['ok']} {row.get('generate_s')}s gen, {row.get('audio_s')}s audio")
        volume.commit()
        return {"model": "v15", **_container_info(self.loaded_at, self.load_seconds), "songs": results}


# ---------------------------------------------------------------------------
# 3) 로컬에서 실행: 결과 저장 + 비용 표
# ---------------------------------------------------------------------------

MODEL_CLASSES = {"flash": FlashModel, "v15": V15Model}
MODEL_LABELS = {"flash": "ACE Music V1 Flash", "v15": "ACE-Step 1.5 turbo"}


@app.local_entrypoint()
def main(
    models: str = "flash,v15",
    gpu: str = "L40S",
    samples: str = "samples.json",
    only: str = "",
):
    chosen = [m.strip() for m in models.split(",") if m.strip()]
    unknown = [m for m in chosen if m not in MODEL_CLASSES]
    if unknown:
        raise SystemExit(f"모르는 모델: {unknown}. flash, v15 중에서 고르세요.")
    if gpu not in GPU_PRICE_PER_SEC:
        raise SystemExit(f"가격표에 없는 GPU: {gpu}. 가능: {', '.join(GPU_PRICE_PER_SEC)}")

    data = json.loads(Path(samples).read_text(encoding="utf-8"))
    songs = data["samples"]
    if only:
        wanted = {s.strip() for s in only.split(",")}
        songs = [s for s in songs if s["id"] in wanted]
    if not songs:
        raise SystemExit("돌릴 곡이 없습니다. --only 값을 확인하세요.")

    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    local_dir = Path("ace_outputs") / run_id
    local_dir.mkdir(parents=True, exist_ok=True)
    print(f"run {run_id}: 모델 {chosen}, GPU {gpu}, 곡 {len(songs)}개")

    # 두 모델을 동시에 띄웁니다(컨테이너 2개). 비용은 각 컨테이너 시간만큼 따로 나갑니다.
    calls = {}
    for name in chosen:
        cls = MODEL_CLASSES[name].with_options(gpu=gpu)
        calls[name] = (time.time(), cls().generate.spawn(songs, run_id))

    reports = []
    for name, (started, call) in calls.items():
        report = call.get()
        report["wall_s"] = round(time.time() - started, 2)
        for song in report["songs"]:
            mp3 = song.pop("mp3", None)
            if mp3:
                path = local_dir / f"{name}_{song['id']}.mp3"
                path.write_bytes(mp3)
                song["file"] = str(path)
        reports.append(report)

    gpu_rate = GPU_PRICE_PER_SEC[gpu]
    full_rate = gpu_rate + CPU_MEM_PRICE_PER_SEC

    def krw(seconds, rate):
        return seconds * rate * KRW_PER_USD

    print()
    for report in reports:
        name = report["model"]
        load = report["model_load_s"]
        print(f"=== {MODEL_LABELS[name]} on {report['gpu_name']} ===")
        print(f"모델 로딩 {load:.1f}초, 컨테이너 시작부터 준비까지 {report['container_start_to_ready_s']:.1f}초,"
              f" 로컬 호출부터 끝까지 {report['wall_s']:.1f}초")
        print(f"{'곡':<24}{'생성(s)':>9}{'길이(s)':>9}{'첫소리(s)':>10}{'배속':>7}{'웜 원/곡':>11}{'단독 원/곡':>12}")
        ok_songs = [s for s in report["songs"] if s.get("ok")]
        for s in report["songs"]:
            if not s.get("ok"):
                print(f"{s['id']:<24} 실패: {s.get('error', '')[:120]}")
                continue
            gen, length = s["generate_s"], s.get("audio_s") or 0
            speed = length / gen if gen else 0
            warm = krw(gen, full_rate)
            # 단독: 손님이 한 명뿐이라 컨테이너를 새로 띄우고, 한 곡 만들고, scaledown까지 기다린 경우
            isolated = krw(report["container_start_to_ready_s"] + gen + SCALEDOWN_SECONDS, full_rate)
            s["warm_krw"], s["isolated_krw"] = round(warm, 1), round(isolated, 1)
            first = f"{s['first_audio_s']:.1f}" if s.get("first_audio_s") is not None else "-"
            print(f"{s['id']:<24}{gen:>9.1f}{length:>9.1f}{first:>10}{speed:>7.1f}{warm:>11.1f}{isolated:>12.1f}")
        if ok_songs:
            gen_total = sum(s["generate_s"] for s in ok_songs)
            audio_total = sum(s.get("audio_s") or 0 for s in ok_songs)
            per_min = gen_total / audio_total * 60 if audio_total else 0
            report["summary"] = {
                "songs_ok": len(ok_songs),
                "avg_generate_s": round(gen_total / len(ok_songs), 2),
                "warm_krw_per_audio_minute": round(krw(per_min, full_rate), 1),
                "warm_krw_per_audio_minute_gpu_only": round(krw(per_min, gpu_rate), 1),
            }
            print(f"평균 생성 {gen_total / len(ok_songs):.1f}초/곡, 노래 1분당 웜 원가 {krw(per_min, full_rate):.1f}원"
                  f" (GPU만 {krw(per_min, gpu_rate):.1f}원)")
        container_s = report["container_start_to_ready_s"] + sum(s["generate_s"] for s in report["songs"])
        print(f"이번 실행의 이 모델 컨테이너 비용(추정): 약 {krw(container_s + SCALEDOWN_SECONDS, full_rate):.0f}원")
        print()

    meta = {
        "run_id": run_id,
        "gpu": gpu,
        "price_per_sec_usd": {"gpu": gpu_rate, "cpu_mem": round(CPU_MEM_PRICE_PER_SEC, 8)},
        "krw_per_usd": KRW_PER_USD,
        "scaledown_s": SCALEDOWN_SECONDS,
        "reports": reports,
    }
    (local_dir / "metrics.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"오디오와 metrics.json: {local_dir}/")
    print(f"볼륨 사본(wav): modal volume get {VOLUME_NAME} outputs/{run_id} ./ace_outputs_wav")


@app.local_entrypoint()
def download(models: str = "flash,v15"):
    chosen = {m.strip() for m in models.split(",")}
    if "flash" in chosen:
        download_flash.remote()
    if "v15" in chosen:
        download_v15.remote()
