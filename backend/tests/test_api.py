"""GPU 없이 API 흐름을 확인하는 테스트: pytest -q (backend 폴더에서)."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from gift_song.api import create_app
from gift_song.config import Settings
from gift_song.pipeline import LocalJobRunner

FORM = {
    "recipient_name": "서연",
    "relationship": "친구",
    "occasion": "birthday",
    "style": "acoustic",
    "story": "시험 기간마다 같이 밤새 공부함",
    "consent": True,
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LYRICS_API_KEY", "")
    settings = Settings(
        db_path=str(tmp_path / "db.sqlite"),
        audio_dir=str(tmp_path / "audio"),
        force_provider="mock",
        lyrics_api_key="",
        invite_bonus_songs=2,
        invite_reward_max=1,
    )
    return TestClient(create_app(settings, LocalJobRunner(settings)))


def h(device: str) -> dict:
    return {"X-Device-Id": device}


def wait_done(client, device, song_id):
    for _ in range(100):
        song = client.get(f"/api/songs/{song_id}", headers=h(device)).json()
        if song["status"] != "pending":
            return song
        time.sleep(0.05)
    raise AssertionError("곡이 끝나지 않음")


def make_song(client, device):
    r = client.post("/api/songs", json=FORM, headers=h(device))
    assert r.status_code == 200, r.text
    return wait_done(client, device, r.json()["song"]["id"])


def test_quota_gift_and_audio(client):
    me = client.get("/api/me", headers=h("device-aaaa")).json()
    assert me["remaining"] == 3
    song = make_song(client, "device-aaaa")
    assert song["status"] == "done" and song["title"] == "서연에게"
    assert "[Chorus]" in song["lyrics"]
    token_path = song["audio_url"].split("testserver")[1]
    audio = client.get(token_path)
    assert audio.status_code == 200 and audio.headers["content-type"] == "audio/wav"
    page = client.get(song["gift_url"].split("testserver")[1])
    assert "서연" in page.text and "<audio" in page.text
    # 다른 기기는 남의 곡을 못 봄
    assert client.get(f"/api/songs/{song['id']}", headers=h("device-bbbb")).status_code == 404
    make_song(client, "device-aaaa")
    make_song(client, "device-aaaa")
    r = client.post("/api/songs", json=FORM, headers=h("device-aaaa"))
    assert r.status_code == 403
    # 지워도 횟수는 돌아오지 않음
    assert client.delete(f"/api/songs/{song['id']}", headers=h("device-aaaa")).json()["ok"]
    assert client.get("/api/me", headers=h("device-aaaa")).json()["remaining"] == 0


def test_consent_required(client):
    r = client.post("/api/songs", json={**FORM, "consent": False}, headers=h("device-cccc"))
    assert r.status_code == 400


def test_invite_reward_after_first_song_with_cap(client):
    inviter = client.get("/api/me", headers=h("inviter-1")).json()
    code = inviter["invite_code"]
    assert client.post("/api/invite/redeem", json={"code": code}, headers=h("inviter-1")).status_code == 400
    assert client.post("/api/invite/redeem", json={"code": code}, headers=h("friend-01")).status_code == 200
    assert client.post("/api/invite/redeem", json={"code": code}, headers=h("friend-01")).status_code == 400
    # 친구가 첫 곡을 완성하기 전에는 보상 없음
    assert client.get("/api/me", headers=h("inviter-1")).json()["remaining"] == 3
    make_song(client, "friend-01")
    assert client.get("/api/me", headers=h("inviter-1")).json()["remaining"] == 5
    # 상한(테스트에선 1명)을 넘으면 더 주지 않음
    client.post("/api/invite/redeem", json={"code": code}, headers=h("friend-02"))
    make_song(client, "friend-02")
    assert client.get("/api/me", headers=h("inviter-1")).json()["remaining"] == 5


def test_budget_falls_back_to_external_or_stops(tmp_path):
    class FakeModalRunner(LocalJobRunner):
        supports_modal = True

    settings = Settings(db_path=str(tmp_path / "db"), audio_dir=str(tmp_path / "a"), force_provider="",
                        modal_monthly_budget_usd=0.05, external_music_provider="none", lyrics_api_key="")
    runner = FakeModalRunner(settings)
    runner.submit = lambda form, provider: runner.pool.submit(lambda: None) and "never"  # 끝나지 않는 작업
    client = TestClient(create_app(settings, runner, modal_song_estimate_usd=0.04))
    r = client.post("/api/songs", json=FORM, headers=h("budget-01"))
    assert r.status_code == 200 and r.json()["song"]["provider"] == "modal"
    # 진행 중인 곡의 추정치가 예산을 채워서 두 번째 기기는 막힘(외부 API 없음)
    r = client.post("/api/songs", json=FORM, headers=h("budget-02"))
    assert r.status_code == 503


def test_l40s_price_not_mistaken_for_l4():
    from gift_song.config import MODAL_GPU_PRICE_PER_SEC, modal_rate_per_sec

    assert modal_rate_per_sec("NVIDIA L40S", 0, 0) == MODAL_GPU_PRICE_PER_SEC["L40S"]
    assert modal_rate_per_sec("NVIDIA L4", 0, 0) == MODAL_GPU_PRICE_PER_SEC["L4"]


def test_lyrics_retries_without_unknown_options(monkeypatch):
    import json

    import httpx

    from gift_song import lyrics as lyrics_mod
    from gift_song.config import Settings

    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append((sorted(body), request.headers["authorization"]))
        if "chat_template_kwargs" in body:
            return httpx.Response(400, json={"error": "unknown field"})
        content = json.dumps({"title": "생일 축하", "lyrics": "[Verse 1]\n" + "축하해 " * 10 + "\n[Chorus]\n" + "라라라 " * 10})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    real_client = httpx.Client
    monkeypatch.setattr(lyrics_mod.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setenv("LYRICS_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("MODAL_PROXY_TOKEN_ID", "wk-test")
    monkeypatch.setenv("MODAL_PROXY_TOKEN_SECRET", "ws-test")
    monkeypatch.delenv("LYRICS_API_KEY", raising=False)
    result = lyrics_mod.write_lyrics({"recipient_name": "민지", "relationship": "친구", "occasion": "birthday", "style": "pop", "vocal": "female", "story": ""}, Settings())
    assert result["source"] == "llm"
    assert seen[0][1] == "Bearer wk-test.ws-test"
    assert "chat_template_kwargs" in seen[0][0] and "chat_template_kwargs" not in seen[1][0]
