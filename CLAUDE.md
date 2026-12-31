# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Argos: local-first 개인용 AI OS. 스페이스별 에이전트 대화·할 일·일정·기억·자료(하이브리드 검색), 오늘 컴패니언,
명령 창(`⌘K`), 봇·승인·자동화·커넥터, 에이전트용 MCP 서버, Tauri 데스크톱 앱.
이 Mac에서만 돌고 서버는 루프백에만 바인딩한다. v0.3(학업 대시보드)을 새로 만든 것이라 DB(`argos-os.db`)를
이어 쓰지 않는다. 계획은 `docs/ai-os-plan.md`, 지금 유효한 결정은 `docs/decisions.md`.

## 작업 규칙

- `docs/ai-os-plan.md`의 단계를 순서대로 하나씩. 단계가 끝나면 멈추고 보고한 뒤 승인받는다.
  단계 범위 밖 기능은 미리 만들지 않는다. 미룬 개선은 `docs/backlog.md`.
- 커밋은 단계 끝까지 모으지 말고 기능 단위(테스트가 통과하는 한 덩어리)를 구현할 때마다 바로 한다(2026-10-12 사용자 요청).
  푸시·main 합치기는 따로 확인받는다.
- 계획과 다른 선택, 계획에 없는 결정은 확정된 내용을 `docs/decisions.md`에 한 줄로, 날짜·이유·버린 대안은
  `experiments/decision-log.md` 표에 남긴다.
- UI 문구는 한국어와 영어를 그 자리에 나란히 쓴다: `t("저장", "Save")`(화면 `i18n.ts`, 서버 `i18n.py`, 데스크톱
  `lib.rs`). 한쪽만 쓰면 `i18n.guard.test.ts`·`tests/test_i18n.py`가 실패한다. 날짜·숫자는 `"ko-KR"` 대신 `locale()`.
  문서는 한국어, 코드·식별자·커밋 메시지는 영어.
- 외부 시스템(에이전트 CLI, 캘린더, 옵시디언 볼트)을 건드리는 코드는 테스트용 fake와 함께.
  CLI·SDK 옵션은 추측하지 말고 설치된 버전의 `--help`나 공식 문서로 확인.
- 계획에서 정해지지 않은 것은 임의로 정하지 말고 설정으로 빼거나 사용자에게 묻는다.
- 사용자의 시스템 설정(`~/.hermes`, `~/.claude`, `~/.codex`)은 확인받고 수정. 서버는 `127.0.0.1`에만
  바인딩, funnel 금지. 프로세스는 PID로만 종료(패턴 `pkill`은 다른 프로젝트 서버까지 죽인다).
- **다른 사람도 쓸 수 있게 만든다**(2026-09-25 사용자 요청). 볼트 경로, 폴더 구조, 캘린더 이름, 할 일
  표기, 호스트 주소 등 개인 환경에 따른 값은 설정(기본값 포함)이나 자동 감지(예: 옵시디언 설정을 읽기 전용으로)로
  두고 코드·UI 문구에 박지 않는다.
- **패키지·실행 도구**: Python(백엔드, 일회성 스크립트)은 **`uv`**만 쓴다:
  `cd backend && uv sync`, `uv run ...`, 저장소 루트에서는 `uv run --project backend python ...`.
  bare `python`/`python3`/`pip`는 쓰지 않는다. 프런트엔드·데스크톱 JS는
  **`bun`**만 쓴다: `bun install`, `bun run <script>`, `bunx <tool>`. `npm`/`npx`/`yarn`/`pnpm`은 쓰지 않는다
  (lockfile은 `bun.lock`).
- UI는 `docs/design-system.md`를 완전히 복제하지 않고 **핵심 요소와 메인 컬러 토큰만** 따른다(색은
  `frontend/src/index.css`의 CSS 변수만 사용). **3D 모델(마스코트)은 지금 넣지 않는다.**

## 문서 규칙 (`docs/README.md`)

- **`docs/` vs `experiments/`**: `docs/`에는 확정된 현재 결정, 아키텍처·설계, 사용자·개발자 안내만(지난 경과 없이
  지금 기준으로 고쳐 쓴다). 실험 결과, 검증 기록, 벤치마크, 디자인 시안, 결정의 이유(왜 A를 고르고 B를 버렸는지,
  득실, 날짜별 기록)는 `experiments/`에 둔다.
