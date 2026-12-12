import { useCallback, useEffect, useRef, useState } from "react";

import { api, ApiError, Gift, Me, Song, SongForm } from "./api";
import { shareText, tossLink } from "./share";

type Screen =
  | { name: "home" }
  | { name: "create" }
  | { name: "waiting"; songId: string }
  | { name: "song"; songId: string }
  | { name: "gift"; token: string };

const OCCASIONS: [string, string][] = [
  ["birthday", "생일"],
  ["anniversary", "기념일"],
  ["thanks", "감사"],
  ["cheer", "응원"],
  ["graduation", "졸업·입학"],
  ["parents", "부모님께"],
  ["other", "그 밖의 날"],
];
const STYLES: [string, string][] = [
  ["acoustic", "어쿠스틱"],
  ["ballad", "발라드"],
  ["pop", "신나는 팝"],
  ["rnb", "R&B"],
  ["trot", "트로트"],
  ["kids", "동요"],
];
const RELATIONSHIPS = ["친구", "연인", "엄마", "아빠", "동생", "언니·누나", "형·오빠", "선생님", "동료"];

const params = new URLSearchParams(window.location.search);

export default function App() {
  const initialGift = params.get("gift");
  const [screen, setScreen] = useState<Screen>(initialGift ? { name: "gift", token: initialGift } : { name: "home" });
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState("");

  const refreshMe = useCallback(async () => {
    try {
      setMe(await api.me());
      setError("");
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "서버에 연결하지 못했어요.");
    }
  }, []);

  useEffect(() => {
    refreshMe();
  }, [refreshMe]);

  return (
    <main className="page">
      {error && <p className="error">{error}</p>}
      {screen.name === "home" && <Home me={me} onMe={setMe} go={setScreen} />}
      {screen.name === "create" && (
        <Create
          me={me}
          go={setScreen}
          onCreated={(song, nextMe) => {
            setMe(nextMe);
            setScreen({ name: "waiting", songId: song.id });
          }}
        />
      )}
      {screen.name === "waiting" && (
        <Waiting songId={screen.songId} durationS={me?.song_duration_s ?? 120} go={setScreen} onDone={refreshMe} />
      )}
      {screen.name === "song" && <SongView songId={screen.songId} go={setScreen} />}
      {screen.name === "gift" && <GiftView token={screen.token} go={setScreen} />}
    </main>
  );
}

// ------------------------------------------------------------------ 홈

