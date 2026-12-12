# 선물 노래 (토스 미니앱 MVP)

이름, 관계, 사연을 넣으면 그 사람을 위한 2분짜리 노래를 만들어 주고, 링크로 선물할 수 있는 토스 미니앱입니다.
비영리 무료 서비스로 시작합니다. 광고와 결제는 없습니다.

- 한 기기에 3곡까지 무료. 초대 코드로 친구를 데려오면 몇 곡을 더 받습니다.
- 곡을 "선물하기"로 보내면 받는 사람이 토스 앱 없이도 웹 링크에서 바로 듣습니다.
- 사용자 구분은 토스가 주는 기기 ID만 씁니다. 토스 로그인은 사업자 등록이 필요해서 쓰지 않습니다.

> 모델 비교 테스트(ACE Music V1 Flash vs ACE-Step 1.5) 안내는 [COMPARISON_TEST.md](COMPARISON_TEST.md)로 옮겼습니다. `gift_song_test.py`와 `samples.json`은 바꾸지 않았습니다.

## 구조

```
토스 미니앱 (miniapp/, React + @apps-in-toss/web-framework)
   │  X-Device-Id 헤더로 기기 구분
   ▼
web (Modal CPU, FastAPI)  ── SQLite·오디오 파일은 Modal 볼륨 gift-song-data에 저장
   │  곡 요청을 작업으로 넘김
   ▼
produce_song (Modal CPU)
   ├─ 가사: Modal Model APIs의 Qwen4 35B A3B (OpenAI 호환, 교체 가능)
   └─ 곡: MusicModel (Modal L40S, ACE-Step 1.5 turbo)
          이번 달 Modal 사용액이 예산에 닿으면 → 외부 ACE-Step API (deAPI 또는 fal) 또는 "다음 달에" 안내
```

| 폴더 | 내용 |
|---|---|
| `backend/gift_song/` | 설정, DB, 가사, 외부 음악 API, 곡 만들기 흐름, FastAPI |
| `backend/modal_app.py` | Modal 앱 (GPU 곡 생성, 웹 API, 테스트 명령) |
| `backend/local_server.py` | GPU 없이 내 컴퓨터에서 흐름을 시험하는 서버 |
| `backend/tests/` | 한도·초대·선물·예산·가사 재시도 테스트 |
| `miniapp/` | 토스 미니앱 화면 |

### 왜 이렇게 골랐나

- **곡 생성 GPU는 L40S**: 12/12 비교 테스트를 L40S에서 돌려 품질과 속도를 확인했습니다. 120초 곡 생성 8.5초, 모델 로딩 47.5초(컨테이너 준비 약 57초). 곡당 원가는 컨테이너가 떠 있으면 약 7~10원, 혼자 새로 띄우면 약 71~74원입니다. CPU 4코어·메모리 32GB도 테스트와 같습니다. 바꾸려면 `GIFT_SONG_GPU` 환경변수를 쓰세요.
- **가사 LLM은 Modal Model APIs의 `Qwen/Qwen4-35B-A3B`**: Modal이 토큰 단위로 파는 공유 엔드포인트 가운데 가장 쌉니다. 100만 토큰당 입력 $0.06, 출력 $0.36 (modal.com/pricing, 2026-12-12 확인). 다음으로 싼 GLM 5.3 Flash는 $0.15/$0.50, DeepSeek V4.1 Flash는 $0.30/$1.20입니다. 가사 한 곡에 입력 약 700, 출력 약 600토큰을 잡으면 **약 0.4원**입니다. 자체 GPU에 LLM을 띄우는 것보다 이 사용량에서는 훨씬 쌉니다.
  - **주의**: Modal 요금제에 들어 있는 무료 크레딧 $30은 Model APIs 사용료에 쓸 수 없어서 따로 청구됩니다. 1,000곡이면 약 400원 수준입니다.
  - 생각(추론) 모드는 끄고 보냅니다(`LYRICS_DISABLE_THINKING=1`). 서버가 그 옵션을 모르면 자동으로 빼고 다시 보냅니다.
  - OpenAI 호환이라 DeepSeek, Qwen(DashScope), GLM 공식 API로 `.env`만 바꿔 갈아탈 수 있습니다.

## 1. 바로 시험하기 (배포 없이, 곡 1~2개)

12/12 테스트 때 받은 가중치(볼륨 `ace-gift-song-cache`)를 그대로 씁니다. 테스트를 돌렸던 컴퓨터에서 그 Modal 프로필로 실행하세요.

