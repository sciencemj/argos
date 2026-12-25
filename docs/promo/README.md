# Argos 소개 영상

약 92초(1920×1080, 30fps) 소개 영상. HTML + GSAP 애니메이션이 원본이고 mp4는 거기서 뽑은 것이다.
소리는 렌더링한 뒤 mp4에만 넣는다. 브라우저에서 여는 HTML은 소리 없이 재생된다.
앱 화면은 다시 그리지 않고 실제 앱에서 찍은 상태를 그대로 쓰며, 영상이 더하는 것은 3D 공간과 카메라, 제목, 하루 띠, 포인터뿐이다.

| 파일 | 내용 |
| --- | --- |
| `argos-intro.ko.html` / `argos-intro.en.html` | 브라우저에서 바로 재생(재생·일시정지·타임라인 막대, 스페이스와 ← →). `#p30`을 붙이면 30초에서 멈춘 채로 열린다 |
| `argos-intro.ko.mp4` / `argos-intro.en.mp4` | 렌더링 결과(소리까지 25MB 이하). 소개 사이트가 쓴다 |
| `argos-intro.<언어>.github.mp4` | 같은 프레임을 소리까지 9.5MB 이하로 줄인 것. GitHub README나 이슈에 손으로 올리면 그 자리에서 재생된다(무료 계정의 첨부 한도가 10MB). 커밋하지 않는다 |
| `../../site/assets/poster-<언어>.jpg` | 소개 사이트와 README의 그림. 영상 페이지의 한 순간을 찍은 것이다 |
| `stage/` | 실제 앱을 조작하며 상태를 찍는 무대 |
| `film/` | 찍은 상태로 영상을 만드는 코드 |
| `sound/` | 영상의 시각을 읽어 음악과 효과음을 만드는 코드 |
| `capture.mjs` | HTML → mp4 렌더러 |

장면: 인트로 → 오늘 → 대화 → 에이전트 브라우저 → 자료 → 모델 → 비공개(화면 전체가 어두워진다) → 통제 → 어디서나 → 연결 → 아웃트로.
첫 프레임은 GitHub가 올린 영상의 미리 보기로 쓰므로, 로고와 제목이 처음부터 읽히게 둔다.
앱 창은 한 공간에 떠 있는 판이고, 이야기하는 부분(카드, 메뉴, 입력창)이 창에서 떠올랐다 돌아간다. 장면이 바뀔 때마다 하루 띠의 표시가 그 시각으로 움직인다.
모델이 답하는 장면은 기다리는 시간을 줄였고 화면 아래에 그렇게 적는다. 제목은 영어가 더 길므로 두 언어를 모두 확인한다.

HTML과 mp4는 직접 고치지 않는다. 화면이나 데모 데이터를 바꾸면 찍기부터, 움직임이나 문구를 바꾸면 만들기부터 다시 한다.

```bash
cd docs/promo
(cd stage && bun --install=force shoot.mjs ko)                           # 1. 찍기, 약 1분 30초
bun film/build.mjs ko                                                    # 2. 만들기, argos-intro.ko.html
KEEP=/tmp/ko.mkv bun --install=force capture.mjs argos-intro.ko.html argos-intro.ko.mp4   # 3. 렌더링, 약 10분
SOUND=/tmp/ko.wav bun --install=force capture.mjs /tmp/ko.mkv argos-intro.ko.mp4          # 4. 소리 넣기, 약 2분
bun --install=force capture.mjs argos-intro.ko.html ../../site/assets/poster-ko.jpg 30 5.15  # 5. 포스터, 5.15초의 한 장
```

`KEEP`은 그린 프레임을 손실 없이 남긴다(한 언어에 약 1GB). 그 파일을 HTML 대신 주면 다시 그리지 않고 두 mp4만 새로 만든다.
`SOUND`는 거기에 넣을 소리이고, 영상보다 짧으면 무음으로 채우고 길면 자른다(AAC, 192kb/s와 GitHub용 96kb/s). 없으면 소리 없는 mp4가 된다.
한도를 넘으면 큰 파일은 화질을 한 단계씩 낮춰 다시 만들고, GitHub용은 소리만큼 화면의 비트를 줄인다.

브라우저 하나가 메모리를 약 1.7GB 쓴다. 렌더링은 하나로 하고(`WORKERS=1`이 기본값), 메모리가 넉넉하면 `WORKERS=4`처럼 늘린다.
확인만 할 때는 `DRAFT=1`로 절반 크기에 흔들림 효과 없이 그린다. 파일 이름 뒤에 `30 60 70`(fps, 시작 초, 끝 초)을 붙이면 그 구간만 그린다.

ffmpeg(libx264)와 Playwright가 받은 Chromium(`bunx playwright-core install chromium`)이 있어야 하고, 글꼴과 GSAP은 CDN에서 받는다.
`playwright-core`는 bun이 자동으로 설치한다.

## 영상 (`film/`)

