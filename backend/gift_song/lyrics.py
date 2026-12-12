"""가사 만들기.

기본은 Modal Model APIs의 공유 엔드포인트 Qwen/Qwen4-35B-A3B(가장 싼 모델, OpenAI 호환, 프록시 토큰 인증).
DeepSeek, Qwen(DashScope 국제판), GLM 같은 다른 OpenAI 호환 API로도
LYRICS_BASE_URL / LYRICS_API_KEY / LYRICS_MODEL 만 바꿔 끼울 수 있습니다.
키가 없거나 호출이 실패하면 템플릿 가사로 대신해서, 음악 생성 테스트는 키 없이도 됩니다.
"""

from __future__ import annotations

import json
import re

import httpx

from .config import Settings

# 화면에서 고르는 장르 -> ACE-Step caption(영어 태그). samples.json에서 들어 본 표현을 바탕으로 했습니다.
STYLES = {
    "acoustic": ("어쿠스틱", "warm acoustic pop, fingerpicked acoustic guitar, soft piano, light hand claps, gentle {vocal} vocal, cozy and heartfelt", 96),
    "ballad": ("발라드", "emotional Korean ballad, piano, lush strings, tender {vocal} vocal, slow and sincere", 72),
    "pop": ("신나는 팝", "upbeat bright K-pop, catchy synths, driving drums, hand claps, energetic {vocal} vocal, fun and celebratory", 124),
    "rnb": ("R&B", "smooth R&B love song, electric piano, warm bass, soft drums, tender {vocal} vocal, romantic late-night mood", 76),
    "trot": ("트로트", "cheerful Korean trot, brass section, accordion, bouncy two-step rhythm, bright powerful {vocal} vocal, festive family party", 118),
    "kids": ("동요", "playful children's song, ukulele, glockenspiel, simple catchy melody, cheerful {vocal} vocal", 110),
}
VOCALS = {"female": "female", "male": "male"}

OCCASIONS = {
    "birthday": "생일",
    "anniversary": "기념일",
    "thanks": "감사",
    "cheer": "응원",
    "graduation": "졸업·입학",
    "parents": "부모님께",
    "other": "그 밖의 날",
}

SYSTEM_PROMPT = """너는 한국어 맞춤 선물 노래 작사가다.
받는 사람의 이름, 관계, 상황, 사연을 바탕으로 2분 안팎의 노래 가사를 쓴다.

규칙:
- 구조는 [Verse 1], [Chorus], [Verse 2], [Chorus], [Outro] 순서. 각 줄은 짧게(한 줄 6~14자 정도), 한 섹션 4줄, [Outro]는 2줄.
- 받는 사람의 이름을 후렴이나 아웃트로에 1~2번 자연스럽게 넣는다. 부르기 쉬운 받침 적은 표현을 고른다.
- 사연의 구체적인 기억을 1~2개 가사에 녹인다. 사연에 없는 사실을 지어내지 않는다.
- 욕설, 혐오, 성적인 표현, 실존 가수나 노래 가사 베끼기는 하지 않는다. 사연이 그런 내용을 요구하면 따뜻하고 무난한 가사로 바꾼다.
- 영어 단어, 이모지, 괄호 설명, 코러스 지시어(예: (예~))는 넣지 않는다.

출력은 JSON 객체 하나만: {"title": "노래 제목(15자 이내)", "lyrics": "섹션 태그를 포함한 가사 전체(줄바꿈은 \\n)"}"""


def _user_prompt(form: dict) -> str:
    style_label = STYLES.get(form["style"], STYLES["acoustic"])[0]
    occasion = OCCASIONS.get(form["occasion"], form["occasion"])
    lines = [
        f"받는 사람 이름: {form['recipient_name']}",
        f"관계: {form['relationship']}",
        f"상황: {occasion}",
        f"장르: {style_label}",
        f"사연: {form['story'] or '(없음)'}",
    ]
    if form.get("sender_name"):
        lines.append(f"보내는 사람: {form['sender_name']}")
    return "\n".join(lines)


