# 선물 노래 모델 비교 테스트 (ACE Music V1 Flash vs ACE-Step 1.5)

같은 가사와 프롬프트로 두 모델이 만든 노래를 듣고, 생성 시간·콜드 스타트·곡당 원가를 나란히 비교하는 Modal 스크립트입니다.

- `gift_song_test.py`: Modal 앱 (가중치 받기, 두 모델 생성, 비용 표)
- `samples.json`: 테스트 곡 5개 (한국어 생일·기념일·부모님 트로트, 영어 생일·기념일). 가사는 새로 썼습니다.

> 이 코드는 아직 한 번도 Modal에서 돌려 보지 않았습니다. 문법 검사와 Modal SDK(1.7.0)에서 앱 정의를 불러오는 것까지만 확인했습니다. 첫 실행에서 이미지 빌드나 모델 로딩이 실패하면 오류 메시지를 그대로 보내 주세요.

## 1. 준비 (처음 한 번)

```bash
pip install modal
modal setup          # 브라우저가 열리고 Modal 계정에 로그인
```

Modal Starter 플랜은 매달 30달러 크레딧이 들어 있어서, 아래 테스트는 그 안에서 끝납니다.

## 2. 가중치 받기 (처음 한 번, GPU 안 씀)

```bash
modal run gift_song_test.py::download
```

- Flash: Hugging Face `ACE-Music/ACE-Music-V1-Flash`에서 `lm/`(BF16), `dit/`, `decoder/`만 받습니다 (약 10.6GB). 쓰지 않는 drafter와 양자화 LM은 받지 않습니다.
- 1.5: 공식 다운로더로 `ACE-Step/Ace-Step1.5` 메인 묶음(turbo DiT, 1.7B LM, VAE, 텍스트 인코더)을 받습니다.
- 둘 다 Modal 볼륨 `ace-gift-song-cache`에 저장되어, 다음부터는 다시 받지 않습니다.
- 한 모델만 받으려면 `--models flash` 또는 `--models v15`.
- 이미지 빌드(torch, vLLM 설치)가 처음에 10~20분쯤 걸릴 수 있습니다. 두 번째부터는 캐시됩니다.

## 3. 비교 실행

```bash
# 두 모델 동시에, L40S, 5곡 전부
modal run gift_song_test.py::main

# 한 모델만, 또는 GPU 바꾸기
modal run gift_song_test.py::main --models flash
modal run gift_song_test.py::main --models v15 --gpu A100-80GB

# 곡 골라서 (쉼표로 구분)
modal run gift_song_test.py::main --only ko_birthday_acoustic,en_birthday_indiepop
```

GPU 값: `L4`, `A10`, `L40S`, `A100-40GB`, `A100-80GB`, `RTX-PRO-6000`, `H100` (가격표가 들어 있는 것만 받습니다. `RTX-PRO-6000`은 Modal 쪽 이름 표기를 확인하지 못했습니다).

## 4. 결과 보기

- 로컬: `./ace_outputs/<run_id>/` 에 `flash_<곡id>.mp3`, `v15_<곡id>.mp3`, `metrics.json`
- 볼륨의 원본 wav: `modal volume get ace-gift-song-cache outputs/<run_id> ./ace_outputs_wav`
- 터미널에 모델별 표가 나옵니다.

| 열 | 뜻 |
|---|---|
| 생성(s) | 모델이 올라간 상태에서 한 곡 만드는 데 걸린 시간 |
| 길이(s) | 만들어진 노래 길이 |
| 첫소리(s) | Flash만: 첫 오디오가 나오기까지 (스트리밍 재생 시 체감 대기) |
| 배속 | 노래 길이 ÷ 생성 시간 |
| 웜 원/곡 | 컨테이너가 이미 떠 있을 때 곡당 원가 |
| 단독 원/곡 | 손님이 한 명뿐이라 컨테이너를 새로 띄우고, 한 곡 만들고, 10초 대기 후 꺼질 때 |

원가 계산: L40S $0.000553/초 + CPU 4코어·메모리 32GiB $0.000123/초, 1달러 = 1,400원. GPU만의 값도 따로 나옵니다.

## 5. 들을 때 확인할 것

1. 한국어 발음: 받침, 이름(서연, 민준, 엄마)이 또렷한지
2. 가사 순서: 빠지거나 반복되는 줄 없이 가사대로 부르는지
3. 장르: 어쿠스틱, R&B, 트로트, 인디팝, 소울이 프롬프트대로인지
4. 끝맺음: 120초 안에서 노래가 자연스럽게 끝나는지
5. 같은 곡의 Flash와 1.5를 번갈아 들어 보고, 돈 내고 선물할 만한 쪽이 있는지

곡을 바꾸려면 `samples.json`에 같은 형식으로 추가하세요. caption은 영어로, lyrics는 부를 언어로 씁니다. Flash는 가사를 직접 써 주는 기능이 없어서, 서비스에서는 가사를 다른 LLM으로 만들어 넣어야 합니다.

## 6. 예상 비용 (측정 전 추정)

| 항목 | 추정 |
|---|---|
| 가중치 받기 (CPU) | 수십 원 |
| Flash 5곡 실행 (로딩 ~2분 + 곡당 ~1분) | 약 400원 |
| 1.5 5곡 실행 (로딩 ~1.5분 + 곡당 ~20초) | 약 200원 |
| 웜 곡당 원가 (120초 노래) | Flash 약 60원, 1.5 약 20원 |

두 모델을 함께 10번 돌려도 약 6,000원(4~5달러)으로 30달러 크레딧 안입니다. Flash의 L40S 속도는 공식 수치(RTX 5090에서 3분 40초 곡을 55초)를 바탕으로 짐작한 값이라, 실제 표의 숫자로 다시 보시면 됩니다.

## 7. 라이선스 (출시 전 꼭 확인)

- **ACE Music V1 Flash**: 코드는 Apache-2.0, 가중치는 "ACE Music v1 Flash Community License". 4.3조에 따라 "사용자가 준 프롬프트나 가사로 음악을 만드는 것이 주목적인 서비스"는 매출과 상관없이 별도 서면 계약이 필요합니다. 맞춤 선물 노래 서비스가 여기에 해당할 가능성이 높습니다. 테스트는 괜찮습니다. 쓰게 되면 "ACE Music" 표기와 acemusic.ai 링크(3조), 실존 가수 목소리·이름 흉내 금지(5.1조)도 지켜야 합니다.
- **ACE-Step 1.5**: 코드는 MIT. Hugging Face 가중치 저장소에는 별도 LICENSE 파일이 없다는 논의가 있어서, 출시 전에 가중치 라이선스를 한 번 더 확인하는 게 좋습니다.

## 8. 실패할 수 있는 곳

- Flash 이미지: 저장소 잠금 파일대로 PyPI의 torch 2.14와 vLLM 0.34를 설치합니다. Modal GPU 드라이버가 이 torch의 CUDA 버전보다 오래되면 로딩에서 CUDA 오류가 날 수 있습니다.
- 1.5 이미지: Python 3.11과 PyTorch 인덱스의 torch 2.10.0+cu128, 미리 빌드된 flash-attn 휠을 씁니다.
- 한 곡이 실패하면 표에 "실패"와 오류가 나오고 나머지 곡은 계속 만듭니다.
- 메모리 스냅샷은 넣지 않았습니다. Flash는 모델을 별도 프로세스로 띄우는 구조라 Modal GPU 스냅샷(실험 기능, `modal deploy` 필요)과 맞지 않을 가능성이 커서, 콜드 스타트는 기본 방식으로 잽니다.
