# Argos 소개 영상

83초(1920×1080, 30fps) v0.2 기능 소개 영상. HTML + GSAP 애니메이션이 원본이고 mp4는 거기서 뽑은 것이다.

| 파일 | 내용 |
| --- | --- |
| `argos-intro.ko.html` / `argos-intro.en.html` | 브라우저에서 바로 재생(재생·일시정지·타임라인 막대). `#p30`을 붙이면 30초에서 멈춘 채로 열린다 |
| `argos-intro.ko.mp4` / `argos-intro.en.mp4` | 렌더링 결과 |
| `capture.mjs` | HTML → mp4 프레임 단위 렌더러 |

장면: 인트로 → 오늘(KPI·앞으로 7일·달력, 할 일을 끝내면 뛰는 Argos 강아지) → 채팅(에이전트 없이 모델 선택기로 모델·추론 수준을 고르고,
기본 채팅이 `도구 2개 실행`으로 할 일을 기록) → 에이전트(다크, PDF 첨부 + @멘션, `render_artifact` 그림) → 칸반과 잡 →
LMS·지식 검색(LearningX 가져오기·공지 요약, `search_knowledge`) → 아침 요약(#today 스레드·메신저) →
연결(캘린더 덧씌움·옵시디언·빠른 입력·승인·폰/Tailscale·에이전트 도구 MCP/스킬 따로) → 아웃트로. 화면 속 데이터는 `docs/design` 캔버스의 데모 데이터를 따르고,
캔버스가 없는 화면(새 오늘 화면 등)은 실제 앱 화면을 옮겼다.

장면 시간은 각 장면 코드의 절대 시각이고, `scene(offset)`이 그 뒤 장면 전체를 민다(지금 채팅·에이전트 +1, 칸반 +2.5, LMS 0,
아침 요약 +1.5, 연결·아웃트로 +22.5). 장면을 늘리면 다음 장면들의 `scene()` 값과 끝 시각(`tl.to({}, …, 60)` + offset,
배경 줄무늬 길이, 컨트롤의 `00:00 / 01:23`)을 같이 고친다.

렌더링은 프레임마다 시각을 옮기고 찍는다. 3D로 기운 창 안에서 숨겨 둔 요소를 바꿔 보이게 하면 Chrome이 그 요소를
다시 그리지 않을 수 있어서(칸반 카드가 사라진 버그), 탐색(`#p43`)으로는 멀쩡해도 mp4 프레임을 꼭 확인한다.

## 다시 렌더링

HTML을 고친 뒤(ffmpeg, Chrome 필요. 기본은 설치된 Google Chrome이고, Playwright가 받은 Chromium/Chrome for Testing은
`CHROME_PATH`로 지정, 예: `~/Library/Caches/ms-playwright/chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing`):

```bash
cd docs/promo
bun --install=force capture.mjs argos-intro.ko.html argos-intro.ko.mp4   # playwright-core는 bun이 자동 설치
bun --install=force capture.mjs argos-intro.en.html argos-intro.en.mp4
```

## 새 소개 영상의 촬영 무대 (`stage/`)

새 영상은 화면을 다시 그리지 않고 실제 앱을 그대로 쓴다. `stage/`가 지어낸 데이터로 앱을 띄워 하루(오늘 → 대화 → 에이전트 브라우저 →
자료 → 모델 → 비공개 → 통제 → 어디서나)를 실제로 조작하고, 영상에 필요한 상태마다 DOM과 화면 그림을 저장한다.

| 파일 | 내용 |
| --- | --- |
| `stage/story.py` | 한국어·영어 데모 데이터와 모델 대본(두 언어를 나란히 적는다) |
| `stage/library.py` | 에이전트가 예약하는 가상의 도서관 사이트(`library.example`). 다른 주소는 열리지 않는다 |
| `stage/server.py` | 임시 폴더·메모리 키·대본 모델로 띄운 진짜 서버. 장면의 시각을 맞추고, 정한 지점에서 실행을 멈춰 세운다 |
| `stage/shoot.mjs` | 앱을 조작하며 `stage/out/<언어>.json`(상태별 DOM, 앱 CSS, 브라우저 화면)과 `stage/out/<언어>/<상태>.png`를 만든다 |
| `stage/page.mjs` | DOM 직렬화와, 저장한 상태를 스크립트 없는 `iframe` 문서로 되돌리는 함수(`standalone`, `scroll`). 영상도 이것을 쓴다 |
| `stage/verify.mjs` | 저장한 상태를 `iframe`으로 그려 실제 화면 그림과 픽셀 단위로 비교한다 |

```bash
cd docs/promo/stage
bun --install=force shoot.mjs ko            # 한 언어 전체, 약 1분 30초. en도 같다
bun --install=force shoot.mjs ko control    # 장면만 골라 찍기: out/ko.part.json
bun --install=force verify.mjs ko           # 눈에 보이는 차이가 한 픽셀이라도 있으면 실패
```

`frontend/dist`(`cd frontend && bun run build`)와 Playwright가 받은 Chromium이 있어야 한다. 서버는 `shoot.mjs`가 띄우고 끄며 8011(ko)·8012(en)
포트를 쓴다. 실제 모델, 사용자의 앱 데이터, 키체인은 건드리지 않는다. 글꼴은 앱처럼 Google Fonts에서 받는다. `stage/out/`은 커밋하지 않는다.