```bash
cd backend
pip install -r requirements-local.txt
cp .env.example .env            # DEVICE_HASH_SALT만 채워도 됨. 가사 설정이 비어 있으면 템플릿 가사로 만듭니다.

# 가중치가 볼륨에 없을 때만 (GPU 안 씀)
MODAL_PROFILE=gdkds12 modal run modal_app.py::download

# 곡 2개 만들어 ./outputs/ 에 저장 (두 번째 곡은 웜 상태 원가가 보입니다)
MODAL_PROFILE=gdkds12 modal run modal_app.py::smoke --count 2

# 내용 바꿔 보기
MODAL_PROFILE=gdkds12 modal run modal_app.py::smoke --name 민준 --relationship 아빠 --occasion parents --style trot --vocal male --story "올해 환갑, 주말마다 등산"
```

`modal run` 할 때 `backend/.env`가 Modal Secret으로 올라갑니다. 키를 코드나 커밋에 넣지 마세요.
예상 비용: 곡 2개에 약 100원 안쪽 (L40S 새 컨테이너 1번 + 웜 1곡, 무료 크레딧에서 차감).

### 가사 LLM 켜기 (Modal Model APIs)

```bash
MODAL_PROFILE=gdkds12 modal endpoint create --shared --model Qwen/Qwen4-35B-A3B
MODAL_PROFILE=gdkds12 modal workspace proxy-tokens create
```

1. Modal 대시보드에서 엔드포인트 주소를 복사해 뒤에 `/v1`을 붙여 `.env`의 `LYRICS_BASE_URL`에 넣습니다.
2. 프록시 토큰의 ID(`wk-…`)와 SECRET(`ws-…`)을 `MODAL_PROXY_TOKEN_ID`, `MODAL_PROXY_TOKEN_SECRET`에 넣습니다.
3. `smoke`를 다시 돌리면 곡 제목 옆에 `(llm)`이 나옵니다. 실패하면 `(template)`과 오류가 함께 나옵니다.

## 2. 내 컴퓨터에서 화면까지 시험하기 (GPU 없이)

```bash
# 터미널 1: 가짜 8초 멜로디로 API 띄우기
cd backend
FORCE_PROVIDER=mock uvicorn local_server:app --reload --port 8000

# 터미널 2: 미니앱 화면
cd miniapp
npm install
cp .env.example .env            # VITE_API_BASE=http://localhost:8000
npm run dev                     # 브라우저에서 http://localhost:5173
```

브라우저에서는 토스 SDK가 없어서 기기 ID는 브라우저 저장소의 임의 값, 공유는 클립보드 복사로 대신합니다.

## 3. Modal에 API 배포하기

```bash
cd backend
MODAL_PROFILE=gdkds12 modal serve modal_app.py      # 임시 주소로 띄우기 (Ctrl+C로 끔)
MODAL_PROFILE=gdkds12 modal deploy modal_app.py     # 고정 주소로 배포
```

- 주소는 `https://<워크스페이스>--gift-song-mvp-web.modal.run` 꼴입니다. `.env`의 `PUBLIC_BASE_URL`에 넣고 한 번 더 `modal deploy` 하면 선물 링크가 그 주소로 만들어집니다.
- 웹 API는 CPU 컨테이너라 요청이 없으면 꺼지고, 비용은 크지 않습니다. GPU는 곡을 만들 때만 켜지고, 곡이 끝나고 10초 뒤 꺼집니다(`GIFT_SONG_SCALEDOWN_S`).
- Modal 대시보드의 워크스페이스 설정에서 월 사용 한도(spending limit)를 걸어 두는 것을 권합니다. 앱 안의 예산 계산은 추정치라서 이중 안전장치가 됩니다.

## 4. 토스 미니앱 올리기

1. 앱인토스 콘솔에서 미니앱을 등록합니다. 앱 이름은 `miniapp/apps-in-toss.config.ts`의 `appName`(지금 `gift-song`)과 `backend/.env`의 `TOSS_APP_NAME`과 같아야 합니다. 이 이름으로 CORS 허용 주소가 정해집니다.
2. `miniapp/.env`의 `VITE_API_BASE`를 배포한 Modal 주소로 바꿉니다.
3. `npm run build` → `gift-song.ait`가 생깁니다. 콘솔에 올리거나 `npm run deploy`(`ait deploy`)를 씁니다.
4. 콘솔 QR로 토스 앱에서 시험한 뒤 검토를 요청합니다. 검토 요청은 직접 하셔야 합니다(보통 영업일 2~3일).

