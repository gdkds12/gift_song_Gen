"""선물 링크(/g/<token>)로 열리는 듣기 페이지. 토스 앱이 없는 사람도 카카오톡 링크로 바로 듣습니다."""

from __future__ import annotations

from html import escape


def render_gift_page(song, audio_url: str, app_url: str) -> str:
    if song is None or song["status"] != "done" or not song["audio_file"]:
        title, body = "노래를 찾을 수 없어요", "<p class='muted'>링크가 잘못됐거나, 만든 사람이 노래를 지웠어요.</p>"
        return _page(title, body, app_url, description="")
    sender = song["sender_name"] or "누군가"
    title = song["title"] or "선물 노래"
    message = escape(song["gift_message"] or "")
    lyrics = escape(song["lyrics"] or "").replace("\n", "<br>")
    body = f"""
      <p class="from">{escape(sender)}님이 {escape(song['recipient_name'])}님에게 보낸 노래</p>
      <h1>{escape(title)}</h1>
      {f'<blockquote>{message}</blockquote>' if message else ''}
      <audio controls preload="metadata" src="{escape(audio_url)}"></audio>
      <details><summary>가사 보기</summary><div class="lyrics">{lyrics}</div></details>
    """
    return _page(title, body, app_url, description=f"{sender}님이 보낸 선물 노래")


def _page(title: str, body: str, app_url: str, description: str) -> str:
    return f"""<!doctype html>
<html lang="ko"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)}</title>
<meta property="og:title" content="{escape(title)}">
<meta property="og:description" content="{escape(description)}">
<style>
  body{{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Noto Sans KR",sans-serif;
       background:#f2f4f6;color:#191f28}}
  main{{max-width:480px;margin:0 auto;padding:32px 20px 48px}}
  .card{{background:#fff;border-radius:20px;padding:24px}}
  .from{{color:#3182f6;font-weight:600;margin:0 0 8px}}
  h1{{font-size:24px;margin:0 0 16px}}
  blockquote{{margin:0 0 16px;padding:12px 14px;background:#f2f4f6;border-radius:12px;white-space:pre-wrap}}
  audio{{width:100%;margin:8px 0 16px}}
  summary{{cursor:pointer;color:#4e5968}}
  .lyrics{{line-height:1.7;color:#333d4b;margin-top:12px}}
  .muted{{color:#8b95a1}}
  a.cta{{display:block;text-align:center;margin-top:16px;padding:16px;border-radius:14px;background:#3182f6;
        color:#fff;text-decoration:none;font-weight:600}}
</style></head>
<body><main><div class="card">{body}</div>
<a class="cta" href="{escape(app_url)}">나도 노래 선물하기</a>
<p class="muted" style="font-size:12px;text-align:center">AI로 만든 노래예요</p>
</main></body></html>"""