- **코드 이름만 쓰지 않는다**: `P1`, `D3`, `Phase 15a`, `M3`, `H1`, `가안 A` 같은 약칭은 바로 알 수 있는 이름과
  함께 쓴다(예: `Phase 15a: LMS 알림 요약`, `오늘 컴패니언 대시보드`, `로컬 MLX 인앱 실행`).
- **깨진 링크 0개**: 문서를 옮기거나 이름을 바꾸면 `README.md`, `README.ko.md`, `CLAUDE.md`, `docs/*.md`,
  `experiments/*.md`의 상대 링크를 함께 고친다. `docs/images/`, `docs/promo/`는 README와
  `.github/workflows/pages.yml`이 직접 가리키므로 옮기지 않는다.

## 명령

```bash
make install      # uv sync + bun install
make dev          # alembic upgrade 후 backend :8100 + frontend :5273 (Vite가 /api, /ws 프록시)
make app          # 데스크톱 앱: frontend build + PyInstaller 서버 + Tauri → desktop/build/Argos.{app,dmg}
make test         # pytest + vitest
make lint         # ruff check/format --check + pyright(strict) + biome + tsc
make format
make api-types    # 백엔드 OpenAPI → frontend/src/api-types.ts. API 모델을 바꾸면 반드시 실행 후 커밋(CI가 검사)

cd backend && uv run pytest tests/test_knowledge.py -q -k two_letter
cd backend && uv run alembic revision --autogenerate -m "..."   # 모델 변경 시, 그다음 alembic check
cd frontend && bunx vitest run src/when.test.ts
```

포트 8000은 데스크톱 앱(`docs/desktop.md`, 데이터는 `~/Library/Application Support/Argos`) 몫이다. 개발 서버는
8100/5273을 쓴다. 개발 화면은 `http://127.0.0.1:5273/argos/`(`ARGOS_BASE_PATH`로 변경, 빌드는 항상 `/`).
릴리스: `CHANGELOG.md`에 `## x.y.z · 날짜` 섹션을 먼저 쓰고 `make release VERSION=x.y.z` → 태그 →
`.github/workflows/release.yml`(그 섹션이 릴리스 노트). 설치된 앱은 새 릴리스를 자동으로 받는다.

개발 서버가 떠 있으면 `--reload`로 코드 변경이 바로 반영된다. 모델을 바꾸면 리로드된 서버가 새 열을 읽기 전에
`uv run alembic upgrade head`를 먼저 적용한다.

CI(`.github/workflows/ci.yml`, `main` 푸시와 PR에서만): backend(ruff, pyright, pytest, `alembic upgrade` +
`alembic check`), frontend(Biome, tsc, vitest, build), api-types 최신 여부, `desktop/`이 바뀌면 macOS에서
`cargo fmt`·`clippy`. PyInstaller·MLX 번들(`make app`)은 릴리스 전까지 확인되지 않는다.

## 아키텍처

### 백엔드 (`backend/src/argos`, FastAPI + async SQLAlchemy + SQLite WAL)

- **`services.py`가 유일한 쓰기 경로.** `create`/`update`/`delete`/`undo`가 `write_lock`(`BEGIN IMMEDIATE`) 안에서
  변경과 `event_log`(before/after, actor: `user`, `agent:<이름>`, `connector:<key>`, `automation:*`, `system`)를
  한 트랜잭션에 남기고 커밋 뒤 `/ws`로 `object.*`를 보낸다. `event_log`는 감사·되돌리기 원장이자 이벤트 버스다.
  잠금은 중첩 가능하고 가장 바깥에서 커밋하므로, 긴 작업은 바깥 잠금을 잡지 말고 묶음으로 나눈다
  (다른 쓰기가 5초 안에 못 잡으면 `database is locked`). 예외: `agent_run`/`agent_run_step`/`automation_run`(실행 기록),
  `runtime_state`, 지식 조각·FTS와 대화 요약 `context_summary`(파생 데이터)는 원장에 남기지 않는다.
- **`main.py`**: 앱 조립과 수명 주기. 백그라운드 작업은 모두 `supervisor.py`의 `JobSupervisor`로 시작한다. 주기
  타이머는 `restarting(x.loop)`로 감싸 예외가 나도 다시 돈다.