검토 전에 볼 것:
- 화면은 토스 디자인과 비슷하게 직접 만든 CSS입니다. 검토에서 TDS(토스 디자인 시스템) 사용을 요구하면 `@toss/tds-mobile`로 바꿔야 할 수 있습니다.
- 개인정보 처리방침: 이름·사연이 가사 LLM(Modal, 미국)으로 넘어가고, 외부 음악 API를 켜면 그쪽으로도 넘어갑니다. 국외 이전 항목을 넣으세요. 앱의 만들기 화면에는 동의 체크가 이미 들어 있습니다.
- ACE-Step 1.5 가중치 라이선스: 코드는 MIT인데 Hugging Face 가중치 쪽 라이선스 표기를 한 번 더 확인하세요.

## 5. 설정 (`backend/.env`)

| 이름 | 기본값 | 뜻 |
|---|---|---|
| `DEVICE_HASH_SALT` | (꼭 채우기) | 기기 ID를 해시하는 값. 정한 뒤 바꾸면 모든 사용자가 새 사람이 됩니다 |
| `FREE_SONGS_PER_DEVICE` | 3 | 기기당 무료 곡 수 |
| `INVITE_BONUS_SONGS` | 2 | 초대한 사람이 친구 1명당 받는 곡 수 (친구가 첫 곡을 만든 뒤 지급) |
| `INVITE_REWARD_MAX` | 3 | 보상받는 초대 인원 상한 (최대 6곡 추가) |
| `INVITEE_BONUS_SONGS` | 0 | 초대받은 사람이 받는 곡 수 |
| `SONG_DURATION_S` | 120 | 곡 길이(초) |
| `MODAL_MONTHLY_BUDGET_USD` | 25 | 이번 달 Modal 추정 사용액이 이 값에 닿으면 외부 API로 넘김 |
| `MODAL_SONG_ESTIMATE_USD` | 0.055 | 아직 안 끝난 곡 하나를 예산에서 얼마로 잡을지 (L40S 새 컨테이너 기준) |
| `EXTERNAL_MUSIC_PROVIDER` | none | `none` / `deapi` / `fal`. none이면 예산이 끝났을 때 "다음 달에" 안내 |
| `LYRICS_BASE_URL`, `LYRICS_MODEL` | (빈 값), Qwen/Qwen4-35B-A3B | 가사 LLM |
| `MODAL_PROXY_TOKEN_ID`, `MODAL_PROXY_TOKEN_SECRET` | | Modal Model APIs 인증 |
| `LYRICS_API_KEY` | | 다른 OpenAI 호환 API 키. 채우면 프록시 토큰보다 먼저 씀 |
| `FORCE_PROVIDER` | | 테스트용: `modal` / `deapi` / `fal` / `mock` 고정 |
| `TOSS_APP_NAME`, `PUBLIC_BASE_URL`, `CORS_ORIGINS` | | 미니앱 이름, 선물 링크 주소, 추가 허용 출처 |

곡 생성 GPU 쪽은 `GIFT_SONG_GPU`(L40S), `GIFT_SONG_CPU`(4), `GIFT_SONG_MEMORY_GIB`(32), `GIFT_SONG_SCALEDOWN_S`(10), `GIFT_SONG_MAX_GPUS`(2)로 바꿉니다.

### 예산을 넘었을 때 쓰는 외부 API 비교

| 서비스 | 가격 | 120초 곡 | 비고 |
|---|---|---|---|
| deAPI (ACE-Step 1.5 Turbo) | 분당 약 $0.0009 | 약 2.5원 | dev.to 글 기준, 공식 가격과 요청 형식 미확인 |
| fal.ai `fal-ai/ace-step-1.5` | 초당 $0.0003, 생각 모드는 2배 | 약 50~100원 | 공식 페이지 기준 |

이 둘은 가입과 결제 등록이 필요해서 아직 연결해 보지 않았습니다. 쓰기 전에 한 곡으로 형식과 가격을 확인하세요(`FORCE_PROVIDER=deapi`로 로컬 서버에서 시험 가능).

## 6. 아직 확인하지 못한 것

- Modal에서 한 번도 돌려 보지 않았습니다. 이 코드를 만든 환경에 Modal 로그인이 없어서, 앱 정의를 불러오는 것과 로컬 테스트(6개 통과), 가짜 곡으로 API 흐름, 미니앱 빌드(`.ait` 생성)까지만 확인했습니다. GPU 곡 생성 부분은 12/12에 성공한 `gift_song_test.py`와 같은 이미지·설정을 따랐습니다.
- Modal Model APIs의 Qwen4 35B A3B 호출: 실제 주소, 생각 모드 끄는 옵션(`chat_template_kwargs`)이 먹는지, JSON 모드 지원, 한국어 가사 품질.
- deAPI·fal의 실제 요청 형식과 가격.
- 토스 앱 안에서의 동작: 기기 ID, 공유하기, 오디오 재생.