def caption_for(form: dict) -> tuple[str, int]:
    _, caption, bpm = STYLES.get(form["style"], STYLES["acoustic"])
    vocal = VOCALS.get(form.get("vocal", "female"), "female")
    occasion_en = {
        "birthday": "birthday song",
        "anniversary": "anniversary love song",
        "thanks": "song of gratitude",
        "cheer": "encouraging song",
        "graduation": "graduation song",
        "parents": "song for parents",
    }.get(form["occasion"], "gift song")
    return f"{caption.format(vocal=vocal)}, {occasion_en}", bpm


def template_lyrics(form: dict) -> dict:
    name = form["recipient_name"]
    lyrics = f"""[Verse 1]
오늘 아침 하늘이 유난히 맑아
너에게 하고 싶은 말이 있어
늘 곁에 있어 줘서 고마워
이 노래에 마음을 담아 볼게

[Chorus]
{name} 너를 위한 노래야
네가 웃으면 나도 웃게 돼
오늘 같은 날 모두 모여서
이 순간을 함께 노래해

[Verse 2]
힘들었던 날도 잘 견뎌 왔지
그 모든 걸음이 참 대견해
오늘만큼은 걱정 내려놓고
마음껏 웃어도 괜찮아

[Chorus]
{name} 너를 위한 노래야
네가 웃으면 나도 웃게 돼
오늘 같은 날 모두 모여서
이 순간을 함께 노래해

[Outro]
고마워 {name}
언제나 네 편이 될게"""
    return {"title": f"{name}에게", "lyrics": lyrics, "source": "template"}


def _parse(text: str | None) -> dict:
    # 생각 모드가 켜진 채로 오면 <think>…</think>가 본문에 섞일 수 있어 지움 (reasoning_content 필드는 읽지 않음)
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    match = re.search(r"\{.*\}", text, re.S)
    data = json.loads(match.group(0) if match else text)
    title = str(data.get("title", "")).strip()[:30]
    lyrics = str(data.get("lyrics", "")).strip()
    if "[Chorus]" not in lyrics or len(lyrics) < 40:
        raise ValueError("가사 형식이 맞지 않습니다")
    return {"title": title or "선물 노래", "lyrics": lyrics[:3000]}


def write_lyrics(form: dict, settings: Settings, timeout: float = 60.0) -> dict:
    """{"title", "lyrics", "source": "llm"|"template", "error"?} 를 돌려줍니다."""
    bearer = settings.lyrics_bearer()
    if not bearer or not settings.lyrics_base_url:
        return template_lyrics(form)
    url = settings.lyrics_base_url.rstrip("/")
    url = url if url.endswith("/chat/completions") else f"{url}/chat/completions"
    body = {
        "model": settings.lyrics_model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _user_prompt(form)},
        ],
        "temperature": 0.9,
        "max_tokens": 1200,
        "response_format": {"type": "json_object"},
    }
    if settings.lyrics_disable_thinking:
        # vLLM/SGLang 계열 서버가 Qwen 채팅 템플릿에 넘기는 옵션. 모르는 서버면 400이 나고, 아래에서 빼고 다시 보냄.
        body["chat_template_kwargs"] = {"enable_thinking": False}
    headers = {"Authorization": f"Bearer {bearer}"}
    last_error = ""
    for attempt in range(2):
        try:
            with httpx.Client(timeout=timeout) as client:
                r = client.post(url, json=body, headers=headers)
                for optional in ("chat_template_kwargs", "response_format"):
                    if r.status_code == 400 and optional in body:
                        body.pop(optional)  # 서버가 모르는 옵션이면 빼고 다시
                        r = client.post(url, json=body, headers=headers)
                r.raise_for_status()
                content = r.json()["choices"][0]["message"]["content"]
            return {**_parse(content), "source": "llm"}
        except Exception as error:  # 두 번 실패하면 템플릿으로
            last_error = f"{type(error).__name__}: {error}"[:300]
    result = template_lyrics(form)
    result["error"] = last_error
    return result
