"""SQLite 저장소.

MVP라서 SQLite 파일 하나를 씁니다. Modal에서는 API 컨테이너를 1개로 묶고(max_containers=1),
쓰기마다 볼륨에 commit 합니다. 그래서 쓰는 쪽은 언제나 API 컨테이너 하나뿐입니다.
사용자가 늘면 같은 함수들을 Postgres로 옮기면 됩니다.
"""

from __future__ import annotations

import secrets
import sqlite3
import string
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY,              -- 기기 ID의 해시 (원래 값은 저장하지 않음)
    invite_code TEXT UNIQUE NOT NULL,
    bonus_songs INTEGER NOT NULL DEFAULT 0,
    invited_by TEXT,                  -- 나를 초대한 기기
    invite_rewarded INTEGER NOT NULL DEFAULT 0,  -- 내 첫 곡으로 초대한 사람에게 보상이 나갔는지
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS songs (
    id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    status TEXT NOT NULL,             -- pending | done | failed
    provider TEXT NOT NULL,           -- modal | deapi | fal | mock
    call_id TEXT,                     -- Modal FunctionCall id (또는 로컬 작업 id)
    recipient_name TEXT NOT NULL,
    relationship TEXT NOT NULL,
    occasion TEXT NOT NULL,
    style TEXT NOT NULL,
    story TEXT NOT NULL,
    sender_name TEXT NOT NULL DEFAULT '',
    gift_message TEXT NOT NULL DEFAULT '',
    title TEXT,
    lyrics TEXT,
    caption TEXT,
    audio_file TEXT,
    content_type TEXT,
    duration_s REAL,
    cost_usd REAL NOT NULL DEFAULT 0, -- 추정 원가 (Modal이면 예산 계산에 씀)
    lyrics_source TEXT,               -- llm | template
    error TEXT,
    share_token TEXT UNIQUE NOT NULL,
    month TEXT NOT NULL,              -- KST 기준 YYYY-MM
    created_at REAL NOT NULL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS songs_device ON songs(device_id, created_at);
CREATE INDEX IF NOT EXISTS songs_status ON songs(status);
"""

_CODE_ALPHABET = "".join(c for c in string.ascii_uppercase + string.digits if c not in "0O1IL")


def now() -> float:
    return time.time()


def month_kst(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts or now(), KST).strftime("%Y-%m")


def new_invite_code() -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(6))


def new_id() -> str:
    return secrets.token_urlsafe(9)


def new_share_token() -> str:
    return secrets.token_urlsafe(12)


class DB:
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def conn(self):
        # 요청마다 새 연결. WAL을 쓰지 않아야 볼륨 commit 때 파일 하나만 옮겨집니다.
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=DELETE")
        try:
            yield c
            c.commit()
        finally:
            c.close()

    # -------------------------------------------------------------- devices
    def get_or_create_device(self, device_id: str) -> sqlite3.Row:
        with self.conn() as c:
            row = c.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
            if row:
                return row
            for _ in range(10):
                try:
                    c.execute(
                        "INSERT INTO devices (id, invite_code, created_at) VALUES (?, ?, ?)",
                        (device_id, new_invite_code(), now()),
                    )
                    break
                except sqlite3.IntegrityError:
                    continue  # 초대 코드가 겹치면 다시
            return c.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()

    def device_by_invite_code(self, code: str) -> sqlite3.Row | None:
        with self.conn() as c:
            return c.execute("SELECT * FROM devices WHERE invite_code=?", (code.upper(),)).fetchone()

    def set_invited_by(self, device_id: str, inviter_id: str, invitee_bonus: int) -> None:
        with self.conn() as c:
            c.execute(
                "UPDATE devices SET invited_by=?, bonus_songs=bonus_songs+? WHERE id=? AND invited_by IS NULL",
                (inviter_id, invitee_bonus, device_id),
            )

    def rewarded_invite_count(self, inviter_id: str) -> int:
        with self.conn() as c:
            return c.execute(
                "SELECT COUNT(*) FROM devices WHERE invited_by=? AND invite_rewarded=1", (inviter_id,)
            ).fetchone()[0]

    def reward_inviter(self, invitee_id: str, bonus: int, reward_max: int) -> bool:
        """초대받은 사람의 첫 곡이 완성되면 초대한 사람에게 곡을 더 줍니다. 상한을 넘으면 주지 않습니다."""
        with self.conn() as c:
            invitee = c.execute("SELECT * FROM devices WHERE id=?", (invitee_id,)).fetchone()
            if not invitee or not invitee["invited_by"] or invitee["invite_rewarded"]:
                return False
            inviter_id = invitee["invited_by"]
            count = c.execute(
                "SELECT COUNT(*) FROM devices WHERE invited_by=? AND invite_rewarded=1", (inviter_id,)
            ).fetchone()[0]
            c.execute("UPDATE devices SET invite_rewarded=1 WHERE id=?", (invitee_id,))
            if count >= reward_max:
                return False
            c.execute("UPDATE devices SET bonus_songs=bonus_songs+? WHERE id=?", (bonus, inviter_id))
            return True

    # ---------------------------------------------------------------- songs
    def used_songs(self, device_id: str) -> int:
        """실패한 곡은 세지 않습니다(실패하면 횟수를 돌려줌)."""
        with self.conn() as c:
            return c.execute(
                "SELECT COUNT(*) FROM songs WHERE device_id=? AND status != 'failed'", (device_id,)
            ).fetchone()[0]

    def done_songs(self, device_id: str) -> int:
        with self.conn() as c:
            return c.execute(
                "SELECT COUNT(*) FROM songs WHERE device_id=? AND status='done'", (device_id,)
            ).fetchone()[0]

    def pending_count(self) -> int:
        with self.conn() as c:
            return c.execute("SELECT COUNT(*) FROM songs WHERE status='pending'").fetchone()[0]

    def device_has_pending(self, device_id: str) -> bool:
        with self.conn() as c:
            row = c.execute("SELECT 1 FROM songs WHERE device_id=? AND status='pending' LIMIT 1", (device_id,))
            return row.fetchone() is not None

    def modal_spend_this_month(self, pending_estimate_usd: float) -> float:
        """이번 달 Modal 추정 사용액. 아직 끝나지 않은 곡은 곡당 추정치로 더합니다."""
        month = month_kst()
        with self.conn() as c:
            done = c.execute(
                "SELECT COALESCE(SUM(cost_usd), 0) FROM songs WHERE provider='modal' AND month=? AND status!='pending'",
                (month,),
            ).fetchone()[0]
            pending = c.execute(
                "SELECT COUNT(*) FROM songs WHERE provider='modal' AND month=? AND status='pending'", (month,)
            ).fetchone()[0]
        return float(done) + pending * pending_estimate_usd

    def create_song(self, device_id: str, provider: str, form: dict) -> sqlite3.Row:
        song_id = new_id()
        ts = now()
        with self.conn() as c:
            c.execute(
                """INSERT INTO songs (id, device_id, status, provider, recipient_name, relationship, occasion,
                   style, story, sender_name, gift_message, share_token, month, created_at)
                   VALUES (?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    song_id,
                    device_id,
                    provider,
                    form["recipient_name"],
                    form["relationship"],
                    form["occasion"],
                    form["style"],
                    form["story"],
                    form.get("sender_name", ""),
                    form.get("gift_message", ""),
                    new_share_token(),
                    month_kst(ts),
                    ts,
                ),
            )
            return c.execute("SELECT * FROM songs WHERE id=?", (song_id,)).fetchone()

    def set_call_id(self, song_id: str, call_id: str) -> None:
        with self.conn() as c:
            c.execute("UPDATE songs SET call_id=? WHERE id=?", (call_id, song_id))

    def finish_song(self, song_id: str, **fields) -> None:
        fields.setdefault("finished_at", now())
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.conn() as c:
            c.execute(f"UPDATE songs SET {cols} WHERE id=? AND status='pending'", (*fields.values(), song_id))

    def update_gift(self, song_id: str, device_id: str, sender_name: str, gift_message: str) -> None:
        with self.conn() as c:
            c.execute(
                "UPDATE songs SET sender_name=?, gift_message=? WHERE id=? AND device_id=?",
                (sender_name, gift_message, song_id, device_id),
            )

    def get_song(self, song_id: str) -> sqlite3.Row | None:
        with self.conn() as c:
            return c.execute("SELECT * FROM songs WHERE id=?", (song_id,)).fetchone()

    def song_by_token(self, token: str) -> sqlite3.Row | None:
        with self.conn() as c:
            return c.execute("SELECT * FROM songs WHERE share_token=?", (token,)).fetchone()

    def songs_for_device(self, device_id: str, limit: int = 50) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute(
                "SELECT * FROM songs WHERE device_id=? AND status!='deleted' ORDER BY created_at DESC LIMIT ?",
                (device_id, limit),
            ).fetchall()

    def pending_songs(self, device_id: str | None = None) -> list[sqlite3.Row]:
        with self.conn() as c:
            if device_id:
                return c.execute(
                    "SELECT * FROM songs WHERE status='pending' AND device_id=?", (device_id,)
                ).fetchall()
            return c.execute("SELECT * FROM songs WHERE status='pending'").fetchall()

    def delete_song(self, song_id: str, device_id: str) -> sqlite3.Row | None:
        """이름·사연·가사·오디오를 지우고 기록만 남깁니다. 지워도 사용 횟수는 돌아오지 않습니다."""
        with self.conn() as c:
            row = c.execute("SELECT * FROM songs WHERE id=? AND device_id=?", (song_id, device_id)).fetchone()
            if not row or row["status"] == "pending":
                return None
            status = "failed" if row["status"] == "failed" else "deleted"
            c.execute(
                """UPDATE songs SET status=?, recipient_name='', story='', sender_name='', gift_message='',
                   title=NULL, lyrics=NULL, caption=NULL, audio_file=NULL WHERE id=?""",
                (status, song_id),
            )
            return row