- **`i18n.py`**: 앱 언어(프로세스에 하나). `t(ko, en)`은 답을 만들 때 부르고 모듈을 불러올 때는 부르지 않는다. 저장은 `app_setting`의
  `language`, 데스크톱 앱이 읽을 사본은 데이터 폴더의 `language` 파일. 저장된 글을 비교하거나 해시할 때는 두 언어를 모두 생각한다.
- **`runner.py`**: 채팅 턴. 메시지를 라우팅해 `agent_run`으로 남기고 작업으로 실행하며 `agent.token|step|status|done|error`를
  스트리밍, 답은 `services`로 저장.
- **`privacy.py`·`outgoing.py`**: 글마다 출처(`sources`: 스페이스 id와 `local`·`unknown`)가 함께 저장되고, 클라우드로 보내도 되는지는
  보낼 때 `outgoing`의 관문 하나가 지금의 스페이스로 정한다. 모델은 `outgoing.connect`로만 얻는다. 글을 담는 새 테이블에는 `sources`를 두고,
  항목을 돌려주는 새 도구는 `ctx.came(...)`으로 출처를 말하고, 새 `Msg`에는 `sources=`를 준다. 빠뜨리면 `tests/test_sources.py`가 실패한다.
- **`compaction.py`·`context_window.py`**: 모델에 보내는 대화를 창 크기에서 정한 토큰 예산으로 고르고, 넘친 앞부분만 요약해 저장한다
  (클라우드용·로컬용 따로). 도구 루프가 한 턴에서 커지는 것도 여기서 막는다(`bound`).
- **`router.py`**: 턴마다 연결·모델 선택(Tev1 기본, 고른 모델, 규칙). 비공개 스페이스와 민감한 내용은 클라우드로
  가지 않고, 모델을 직접 골라도 보호 규칙은 그대로.
- **`providers.py`·`runtime.py`**: 모델 연결(`openai`·`ollama`·`anthropic`·`mlx_local`·`claude_code`·`codex`, 키는 키체인만,
  환경 변수 키는 안 읽음)과 하나의 스트리밍 인터페이스. 위치(이 기기/내 네트워크/클라우드)는 쓸 때 계산(`LocalityProbe`).
- **`efforts.py`**: 연결과 모델마다 고를 수 있는 생각 단계와 기본 단계. 앱 안 모델은 채팅 템플릿에서, Anthropic은 Models API(없으면 표), OpenAI·Gemini는 표,
  Ollama는 서버가 말한 것에서 읽는다. 모델이 거절한 단계는 `runtime.py`가 단계 없이 한 번 더 묻고, 앱이 켜져 있는 동안 기억한다.
- **`model_list.py`**: 연결이 쓸 수 있는 모델 목록을 프로바이더에 물어본다(저장하지 않음). `model_provider.model_id`는 기본 모델.
- **`harness.py`·`tools.py`**: 네이티브 도구 루프와 도메인 도구(한 번 작성해 MCP와 공유). `decide()`가 권한 모드로
  자동 실행/승인을 정한다. 삭제는 `approval`을 기다린다. 예외는 설정에서 허용하고 스페이스에서 고른
  `full_auto`(전부 자동)뿐이고, 지우기 직전에 `full_auto.py`가 다시 확인한다. 클라우드 run은 비공개 스페이스를 못 본다.
- **`budgets.py`**: 클라우드 토큰·비용·동시 실행 한도.
- **`mcp_server.py`**: 같은 프로세스의 `/mcp`(Streamable HTTP). `?agent=` 또는 `X-Argos-Agent`로 호출자 식별.
  바깥 에이전트는 클라우드로 본다. 새 삭제 도구는 `TARGETS`에 대상을 적어야 서버가 뜬다.
- **지식**: `knowledge.py`(업로드·연결 폴더·옵시디언 볼트 → 변경 감지 → 조각 → FTS5 trigram + 로컬 임베딩 RRF,
  두 글자 낱말은 `LIKE`), `parsers.py`(Docling 있으면 사용, 없으면 내장). 원본은 읽기만.
- **`thoughts.py`**: Qwen4가 답하기 전에 한 생각(`message_thoughts`, 메시지와 함께 지워짐). 그 엔진의 다음 프롬프트에만
  쓰고 화면·API·`event_log`·클라우드에는 내보내지 않는다.
