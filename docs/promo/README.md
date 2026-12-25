# Argos 소개 영상

약 90초(1920×1080, 30fps, 소리 없음) 소개 영상. HTML + GSAP 애니메이션이 원본이고 mp4는 거기서 뽑은 것이다.
앱 화면은 다시 그리지 않고 실제 앱에서 찍은 상태를 그대로 쓰며, 영상이 더하는 것은 제목·하루 띠·카메라·포인터뿐이다.

| 파일 | 내용 |
| --- | --- |
| `argos-intro.ko.html` / `argos-intro.en.html` | 브라우저에서 바로 재생(재생·일시정지·타임라인 막대, 스페이스와 ← →). `#p30`을 붙이면 30초에서 멈춘 채로 열린다 |
| `argos-intro.ko.mp4` / `argos-intro.en.mp4` | 렌더링 결과 |
| `stage/` | 실제 앱을 조작하며 상태를 찍는 무대 |
| `film/` | 찍은 상태로 영상을 만드는 코드 |
| `capture.mjs` | HTML → mp4 렌더러 |

장면: 인트로 → 오늘 → 대화 → 에이전트 브라우저 → 자료 → 모델 → 비공개(화면 전체가 어두워진다) → 통제 → 어디서나 → 아웃트로.
오늘 화면의 하루 띠가 머리말 오른쪽으로 올라가고, 표시가 장면의 시각으로 움직인다. 모델이 답하는 장면은 기다리는 시간을 줄였고 설명 줄 옆에 그렇게 적는다.
머리말의 제목·설명은 띠와 겹치지 않게 x 1232px 앞에서 끝나야 한다(영어가 더 길다).

HTML과 mp4는 직접 고치지 않는다. 화면이나 데모 데이터를 바꾸면 찍기부터, 움직임이나 문구를 바꾸면 만들기부터 다시 한다.
지금 `argos-intro.en.*`는 v0.2 때 영상이고, 영어 화면을 찍은 뒤 같은 순서로 바꾼다.

```bash
cd docs/promo
(cd stage && bun --install=force shoot.mjs ko)                           # 1. 찍기, 약 1분 30초
bun film/build.mjs ko                                                    # 2. 만들기, argos-intro.ko.html
bun --install=force capture.mjs argos-intro.ko.html argos-intro.ko.mp4   # 3. 렌더링, 약 40초
```

ffmpeg(libx264)와 Playwright가 받은 Chromium(`bunx playwright-core install chromium`)이 있어야 하고, 글꼴과 GSAP은 CDN에서 받는다.
`playwright-core`는 bun이 자동으로 설치한다.

## 영상 (`film/`)

| 파일 | 내용 |
| --- | --- |
| `film/scenes.js` | 장면별 순서와 시각. 장면 함수는 시작 시각을 받아 다음 장면의 시작 시각을 돌려주므로, 한 장면을 늘리면 뒤는 저절로 밀린다 |
| `film/engine.js` | 카메라, 포인터와 누름, 타자, 답이 써지는 모습, 하루 띠, 밤 전환 |
| `film/keys.js` | 한글을 두벌식 자판으로 한 타씩 친 모습 |
| `film/texts.mjs` | 제목과 설명(한국어·영어를 나란히 적는다) |
| `film/film.html`, `film/film.css` | 틀과 재생 버튼 |
| `film/build.mjs` | `scenes.js`에 이름이 나온 상태만 골라 HTML 하나로 묶는다 |

- 모든 모습은 시각만으로 정해져야 한다. 어느 시각으로 바로 가도 같은 화면이 나와야 하고, `capture.mjs`는 브라우저 네 개가 나눠 그리므로
  순서에 기대는 코드가 있으면 이음매가 보인다. GSAP이 못 다루는 값은 `engine.js`의 `live`로 잇는다.
- 필요한 상태가 없으면 흉내 내지 말고 `stage/shoot.mjs`에 더해 다시 찍는다.
- 렌더링한 뒤에는 mp4 프레임도 확인한다.

## 촬영 무대 (`stage/`)

`stage/`가 지어낸 데이터로 앱을 띄워 하루(오늘 → 대화 → 에이전트 브라우저 → 자료 → 모델 → 비공개 → 통제 → 어디서나)를
실제로 조작하고, 영상에 필요한 상태마다 DOM과 화면 그림을 저장한다.

| 파일 | 내용 |
| --- | --- |
| `stage/story.py` | 한국어·영어 데모 데이터와 모델 대본(두 언어를 나란히 적는다) |
| `stage/library.py` | 에이전트가 예약하는 가상의 도서관 사이트(`library.example`). 다른 주소는 열리지 않는다 |
| `stage/server.py` | 임시 폴더·메모리 키·대본 모델로 띄운 진짜 서버. 장면의 시각을 맞추고, 정한 지점에서 실행을 멈춰 세운다. Canvas와 GitHub 커넥터는 진짜 코드가 지어낸 응답을 읽고, iCloud 동기화만 대역이다 |
| `stage/shoot.mjs` | 앱을 조작하며 `stage/out/<언어>.json`(상태별 DOM, 앱 CSS, 브라우저 화면)과 `stage/out/<언어>/<상태>.png`를 만든다 |
| `stage/page.mjs` | DOM 직렬화와, 저장한 상태를 스크립트 없는 `iframe` 문서로 되돌리는 함수(`standalone`, `scroll`). 영상도 이것을 쓴다 |
| `stage/verify.mjs` | 저장한 상태를 `iframe`으로 그려 실제 화면 그림과 픽셀 단위로 비교한다. 영어 상태에 한글이 남아 있어도 실패한다 |

```bash
cd docs/promo/stage
bun --install=force shoot.mjs ko            # 한 언어 전체, 약 1분 30초. en도 같다
bun --install=force shoot.mjs ko control    # 장면만 골라 찍기: out/ko.part.json
bun --install=force verify.mjs ko           # 눈에 보이는 차이가 한 픽셀이라도 있으면 실패
```

`frontend/dist`(`cd frontend && bun run build`)와 Playwright가 받은 Chromium이 있어야 한다. 서버는 `shoot.mjs`가 띄우고 끄며 8011(ko)·8012(en)
포트를 쓴다. 실제 모델, 사용자의 앱 데이터, 키체인은 건드리지 않는다. 글꼴은 앱처럼 Google Fonts에서 받는다. `stage/out/`은 커밋하지 않는다.
