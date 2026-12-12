"""토스 미니앱이 부르는 HTTP API (FastAPI).

- 사용자 구분: 미니앱이 보내는 X-Device-Id(토스 Environment.deviceId). 해시해서만 저장합니다.
- 1인 무료 곡 수, 초대 보상, 선물 링크, 이번 달 Modal 예산에 따른 생성 경로 선택을 맡습니다.
- 곡 생성은 job runner(Modal 함수 또는 로컬 스레드)에 맡기고, 앱이 상태를 물어볼 때 결과를 받아 저장합니다.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Callable, Literal

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

from .config import Settings
from .db import DB, now
from .gift_page import render_gift_page
from .lyrics import OCCASIONS, STYLES

PENDING_TIMEOUT_S = 20 * 60  # 20분이 지나도 안 끝난 곡은 실패로 보고 횟수를 돌려줌
EXT_BY_TYPE = {"audio/mpeg": "mp3", "audio/wav": "wav", "audio/flac": "flac", "audio/x-flac": "flac"}


class SongForm(BaseModel):
    recipient_name: str = Field(min_length=1, max_length=20)
    relationship: str = Field(min_length=1, max_length=20)
    occasion: Literal[tuple(OCCASIONS)]  # type: ignore[valid-type]
    style: Literal[tuple(STYLES)]  # type: ignore[valid-type]
    vocal: Literal["female", "male"] = "female"
    story: str = Field(default="", max_length=300)
    sender_name: str = Field(default="", max_length=20)
    gift_message: str = Field(default="", max_length=200)
    consent: bool = False  # 이름·사연이 가사용 외부 AI로 전송되는 데 동의


class GiftForm(BaseModel):
    sender_name: str = Field(default="", max_length=20)
    gift_message: str = Field(default="", max_length=200)


class RedeemForm(BaseModel):
    code: str = Field(min_length=4, max_length=12)


def create_app(settings: Settings, runner, commit: Callable[[], None] = lambda: None,
               modal_song_estimate_usd: float = 0.055) -> FastAPI:
    """runner: submit(form, provider) -> job_id, poll(job_id) -> (state, result), supports_modal: bool.
    commit: 쓰기 뒤에 부르는 함수(Modal 볼륨 commit)."""
    db = DB(settings.db_path)
    audio_dir = Path(settings.audio_dir)
    audio_dir.mkdir(parents=True, exist_ok=True)

    app = FastAPI(title="선물 노래 API")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins(),
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ------------------------------------------------------------ helpers
    def device_key(raw: str | None) -> str:
        if not raw or not (8 <= len(raw) <= 200):
            raise HTTPException(400, "기기 정보를 확인할 수 없어요. 앱을 다시 열어 주세요.")
        return hashlib.sha256(f"{settings.device_hash_salt}:{raw}".encode()).hexdigest()[:32]

    def base_url(request: Request) -> str:
        return (settings.public_base_url or str(request.base_url)).rstrip("/")

    def quota(device_id: str) -> dict:
        device = db.get_or_create_device(device_id)
        allowed = settings.free_songs_per_device + device["bonus_songs"]
        used = db.used_songs(device_id)
        return {
            "remaining": max(allowed - used, 0),
            "allowed": allowed,
            "used": used,
            "free_songs": settings.free_songs_per_device,
            "bonus_songs": device["bonus_songs"],
            "invite_code": device["invite_code"],
            "invited": device["invited_by"] is not None,
            "rewarded_invites": db.rewarded_invite_count(device_id),
            "invite_reward_max": settings.invite_reward_max,
            "invite_bonus_songs": settings.invite_bonus_songs,
            "song_duration_s": settings.song_duration_s,
        }

    def song_json(song, request: Request) -> dict:
        base = base_url(request)
        done = song["status"] == "done" and song["audio_file"]
        return {
            "id": song["id"],
            "status": song["status"],
            "title": song["title"],
            "lyrics": song["lyrics"],
            "recipient_name": song["recipient_name"],
            "relationship": song["relationship"],
            "occasion": song["occasion"],
            "style": song["style"],
            "sender_name": song["sender_name"],
            "gift_message": song["gift_message"],
            "duration_s": song["duration_s"],
            "provider": song["provider"],
            "created_at": song["created_at"],
            "audio_url": f"{base}/api/audio/{song['share_token']}" if done else None,
            "gift_url": f"{base}/g/{song['share_token']}" if done else None,
            "error": "노래를 만들지 못했어요. 사용 횟수는 돌려드렸어요." if song["status"] == "failed" else None,
        }

    def choose_provider() -> str:
        if settings.force_provider:
            return settings.force_provider
        if runner.supports_modal:
            spent = db.modal_spend_this_month(modal_song_estimate_usd)
            if spent + modal_song_estimate_usd <= settings.modal_monthly_budget_usd:
                return "modal"
        external = settings.external_music_provider
        if external in ("deapi", "fal"):
            return external
        raise HTTPException(503, "이번 달에 무료로 만들 수 있는 노래를 모두 만들었어요. 다음 달에 다시 와 주세요.")

    def finalize(song):
        """끝난 작업의 결과를 받아 저장합니다. 이 서버만 DB와 오디오 파일을 씁니다."""
        if song is None or song["status"] != "pending":
            return song
        state, result = ("pending", None)
        if song["call_id"]:
            try:
                state, result = runner.poll(song["call_id"])
            except Exception as error:
                state, result = "failed", f"{type(error).__name__}: {error}"
        if state == "pending" and now() - song["created_at"] > PENDING_TIMEOUT_S:
            state, result = "failed", "시간 초과"
        if state == "pending":
            return song
        if state == "failed":
            db.finish_song(song["id"], status="failed", error=str(result)[:500])
        else:
            ext = EXT_BY_TYPE.get(result["content_type"], "bin")
            filename = f"{song['id']}.{ext}"
            (audio_dir / filename).write_bytes(result["audio"])
            db.finish_song(
                song["id"],
                status="done",
                title=result["title"],
                lyrics=result["lyrics"],
                caption=result["caption"],
                lyrics_source=result["lyrics_source"],
                error=result.get("lyrics_error"),
                audio_file=filename,
                content_type=result["content_type"],
                duration_s=result.get("duration_s"),
                cost_usd=float(result.get("cost_usd") or 0),
                provider=result.get("provider", song["provider"]),
            )
            # 초대받은 사람의 첫 완성 곡이면 초대한 사람에게 보상
            if db.done_songs(song["device_id"]) == 1:
                db.reward_inviter(song["device_id"], settings.invite_bonus_songs, settings.invite_reward_max)
        commit()
        return db.get_song(song["id"])

    def owned_song(song_id: str, device_id: str):
        song = db.get_song(song_id)
        if song is None or song["device_id"] != device_id or song["status"] == "deleted":
            raise HTTPException(404, "노래를 찾을 수 없어요.")
        return song

    # ------------------------------------------------------------- routes
    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/me")
    def me(x_device_id: str | None = Header(default=None)):
        device_id = device_key(x_device_id)
        result = quota(device_id)
        commit()
        return result

    @app.post("/api/invite/redeem")
    def redeem(form: RedeemForm, x_device_id: str | None = Header(default=None)):
        device_id = device_key(x_device_id)
        device = db.get_or_create_device(device_id)
        inviter = db.device_by_invite_code(form.code.strip())
        if inviter is None:
            raise HTTPException(404, "없는 초대 코드예요.")
        if inviter["id"] == device_id:
            raise HTTPException(400, "내 초대 코드는 쓸 수 없어요.")
        if device["invited_by"] is not None:
            raise HTTPException(400, "이미 초대 코드를 입력했어요.")
        if db.used_songs(device_id) > 0:
            raise HTTPException(400, "초대 코드는 첫 노래를 만들기 전에만 입력할 수 있어요.")
        db.set_invited_by(device_id, inviter["id"], settings.invitee_bonus_songs)
        commit()
        return quota(device_id)

    @app.post("/api/songs")
    def create_song(form: SongForm, request: Request, x_device_id: str | None = Header(default=None)):
        device_id = device_key(x_device_id)
        if not form.consent:
            raise HTTPException(400, "이름과 사연을 가사 생성 AI로 보내는 데 동의해 주세요.")
        for pending in db.pending_songs(device_id):
            finalize(pending)
        if db.device_has_pending(device_id):
            raise HTTPException(409, "지금 만들고 있는 노래가 끝나면 다음 노래를 만들 수 있어요.")
        if quota(device_id)["remaining"] <= 0:
            raise HTTPException(403, "무료로 만들 수 있는 노래를 모두 만들었어요. 친구를 초대하면 더 만들 수 있어요.")
        if db.pending_count() >= settings.max_pending_jobs:
            raise HTTPException(503, "지금 노래를 만드는 사람이 많아요. 잠시 뒤에 다시 시도해 주세요.")
        provider = choose_provider()
        data = form.model_dump(exclude={"consent"})
        data = {k: v.strip() if isinstance(v, str) else v for k, v in data.items()}
        song = db.create_song(device_id, provider, data)
        try:
            job_id = runner.submit(data, provider)
        except Exception as error:
            db.finish_song(song["id"], status="failed", error=f"submit: {error}"[:500])
            commit()
            raise HTTPException(500, "노래 만들기를 시작하지 못했어요. 잠시 뒤에 다시 시도해 주세요.")
        db.set_call_id(song["id"], job_id)
        commit()
        return {"song": song_json(db.get_song(song["id"]), request), "me": quota(device_id)}

    @app.get("/api/songs")
    def list_songs(request: Request, x_device_id: str | None = Header(default=None)):
        device_id = device_key(x_device_id)
        for pending in db.pending_songs(device_id):
            finalize(pending)
        return {"songs": [song_json(s, request) for s in db.songs_for_device(device_id)]}

    @app.get("/api/songs/{song_id}")
    def get_song(song_id: str, request: Request, x_device_id: str | None = Header(default=None)):
        device_id = device_key(x_device_id)
        song = finalize(owned_song(song_id, device_id))
        return song_json(song, request)

    @app.patch("/api/songs/{song_id}/gift")
    def update_gift(song_id: str, form: GiftForm, request: Request, x_device_id: str | None = Header(default=None)):
        device_id = device_key(x_device_id)
        owned_song(song_id, device_id)
        db.update_gift(song_id, device_id, form.sender_name.strip(), form.gift_message.strip())
        commit()
        return song_json(db.get_song(song_id), request)

    @app.delete("/api/songs/{song_id}")
    def delete_song(song_id: str, x_device_id: str | None = Header(default=None)):
        device_id = device_key(x_device_id)
        row = db.delete_song(song_id, device_id)
        if row is None:
            raise HTTPException(404, "지울 수 있는 노래가 없어요.")
        if row["audio_file"]:
            (audio_dir / row["audio_file"]).unlink(missing_ok=True)
        commit()
        return {"ok": True}

    @app.get("/api/audio/{token}")
    def audio(token: str):
        song = finalize(db.song_by_token(token))
        if song is None or song["status"] != "done" or not song["audio_file"]:
            raise HTTPException(404, "노래를 찾을 수 없어요.")
        return FileResponse(audio_dir / song["audio_file"], media_type=song["content_type"])

    @app.get("/api/gifts/{token}")
    def gift(token: str, request: Request):
        song = finalize(db.song_by_token(token))
        if song is None or song["status"] != "done":
            raise HTTPException(404, "노래를 찾을 수 없어요.")
        return {
            "title": song["title"],
            "lyrics": song["lyrics"],
            "recipient_name": song["recipient_name"],
            "sender_name": song["sender_name"],
            "gift_message": song["gift_message"],
            "occasion": song["occasion"],
            "audio_url": f"{base_url(request)}/api/audio/{token}",
        }

    @app.get("/g/{token}", response_class=HTMLResponse)
    def gift_page(token: str, request: Request):
        song = finalize(db.song_by_token(token))
        app_url = f"intoss://{settings.toss_app_name}?gift={token}"
        return render_gift_page(song, f"{base_url(request)}/api/audio/{token}", app_url)

    return app