- **앱 안 MLX**: `mlx_models.py`(받기 엔진·대화/라우터 목록), `mlx_embed.py`, `mlx_voice.py`. 모두 `MlxLocalRuntime` 하나를
  써서 모델 하나만 메모리에 둔다. Apple Silicon에서만, 테스트는 가짜 로더.
- **Qwen4 엔진**: 따로 공개한 PyPI 패키지 `dotori`(github.com/sciencemj/dotori). 35B 모델의 전문가를 SSD에 두고 약 7.7GB(긴 대화는
  최대 약 8.9GB)로 돌린다. 프롬프트는 설정한 길이(`qwen4_context`, 기본 32,000토큰)까지이고 턴마다 새로 붙은 글만 읽는다(`prompt_memo.py`의 `state_for`). 폴더에 `experts.bin`이 있으면 `runtime.py`가 mlx-lm 대신 이 엔진으로 연다(글과 사진). 엔진 코드는
  그 저장소에서만 고치고(테스트와 `tools/run.sh check.py`도 거기서) 새 버전을 낸 뒤 `uv lock --upgrade-package dotori`로 올린다.
- **오늘·명령**: `today.py`(모델 없이 브리핑), `command.py`(슬래시 명령·즉시 검색), `dreaming.py`(로컬 전용 제안),
  `follow_ups.py`, `review.py`(주간 회고), `drafts.py`(초안 나란히 검토), `voice_polish.py`.
- **외부 연결**: `connectors.py`(모듈·상태·주기) + `caldav_sync.py`(iCloud 양방향, 쓰기는 `Argos` 캘린더에만),
  `lms_canvas.py`, `github_sync.py`(둘 다 GET 전용, 설정한 주소만). `automation.py`(cron·`event_log` 규칙 → 봇 턴),
  `push.py`(Web Push·macOS 알림, 개수만), `backup.py`, `perception.py`(선택형 OS 맥락, 기본 꺼짐).
- **API**: `api.py`(커널), `api_agents.py`, `api_os.py`, `api_knowledge.py`, `api_integrations.py`, `api_voice.py`,
  `api_perception.py`. 접두어 `/api/v1`, 오류는 `{"detail", "code"}`이고 화면은 `code`로 앱 언어의 문구를 고른다.
- **설정**: `config.py`의 `Settings`(env prefix `ARGOS_`, `backend/.env`), 앱에서 바꾸는 값은 `app_setting`. 새 경로
  설정은 `data_dir` 기준. 시간은 UTC 저장, 표시는 설정 시간대(기본 `Asia/Seoul`), 종일 일정은 날짜만.
- 빈 DB는 `#today`·`#personal` 스페이스를 만든다. v0.3 DB는 읽기 전용 검사 후 거부한다(`db.py`).
- 마이그레이션은 Alembic `render_as_batch`. 새 리비전을 더하면 `tests/test_kernel.py`의 head 값도 고친다.

### 프런트엔드 (`frontend/src`, React 19 + Vite + Tailwind v4 + TanStack Query)

- `api.ts`: `openapi-fetch` 클라이언트(타입은 생성된 `api-types.ts`)와 모든 훅. `invalidateFor(objectType)`가 객체 종류 →
  무효화할 쿼리 키의 단일 지점이다. 새 객체 종류나 화면은 여기에 추가.
- `i18n.ts`: `t(ko, en)`·`language()`·`locale()`. 언어는 페이지를 열 때 정해지고 바꾸면 새로고침하므로 모듈 맨 위의 표에도 `t()`를 쓴다.
- `realtime.ts`: `/ws` 하나로 `object.*` → `invalidateFor`, `agent.*` → `agentStream.ts`. 재연결 시 전체 refetch.
- 라우트(`routes.tsx`): `/today`, `/s/:spaceId?tab=`(채팅·할 일·일정·기억·자료), `/activity`, `/approvals`, `/review`,
  `/settings?tab=`, `/quick`. 셸은 `layout/Shell.tsx` + `Sidebar.tsx`.
- `chat.tsx`(대화·입력창·결정 카드), `modelPicker.tsx`(봇·모델·생각·터보 패널, 채팅에서 고른 모델은 스페이스별로 기억), `commandBar.tsx`, `DraftPanel.tsx`, `artifact.tsx`(sandbox iframe + 네트워크 없는 CSP),
  `quickAdd.tsx`, `motion.tsx`.