function Home({ me, onMe, go }: { me: Me | null; onMe: (m: Me) => void; go: (s: Screen) => void }) {
  const [songs, setSongs] = useState<Song[]>([]);
  const [code, setCode] = useState(params.get("invite") ?? "");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    api.songs().then((r) => setSongs(r.songs)).catch(() => undefined);
  }, []);

  const redeem = async () => {
    try {
      onMe(await api.redeem(code.trim()));
      setNotice("초대 코드를 등록했어요.");
      setCode("");
    } catch (e) {
      setNotice(e instanceof ApiError ? e.message : "다시 시도해 주세요.");
    }
  };

  const invite = async () => {
    if (!me) return;
    const link = await tossLink(`invite=${me.invite_code}`);
    const text = `소중한 사람에게 AI 노래를 선물해 보세요. 초대 코드: ${me.invite_code}${link ? `\n${link}` : ""}`;
    setNotice(await shareText(text));
  };

  const canRedeem = me && !me.invited && me.used === 0;

  return (
    <>
      <section className="hero">
        <h1>소중한 사람에게
          <br />
          세상에 하나뿐인 노래를</h1>
        <p className="muted">이름과 사연을 적으면 AI가 가사를 쓰고 노래를 불러 드려요. 무료예요.</p>
      </section>

      <section className="card">
        <p className="big">
          {me ? (
            <>
              무료로 <b>{me.remaining}곡</b> 더 만들 수 있어요
            </>
          ) : (
            "불러오는 중…"
          )}
        </p>
        <button className="primary" disabled={!me || me.remaining <= 0} onClick={() => go({ name: "create" })}>
          노래 만들기
        </button>
      </section>

      {songs.length > 0 && (
        <section className="card">
          <h2>내가 만든 노래</h2>
          <ul className="list">
            {songs.map((s) => (
              <li key={s.id}>
                <button
                  className="row"
                  onClick={() => go(s.status === "pending" ? { name: "waiting", songId: s.id } : { name: "song", songId: s.id })}
                >
                  <span>{s.title ?? `${s.recipient_name}님에게`}</span>
                  <span className="muted">
                    {s.status === "pending" ? "만드는 중" : s.status === "failed" ? "실패" : "듣기"}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {me && (
        <section className="card">
          <h2>친구 초대하고 더 만들기</h2>
          <p className="muted">
            초대받은 친구가 첫 노래를 만들면 {me.invite_bonus_songs}곡을 더 드려요 (최대 {me.invite_reward_max}명,
            지금까지 {me.rewarded_invites}명).
          </p>
          <p className="code">{me.invite_code}</p>
          <button className="secondary" onClick={invite}>
            초대 코드 보내기
          </button>
          {canRedeem && (
            <div className="redeem">
              <input placeholder="받은 초대 코드" value={code} maxLength={12} onChange={(e) => setCode(e.target.value)} />
              <button className="secondary" disabled={code.trim().length < 4} onClick={redeem}>
                등록
              </button>
            </div>
          )}
          {notice && <p className="notice">{notice}</p>}
        </section>
      )}
    </>
  );
}

// -------------------------------------------------------------- 만들기

function Create({ me, go, onCreated }: { me: Me | null; go: (s: Screen) => void; onCreated: (s: Song, m: Me) => void }) {
  const [form, setForm] = useState<SongForm>({
    recipient_name: "",
    relationship: "친구",
    occasion: "birthday",
    style: "acoustic",
    vocal: "female",
    story: "",
    sender_name: "",
    gift_message: "",
    consent: false,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const set = <K extends keyof SongForm>(key: K, value: SongForm[K]) => setForm((f) => ({ ...f, [key]: value }));

  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      const { song, me: nextMe } = await api.createSong(form);
      onCreated(song, nextMe);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "다시 시도해 주세요.");
      setBusy(false);
    }
  };

  const ready = form.recipient_name.trim() && form.consent && !busy && (me?.remaining ?? 0) > 0;

  return (
    <section className="card form">
      <h2>누구에게 보낼까요?</h2>
      <label>
        받는 사람 이름
        <input value={form.recipient_name} maxLength={20} placeholder="예: 서연" onChange={(e) => set("recipient_name", e.target.value)} />
      </label>
      <label>
        관계
        <select value={form.relationship} onChange={(e) => set("relationship", e.target.value)}>
          {RELATIONSHIPS.map((r) => (
            <option key={r}>{r}</option>
          ))}
        </select>
      </label>
      <label>
        어떤 날인가요
        <Chips options={OCCASIONS} value={form.occasion} onChange={(v) => set("occasion", v)} />
      </label>
      <label>
        분위기
        <Chips options={STYLES} value={form.style} onChange={(v) => set("style", v)} />
      </label>
      <label>
        목소리
        <Chips
          options={[
            ["female", "여성"],
            ["male", "남성"],
          ]}
          value={form.vocal}
          onChange={(v) => set("vocal", v as "female" | "male")}
        />
      </label>
      <label>
        사연 (가사에 넣을 추억이나 하고 싶은 말)
        <textarea
          value={form.story}
          maxLength={300}
          rows={4}
          placeholder="예: 대학 동기. 시험 기간마다 같이 밤새 공부했고, 요즘 취업 준비로 지쳐 있어요."
          onChange={(e) => set("story", e.target.value)}
        />
        <span className="count">{form.story.length}/300</span>
      </label>
      <label>
        보내는 사람 (선택)
        <input value={form.sender_name} maxLength={20} placeholder="예: 민준" onChange={(e) => set("sender_name", e.target.value)} />
      </label>
      <label className="consent">
        <input type="checkbox" checked={form.consent} onChange={(e) => set("consent", e.target.checked)} />
        <span>입력한 이름과 사연은 가사를 쓰기 위해 해외 AI 서비스로 전송돼요. 동의합니다.</span>
      </label>
      {error && <p className="error">{error}</p>}
      <button className="primary" disabled={!ready} onClick={submit}>
        {busy ? "보내는 중…" : `노래 만들기 (남은 ${me?.remaining ?? 0}곡)`}
      </button>
      <button className="text" onClick={() => go({ name: "home" })}>
        취소
      </button>
    </section>
  );
}

function Chips({ options, value, onChange }: { options: [string, string][]; value: string; onChange: (v: string) => void }) {
  return (
    <div className="chips">
      {options.map(([key, label]) => (
        <button type="button" key={key} className={key === value ? "chip on" : "chip"} onClick={() => onChange(key)}>
          {label}
        </button>
      ))}
    </div>
  );
}

// -------------------------------------------------------------- 기다리기

function Waiting({ songId, durationS, go, onDone }: { songId: string; durationS: number; go: (s: Screen) => void; onDone: () => void }) {
  const [elapsed, setElapsed] = useState(0);
  const [failed, setFailed] = useState("");
  const started = useRef(Date.now());

  useEffect(() => {
    const tick = setInterval(() => setElapsed((Date.now() - started.current) / 1000), 500);
    let stop = false;
    const poll = async () => {
      while (!stop) {
        try {
          const song = await api.song(songId);
          if (song.status === "done") {
            onDone();
            go({ name: "song", songId });
            return;
          }
          if (song.status === "failed") {
            setFailed(song.error ?? "노래를 만들지 못했어요.");
            onDone();
            return;
          }
        } catch {
          // 잠깐 끊겨도 계속 물어봄
        }
        await new Promise((r) => setTimeout(r, 3000));
      }
    };
    poll();
    return () => {
      stop = true;
      clearInterval(tick);
    };
  }, [songId, go, onDone]);

  // 첫 곡은 GPU가 켜지는 데 1분쯤 더 걸려서 90초를 기준으로 천천히 채움
  const expected = 60 + durationS / 4;
  const progress = Math.min(95, (elapsed / expected) * 90);
  const step = elapsed < 8 ? "가사를 쓰고 있어요" : elapsed < expected * 0.7 ? "노래를 부르고 있어요" : "마무리하고 있어요";

  if (failed) {
    return (
      <section className="card">
        <h2>{failed}</h2>
        <button className="primary" onClick={() => go({ name: "home" })}>
          처음으로
        </button>
      </section>
    );
  }
  return (
    <section className="card center">
      <h2>{step}</h2>
      <div className="bar">
        <div style={{ width: `${progress}%` }} />
      </div>
      <p className="muted">보통 1~2분 걸려요. 앱을 닫아도 노래는 계속 만들어져요.</p>
    </section>
  );
}

// -------------------------------------------------------------- 내 노래

function SongView({ songId, go }: { songId: string; go: (s: Screen) => void }) {
  const [song, setSong] = useState<Song | null>(null);
  const [sender, setSender] = useState("");
  const [message, setMessage] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    api.song(songId).then((s) => {
      setSong(s);
      setSender(s.sender_name);
      setMessage(s.gift_message);
    });
  }, [songId]);

  if (!song) return <p className="muted">불러오는 중…</p>;
  if (song.status !== "done") {
    return (
      <section className="card">
        <h2>{song.error ?? "아직 만드는 중이에요."}</h2>
        <button className="primary" onClick={() => go({ name: "home" })}>
          처음으로
        </button>
      </section>
    );
  }

  const gift = async () => {
    const saved = await api.updateGift(song.id, sender.trim(), message.trim());
    setSong(saved);
    const from = saved.sender_name ? `${saved.sender_name}님이` : "누군가";
    setNotice(await shareText(`${from} ${saved.recipient_name}님에게 노래를 선물했어요 🎵\n${saved.gift_url}`));
  };

  const remove = async () => {
    if (!window.confirm("이 노래를 지울까요? 지워도 만들 수 있는 곡 수는 돌아오지 않아요.")) return;
    await api.deleteSong(song.id);
    go({ name: "home" });
  };

  return (
    <>
      <section className="card">
        <p className="muted">{song.recipient_name}님에게</p>
        <h1>{song.title}</h1>
        <audio controls src={song.audio_url ?? undefined} preload="metadata" />
        <details>
          <summary>가사 보기</summary>
          <p className="lyrics">{song.lyrics}</p>
        </details>
      </section>
      <section className="card form">
        <h2>선물하기</h2>
        <label>
          보내는 사람
          <input value={sender} maxLength={20} onChange={(e) => setSender(e.target.value)} />
        </label>
        <label>
          함께 보낼 말 (선택)
          <textarea value={message} maxLength={200} rows={3} onChange={(e) => setMessage(e.target.value)} />
        </label>
        <button className="primary" onClick={gift}>
          선물 링크 보내기
        </button>
        {notice && <p className="notice">{notice}</p>}
        <p className="muted small">받는 사람은 토스 앱이 없어도 링크로 바로 들을 수 있어요.</p>
      </section>
      <button className="text" onClick={() => go({ name: "home" })}>
        처음으로
      </button>
      <button className="text danger" onClick={remove}>
        노래 지우기
      </button>
    </>
  );
}

// ------------------------------------------------------------ 받은 선물

function GiftView({ token, go }: { token: string; go: (s: Screen) => void }) {
  const [gift, setGift] = useState<Gift | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api.gift(token).then(setGift).catch((e) => setError(e instanceof ApiError ? e.message : "노래를 찾을 수 없어요."));
  }, [token]);

  if (error) return <p className="error">{error}</p>;
  if (!gift) return <p className="muted">불러오는 중…</p>;
  return (
    <>
      <section className="card">
        <p className="accent">
          {gift.sender_name || "누군가"}님이 {gift.recipient_name}님에게 보낸 노래
        </p>
        <h1>{gift.title}</h1>
        {gift.gift_message && <blockquote>{gift.gift_message}</blockquote>}
        <audio controls src={gift.audio_url} preload="metadata" />
        <details>
          <summary>가사 보기</summary>
          <p className="lyrics">{gift.lyrics}</p>
        </details>
      </section>
      <button className="primary" onClick={() => go({ name: "home" })}>
        나도 노래 선물하기
      </button>
    </>
  );
}