| 파일 | 내용 |
| --- | --- |
| `film/scenes.js` | 장면별 순서와 시각. 장면 함수는 시작 시각을 받아 다음 장면의 시작 시각을 돌려주므로, 한 장면을 늘리면 뒤는 저절로 밀린다 |
| `film/afternoon.js` | 오후 장면(예약, 자료, 모델)과 그 창들 |
| `film/evening.js` | 저녁 장면(비공개부터 아웃트로까지)과 그 장면들의 창. `scenes.js`가 불러온다 |
| `film/engine.js` | 창 안에서 일어나는 일(포인터와 누름, 타자, 답이 써지는 모습), 제목과 하루 띠, 창에서 창으로 넘어가는 전환 |
| `film/space.js` | 3D 공간(아래) |
| `film/keys.js` | 한글을 두벌식 자판으로 한 타씩 친 모습 |
| `film/texts.mjs` | 제목과 설명(한국어·영어를 나란히 적는다) |
| `film/film.html`, `film/film.css` | 틀과 재생 버튼 |
| `film/build.mjs` | 장면 파일(`film/*.js`)에 이름이 나온 상태만 골라 HTML 하나로 묶는다 |

3D는 CSS `perspective`와 `transform`만 쓴다. `film/space.js`에 있는 조각은 네 가지다.

- `Track`: 시각을 넣으면 값이 나오는 키프레임. 카메라와 창의 자리, 기울기가 모두 이것이다.
- `Body`: 공간에 놓인 것(제목, 하루 띠, 창). 자리와 기울기, 투명도를 갖고 카메라(`cam`)가 보는 대로 그려진다.
- `Slab`: 두께와 그림자가 있는 앱 창. 찍은 상태를 갈아 끼우고, `in`에 적은 부분을 창 위로 떠올린다. `page: 0`이면 창은 숨고 떠오른 부분만 남는다.
- `motion`: 한 프레임 사이에 화면이 몇 픽셀 움직이는지. `capture.mjs`가 이것으로 흔들림 효과에 쓸 그림 수를 정한다.

지킬 것:

- 모든 모습은 시각만으로 정해져야 한다. 어느 시각으로 바로 가도 같은 화면이 나와야 하고, 렌더링할 때 브라우저 여러 개가 나눠 그릴 수도 있어서
  순서에 기대는 코드가 있으면 이음매가 보인다. GSAP이 못 다루는 값은 `engine.js`의 `live`로 잇는다.
- 필요한 상태가 없으면 흉내 내지 말고 `stage/shoot.mjs`에 더해 다시 찍는다.
- 창에서 떠오르는 부분은 상태마다 `iframe`이 하나씩 더 열려 메모리를 쓴다. 실제로 떠오르는 상태만 `in`에 적는다(아니면 페이지가 오류로 멈춘다).
- 렌더링한 뒤에는 mp4 프레임도 확인한다.

## 소리 (`sound/`)

배경 음악과 효과음만 있고 내레이션은 없다. 소리도 코드로 만들고 시각은 손으로 적지 않는다. 영상 코드(`film/engine.js`의 `cue`)가 누르기, 타자,
전환, 상태가 바뀌는 때를 적어 두면 소리가 그것을 읽는다. 영상의 움직임을 고쳤으면 소리도 다시 만든다.

```bash
cd docs/promo
bun --install=force sound/cues.mjs ko         # 영상에서 시각을 읽어 sound/cues.ko.json으로, 약 50초
uv run sound/make.py ko A                     # sound/ko.A-synth.wav, 약 20초. B는 sound/ko.B-piano.wav
uv run sound/make.py ko A argos-intro.ko.mp4  # 다 된 mp4에 소리만 입혀 듣기: argos-intro.ko.A-synth.mp4
uv run sound/check.py ko A /tmp/ko.png        # 음량, 시각, 부딪히는 음을 재고 그림으로 남긴다
SOUND=sound/ko.A-synth.wav bun --install=force capture.mjs /tmp/ko.mkv argos-intro.ko.mp4
```

| 파일 | 내용 |
| --- | --- |
| `sound/score.py` | 악보. 장면마다 화음, 가락, 반주를 박자로 적는다. 장면 길이에 가장 가까운 박자 수를 골라 빠르기를 조금씩 바꾸고, 너무 많이 바뀌면 멈추고 알려 준다 |
| `sound/play.py` | 연주. A는 모두 합성음, B는 업라이트 피아노와 현악 샘플 |
| `sound/effects.py` | 효과음. 언제 어떤 소리를 얼마나 크게 낼지 |
| `sound/audio.py`, `sound/make.py` | 필터, 잔향, 음량 재기와 섞기(-16 LUFS, 트루 피크 -2 dBTP) |

- 장면을 더하거나 빼면 `score.py`의 `SCENES`도 고친다. 장면을 몇 초 늘리거나 줄인 정도면 저절로 맞지만, 늘어난 만큼 마지막 화음이 길어지므로 들어 보고 악보를 채운다.
- 효과음이 찾는 상태 이름(`browser.ask`, `control.undone` 등)이 바뀌면 오류로 멈춘다.
- B의 샘플은 [VSCO 2: Community Edition](https://github.com/sgossner/VSCO-2-CE)(Versilian Studios의 Sam Gossner, Ivy Audio의 Simon Dalzell)이고,
  저장소의 `LICENSE`가 CC0 1.0이다. 처음 만들 때 쓰는 음만 `sound/samples/`로 받는다(28개, 88MB).
- mp4에는 AAC 192kb/s, GitHub판에는 AAC 96kb/s로 들어간다. GitHub판의 영상 비트레이트는 `9.5MB × 0.97 × 8 ÷ 길이 − 96kb/s`(92초면 약 706kb/s)다.
- wav, m4a, 샘플, `cues.*.json`은 커밋하지 않는다.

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