- `ui.tsx` 공용 컴포넌트: 네이티브 `<select>`·`window.confirm` 대신 `SelectMenu`·`ConfirmDialog`
  (테스트는 `test-select.ts`).

### 데스크톱 앱 (`desktop/`, Tauri v2)

`src-tauri/src/lib.rs`가 PyInstaller sidecar(`argos.desktop`)를 띄우고 8000이 답하면 창을 그 주소로 옮긴다. 창 닫기는
숨기기(메뉴 막대 상주), `⌘⇧Space`는 `/quick`. 화면 → 앱 호출은 `frontend/src/desktop.ts`로만, 허용 명령은
`build.rs` + `capabilities/default.json`. 자동 업데이트는 `update.rs`. 이름으로 불러오는 라이브러리는
`desktop/argos-server.spec`에 적어야 번들에 들어간다.

## 테스트

- `tests/conftest.py`의 `settings`는 `Settings(_env_file=None, ...)`: 개발자 `.env`를 읽지 않는다. 새 테스트도 이 픽스처를 쓴다.
- 실제 모델·Ollama·MLX·OS 명령 없이 돌아간다. conftest가 Ollama와 OS 읽기를 가짜로 바꾸고, `tests/fakes.py`에 LLM·임베딩·
  파서 가짜가 있다. 외부 서비스는 `httpx2.MockTransport`나 fake 클라이언트로.
- E2E는 저장소에 없다. 필요하면 별도 스택(백엔드 `ARGOS_PORT=8001 ARGOS_DATA_DIR=<임시 폴더>`,
  프런트 `ARGOS_BACKEND=http://127.0.0.1:8001 bunx vite --port 5174`)을 띄워 개발 DB를 건드리지 않는다.

## 화면 확인 (UI 피드백 루프)

UI를 바꾸면 테스트 통과로 끝내지 말고 실제 화면을 보고 확인한다(라이트/다크 둘 다, 디자인 캔버스와 비교).
아래 도구는 저장소에 없는 개인 환경용이다. Orca 터미널(`TERM_PROGRAM=Orca`)이고 해당 스킬이 있을 때만
쓰고, 없으면 건너뛰고 보고에 "화면 확인 못 함"이라고 적는다.

- **웹 화면**: `orca-cli` 스킬의 Orca 내장 브라우저. 개발 서버 `http://127.0.0.1:5273/argos/`(안 떠 있으면
  앱 `http://127.0.0.1:8000/`). 테마는 `orca set media --color-scheme light|dark`, 모바일은 `orca set device`.
  연 탭은 끝나면 `orca tab close --page <id>`로 닫는다.
- **일부분 자세히 보기**: `ui-crop` 스킬. `python3 .claude/skills/ui-crop/crop.py --selector '<CSS>'`가 잘린
  PNG 경로를 출력하면 그 파일을 Read한다. 데스크톱 창 스크린샷은 `crop.py <state.json> --rect x,y,w,h --scale 2`.
- **데스크톱 앱(Tauri 창·빠른 입력 창)**: `computer-use` 스킬(`orca computer ... --app app.argos.desktop`).
  Claude 내장 computer-use보다 이것을 쓴다(다른 앱을 숨기지 않고, 웹뷰 내용이 접근성 트리로 나와 요소 번호로
  조작). 창을 닫으면 숨겨지므로 `window_not_found`면 `open -b app.argos.desktop`. 앱은 사용자의 실제 데이터
  (`~/Library/Application Support/Argos`)를 쓰므로 메시지 전송·삭제·설정 변경 같은 조작은 먼저 묻는다.

## 관련 문서

- `docs/README.md`: 문서 목록과 문서 규칙
- `docs/ai-os-plan.md`: AI OS 리뉴얼 설계와 단계별 범위
- `docs/decisions.md`: 지금 유효한 결정 요약
- `experiments/`: 결정 이유·전체 결정 로그(`decision-log.md`), 실검증 기록, 디자인 시안(`experiments/README.md`)
- `docs/desktop.md`: 데스크톱 앱 (v0.3 설명이 남아 있음)
- `docs/PLAN.md`: v0.3 설계(과거 기준)
