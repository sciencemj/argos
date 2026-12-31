<div align="center">

<img src="docs/images/icon.png" width="112" alt="Argos 앱 아이콘" />

# Argos

**내 Mac에서 도는 개인용 AI OS. 채팅, 할 일, 일정, 기억, 자료를 한곳에 두고 에이전트와 함께 써요.**

[English](README.md) · **한국어**

[![CI](https://github.com/sciencemj/argos/actions/workflows/ci.yml/badge.svg)](https://github.com/sciencemj/argos/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/sciencemj/argos?label=release&color=f08a4b)](https://github.com/sciencemj/argos/releases/latest)
![macOS](https://img.shields.io/badge/macOS-13%2B%20·%20Apple%20silicon-111118?logo=apple&logoColor=white)
![Tauri](https://img.shields.io/badge/Tauri-2-24C8DB?logo=tauri&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![React](https://img.shields.io/badge/React-19-149ECA?logo=react&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-server-6E56CF)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/today-dark.png" />
  <img src="docs/images/today.png" alt="Argos 오늘 화면" width="100%" />
</picture>

</div>

[![Argos 소개 영상 (92초) 보기](site/assets/poster-ko.jpg)](https://sciencemj.github.io/argos/#video)

최신 소개 영상(92초): [소개 페이지에서 보기](https://sciencemj.github.io/argos/#video) · MP4 ([한국어](https://sciencemj.github.io/argos/media/argos-intro.ko.mp4) · [English](https://sciencemj.github.io/argos/media/argos-intro.en.mp4)) · 인터랙티브 HTML ([한국어](https://sciencemj.github.io/argos/media/argos-intro.ko.html) · [English](https://sciencemj.github.io/argos/media/argos-intro.en.html))

Argos에서는 과목, 프로젝트, 건강 기록처럼 따로 챙기고 싶은 일을 스페이스로 나눠요. 스페이스마다 채팅, 할 일,
일정, 기억, 자료가 있어요. "월요일 3시에 중간 발표 잡고 전날까지 슬라이드 초안도 넣어 줘"라고 쓰면 에이전트가
일정과 할 일을 만들어요. 내 자료를 찾아 답하고 정한 것을 기억하고 브라우저도 써요. 브라우저에서 하는 일은
옆에서 지켜볼 수 있어요.

답할 모델은 직접 골라요. 앱 안에서 돌릴 수도 있고, Ollama나 내 네트워크의 서버, 클라우드 모델을 연결할 수도
있어요. 앱은 `127.0.0.1`에만 열리고 데이터는 `~/Library/Application Support/Argos`에, 키는 macOS 키체인에 저장해요.
화면은 한국어와 영어 중에서 처음 설정할 때나 설정에서 골라요.

## 기능

### 하루 정리

- **오늘**: 다음 일정까지 남은 시간과 남은 마감을 한 문장으로 알려 주고 그 아래에 하루 시간표와 할 일을 보여
  줘요. 모델 없이 만드는 화면이라 모델을 연결하기 전에도 볼 수 있어요.
- **스페이스**: 채팅, 할 일(목록·보드), 일정, 기억, 자료 탭이 있어요. 비공개로 정한 스페이스의 내용은 클라우드
  모델에 보내지 않아요.
- **명령 창**(<kbd>⌘</kbd><kbd>K</kbd>): 전체를 검색하거나 `/task`, `/event`, `/note`, `/space`로 바로 만들어요.
  Enter를 누르기 전에 무엇이 만들어질지 보여 줘요. 데스크톱 앱에서는 <kbd>⌘</kbd><kbd>⇧</kbd><kbd>Space</kbd>로
  어디서든 작은 창을 열 수 있어요.
- **주간 회고**는 한 주를 모아 보여 주고 **활동**에는 누가 무엇을 바꿨는지 남아요. 바뀐 것은 활동에서 되돌릴 수 있어요.

### 에이전트

- **도구를 쓰는 채팅**: 할 일과 일정을 읽고 고치고, 자료를 찾고, 기억을 저장해요. 초안을 써서 나란히 비교해
  보여 주고, 나중에 다시 물을 일을 예약하고, 눌러 볼 수 있는 작은 화면도 만들어요. 사진과 파일을 붙일 수 있어요.
- **에이전트 브라우저**: 에이전트가 페이지를 열어 읽고 누르고 글을 써요. 그 모습이 옆 패널에 그대로 보이고
  "내가 하기"를 누르면 직접 조작할 수 있어요. 웹사이트에서 보내거나 결제하거나 지우기 전에는 꼭 물어보고 비밀번호는
  입력하지 않아요. 따로 받는 Chromium(약 200MB, 한 번만)을 빈 프로필로 쓰기 때문에 내 로그인 정보는 들어 있지 않아요.
- **스페이스별 권한**: 매번 묻기, 자동 편집(기본, 지우기 전에는 물어요), 전부 자동 중에서 골라요. 전부 자동은 할 일과
  일정을 묻지 않고 지우기 때문에 설정에서 허용하기 전까지 잠겨 있어요. 지운 것은 활동에서 되돌릴 수 있어요.
- **기억**: 대화에서 알게 된 취향, 이름, 결정을 자동으로 저장하고 다음 답에 써요. 기억 탭에서 고치거나 지울 수 있고
  저장하기 전에 묻게 할 수도 있어요.
- **봇과 자동화**: 봇마다 지시문을 따로 두고 정한 시각이나 무언가 바뀌었을 때 일하게 해요.

### 모델

- **앱 안 모델**: Apple Silicon에서 MLX로 돌고 다른 프로그램은 필요 없어요. Qwen3.5(2B, 4B), Ornith 1.5 9B,
  Gemma 4 12B, Qwen4-35B-A3B 등을 설정에서 받아요.
- **16GB Mac에서 쓰는 Qwen4-35B-A3B**: 모델 대부분을 SSD에 두고 메모리는 8~9GB쯤 써요. 사진을 읽고, 생각 단계를 네
  가지 중에서 골라요. 터보 모드를 켜면 답이 약 1.7배 빨리 나와요. 한 번에 읽는 길이는 기본 32,000토큰이고 64,000토큰까지
  늘릴 수 있어요. 받는 크기는 34GB, 필요한 빈 디스크는 약 38GB예요. 메모리가 16GB인 Mac에서는 다른 큰 앱을 닫고 쓰세요.
- **다른 연결**: Ollama, Strata, OpenAI 호환 서버(Gemini 포함), Anthropic, Claude Code, Codex를 연결해요. 연결마다
  이 기기, 내 네트워크, 클라우드 중 어디서 도는지 표시하고 클라우드 모델은 토큰과 비용 한도를 정할 수 있어요.
- **모델 고르기**: 입력창 옆에서 봇, 모델, 생각 단계를 골라요. 고르지 않으면 라우터가 메시지마다 알맞은 모델을 정해요.

### 자료와 연결

- **자료 검색**: 파일을 올리거나 폴더, 옵시디언 볼트를 연결해요. PDF, Word, PowerPoint, Excel, Markdown, 텍스트 파일을
  낱말과 뜻으로 찾아요. 원본은 읽기만 해요.
- **iCloud 캘린더**는 양방향으로 맞추고 쓰기는 `Argos` 캘린더에만 해요. **Canvas LMS**와 **GitHub**에서는 과제, 이슈,
  리뷰 요청, 알림을 가져오기만 해요.
- **알림**은 macOS 알림이나 Web Push로 와요. 알림에는 개수만 담고 내용은 넣지 않아요.
- **MCP 서버**(`/mcp`): Claude Code, Codex 같은 다른 에이전트도 내 스페이스, 할 일, 일정, 기억, 자료를 쓸 수 있어요.

### 데스크톱 앱

창을 닫아도 메뉴 막대에 남아서 동기화와 자동화가 계속 돌아요. 업데이트는 서명을 확인한 뒤 알아서 설치하고
데이터베이스는 매일 백업해요.

## 스크린샷

화면의 데이터는 지어낸 것이고, 답변은 미리 써 둔 대본이에요.

| 채팅 | 에이전트 브라우저 |
|---|---|
| ![메시지 하나로 일정과 할 일을 만든 채팅](docs/images/chat.png) | ![웹사이트에서 예약하기 전에 승인을 묻는 에이전트](docs/images/browser.png) |
| **할 일 보드** | **모델 고르기** |
| ![네 칸으로 나눈 스페이스의 할 일](docs/images/board.png) | ![봇, 모델, 생각 단계, 터보 모드를 고르는 패널](docs/images/models.png) |
| **권한** | **명령 창** (<kbd>⌘</kbd><kbd>K</kbd>) |
| ![세 가지 권한 모드. 전부 자동은 잠겨 있어요](docs/images/permissions.png) | ![/task로 할 일 만들기](docs/images/command.png) |

## 설치

Apple Silicon Mac과 macOS 13 이상이 필요해요.

1. [최신 릴리스](https://github.com/sciencemj/argos/releases/latest)에서 `Argos_<버전>_aarch64.dmg`를 받아요.
2. dmg를 열고 **Argos**를 **응용 프로그램** 폴더로 끌어 놓아요.
3. 처음 한 번은 **Argos를 우클릭 → 열기**로 실행해요. 유료 Apple 개발자 인증서가 아닌 ad-hoc 서명이라
   더블클릭하면 "확인되지 않은 개발자" 경고가 떠요.
4. 처음 설정을 따라 모델을 고르고 첫 스페이스를 만들어요. 캘린더와 알림은 원하면 연결해요. Argos 0.3을 쓰던
   Mac이면 이전 데이터를 가져올지 물어봐요.

6시간마다 GitHub Releases를 확인해 새 버전을 백그라운드에서 설치하고 다음에 다시 시작할 때 적용해요. 메뉴
막대에서 바로 다시 시작할 수도 있어요.

### 함께 쓰면 좋은 도구

| 도구 | 더해지는 기능 |
|---|---|
| [Ollama](https://ollama.com/download) | 더 많은 로컬 모델 |
| [Claude Code](https://docs.claude.com/en/docs/claude-code) | Claude Code 로그인으로 답변 |
| [Codex](https://github.com/openai/codex) | Codex 로그인으로 답변 |
| [Obsidian](https://obsidian.md) | 자료 검색에 내 볼트 추가 |

### 다른 에이전트에서 Argos 쓰기

Argos를 켜 둔 채로 MCP 서버를 한 번만 등록해요.

```bash
claude mcp add --transport http --scope user argos "http://127.0.0.1:8000/mcp?agent=claude"
codex mcp add argos --url "http://127.0.0.1:8000/mcp?agent=codex"
```

`agent=` 뒤의 이름이 활동에 표시돼요. 바깥 에이전트는 클라우드 모델로 보기 때문에 비공개 스페이스를 볼 수 없고
삭제를 요청하면 내가 승인할 때까지 기다려요.

## 개인정보와 보안

- 서버는 `127.0.0.1:8000`에서만 열려요. 네트워크에는 아무것도 열어 두지 않아요.
- 데이터는 `~/Library/Application Support/Argos`의 SQLite 데이터베이스에 있어요. 매일 백업하고 최근 14개를 남겨요.
- API 키, 토큰, iCloud 앱 전용 암호는 키체인에 저장해요. Claude Code와 Codex는 각자의 로그인을 써요.
- 클라우드 모델을 연결했을 때만 글이 클라우드로 나가요. 채팅에서 클라우드 모델을 골랐더라도 비공개 스페이스와
  민감해 보이는 내용은 로컬 모델이 맡아요.
- 에이전트 브라우저는 공개 주소만 열고 파일은 내려받지 못해요.
- 클립보드, 앞에 있는 앱, 단축어 읽기는 직접 켜기 전까지 꺼져 있어요.

## 개발

[uv](https://docs.astral.sh/uv/)와 [bun](https://bun.sh)이 필요해요. 데스크톱 앱을 빌드하려면 Rust(rustup)와
Xcode 명령행 도구도 설치해요.

```bash
make install      # uv sync + bun install
make dev          # 백엔드 :8100 + 프런트엔드 :5273 (Vite가 /api, /ws를 프록시)
make test         # pytest + vitest
make lint         # ruff, pyright(strict), biome, tsc
make api-types    # API 모델을 바꾼 뒤 frontend/src/api-types.ts 다시 생성
make app          # 데스크톱 앱 → desktop/build/Argos.app, Argos.dmg
make release VERSION=x.y.z   # 버전 올리고 태그·푸시 → CI가 빌드·서명·배포
```

포트 8000은 설치된 앱 몫이에요(에이전트 MCP 등록이 여기를 가리켜요). 그래서 개발 서버는 8100/5273을 쓰고,
둘을 동시에 켤 수 있어요. 개발용 데이터는 `backend/data`에 있어요.

### 구조

```
backend/    FastAPI + async SQLAlchemy(SQLite WAL), Alembic 마이그레이션
  src/argos/
    services.py               유일한 쓰기 경로: 변경, 이벤트 기록, 되돌리기, WebSocket 이벤트
    main.py, supervisor.py    앱 조립과 백그라운드 작업
    runner.py                 채팅 턴: 라우팅, 스트리밍, 답 저장
    harness.py, tools.py      도구 루프, 권한, 에이전트가 쓰는 도구
    router.py, budgets.py     답할 모델 정하기, 클라우드 사용 한도
    providers.py, runtime.py  모델 연결과 공통 스트리밍 인터페이스
    privacy.py, outgoing.py   클라우드 모델로 보내도 되는지 정하는 관문
    compaction.py             긴 대화를 모델이 읽을 수 있는 길이로 맞추기
    mlx_*.py                  앱 안 모델: 대화, 임베딩, 음성
    knowledge.py, parsers.py  자료 색인과 검색
    agent_browser.py          에이전트용 Chromium과 실시간 화면
    connectors.py             iCloud, Canvas, GitHub 동기화 주기
    automation.py             봇을 시작하는 일정과 변경 규칙
    mcp_server.py             바깥 에이전트용 MCP 서버
    desktop.py                데스크톱 앱 안에서 도는 서버의 진입점
frontend/   React 19 + Vite + Tailwind v4 + TanStack Query
desktop/    Tauri 2 셸: 서버 실행, 메뉴 막대, 빠른 입력 창, 업데이트
docs/       지금 유효한 설계와 결정
experiments/  결정한 이유, 벤치마크, 디자인 시안
site/       소개 사이트
```

Qwen4는 따로 공개한 패키지 [dotori](https://github.com/sciencemj/dotori)로 돌려요.

[설계와 로드맵](docs/ai-os-plan.md), [지금 유효한 결정](docs/decisions.md), [디자인 시스템](docs/design-system.md)부터
읽어 보세요. 버전별 변경은 [CHANGELOG](CHANGELOG.md)에 있어요. `PLAN.md`, `desktop.md`, `mcp-setup.md` 등 `docs/`의 예전
안내 몇 개는 아직 0.3 버전을 설명해요.
