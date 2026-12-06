# 확정된 결정

지금 유효한 결정만 주제별로 정리한다. 결정한 날짜, 이유, 버린 대안, 대체된 옛 결정, 실측 기록은
[`experiments/decision-log.md`](../experiments/decision-log.md)에 있다. 새 결정은 여기에 한 줄로 쓰고
이유와 경과는 그 로그에 날짜와 함께 남긴다.

## 스택과 개발 환경

- 백엔드: FastAPI + async SQLAlchemy + SQLite(WAL), 백그라운드 작업은 asyncio 태스크, 정적 검사는 pyright(strict)·ruff.
- 프런트엔드: React + Vite + Tailwind v4 + TanStack Query, 검사는 Biome + tsc, 테스트는 vitest. shadcn/ui는 쓰지 않는다.
- 캘린더 화면은 FullCalendar v6로 고정한다(v7은 플러그인 구조가 달라 섞어 쓸 수 없음).
- Python은 `uv`, JS는 `bun`만 쓴다.
- 마이그레이션은 Alembic으로 명시적으로 실행한다(`make dev`가 먼저 적용). 앱 시작 때 자동 실행하지 않는다.
- ID는 UUID4 문자열, 시각은 UTC로 저장하고 API도 UTC(`Z`)로 돌려준다. 종일 일정은 날짜(`start_date`/`end_date`, 끝 미포함)로만 저장한다.
- 포트: 데스크톱 앱 8000, 개발 서버 8100(API)·5273(화면). 개발 화면은 `/argos/` 아래에서 연다.
- 테스트 설정은 `.env`를 읽지 않는다(`_env_file=None`). launchd·키체인 같은 시스템 자원은 테스트에서 항상 가짜로 바꾼다.

## 쓰기 경로와 실시간 갱신

- 모든 쓰기는 `services.py`의 `_create`/`_update`/`_delete`를 거쳐 `activity_log`를 남기고, 커밋 뒤 WebSocket 이벤트를 보낸다.
  화면은 이벤트를 받으면 해당 쿼리를 다시 가져온다(데이터를 직접 합치지 않음). 재연결 때는 전부 다시 가져온다.
- 비공개 대화만 예외로 이 경로를 타지 않는다(DB·WebSocket·활동 기록·파일 없이 모델에 중계만).
- 비밀 값(토큰·암호·API 키)은 macOS 키체인에 두고 활동 기록·WebSocket·로그에 싣지 않는다.
- 삭제는 승인을 거친다. 에이전트의 삭제 도구는 승인 요청만 만들고, 사용자가 승인하면 실행한다.

## 채팅과 인박스

- 멘션 없는 일반 메시지는 인박스에만 저장하고 분류는 백그라운드에서 한다. 에이전트는 `@멘션`, `/ask`, 고정된 스레드의 답글, DM, 채팅 탭의 새 대화에서만 답한다.
- 슬래시 명령(`/task /event /note /ask /job /debate`)은 정해진 문법의 결정적 파서로 처리한다. 날짜는 모델이 아니라 파서가 정한다.
- 인박스 자동 반영은 기본 꺼짐이다(모델 확신도가 보정되지 않음).
- 분류 모델은 설정 화면에서 고른다: 이 Mac에서 직접 돌리는 MLX 모델, Ollama 채팅 모델, Ollama 판단 전용 모델(+ 제목을 다듬을 채팅 모델) 중 하나.
- 과목·프로젝트 채널의 첫 탭은 채팅이고 기존 피드는 두 번째 탭이다. 시스템·내 공간 채널은 피드 그대로다.
- `/`는 항상 오늘 화면(`/today`)으로 간다. 오늘 화면 아래 입력창(#today 채팅)이 메인 채팅이다.
- 기본 채팅은 특정 에이전트가 아니라 설정에서 고른 모델(연결·모델·추론 강도)로 Argos 하네스가 답한다.

## 에이전트(봇)

- 에이전트는 화면에서 "봇"이라고 부른다. Claude Code·Codex도 DB 행 없는 내장 모델 연결로 보여 준다.
- Argos 네이티브 하네스가 기본 실행기다. 권한 모드 기본값은 `auto_edit`, 채널별로 바꿀 수 있고 실행 당시 값을 기록한다.
- 툴 승인은 기존 `approval` 행을 재사용하고, 승인 대기 중에는 실행 시간 제한을 멈추며 잡은 동시 실행 슬롯을 돌려준다. 24시간(설정) 지나면 거절한다.
- 파일 도구는 허용 루트(채널 작업 폴더, Argos 워크스페이스, 잡 폴더, 채널 프로젝트 폴더, 연결한 로컬 폴더) 밖이면 승인해도 거부한다. 덮어쓰는 파일은 먼저 백업한다.
- `web_fetch`는 공개 IP의 http(s)만, 리다이렉트마다 다시 검사한다(SSRF 방어).
- `ask_agent`로 다른 에이전트를 부를 때 깊이는 2까지, 호출 체인에 있는 에이전트는 다시 부를 수 없다.
- 플러그인은 `data_dir/plugins/*.py`에서 시작 때 읽는다. 코어 툴 이름은 덮어쓸 수 없고 실패한 플러그인은 등록한 툴을 모두 되돌린다.
- Claude는 Claude Agent SDK, Codex는 `codex app-server`(전용 `CODEX_HOME`), Hermes는 게이트웨이 Responses API로 연결한다. 사용자의 `~/.claude`·`~/.codex`·`~/.hermes` 설정은 바꾸지 않는다.
- 코딩 잡과 코딩 모드는 허용 목록 안의 작업 폴더에서만, 편집은 그 폴더 경로 규칙으로만 허용한다.
- 기억은 `memory` 표에 두고 기본 어시스턴트는 메인 기억, 다른 에이전트는 각자 범위를 쓴다(`remember`/`recall` 툴).

## 모델 연결

- 모델 연결은 여러 개 등록한다. 종류는 Ollama, OpenAI 호환, Anthropic, Google(Gemini API 키), 그리고 내장 "이 Mac (MLX)"·Claude Code·Codex.
- AI OS 리뉴얼(`feat/ai-os-renewal`)은 9개 핵심 기능(LLM 라우터, 글로벌 Command Bar, Process Manager, Undo/Audit Ledger, Resource Budgets, Durable Event Bus + 자동화, Connector 모듈화 + Web Push, Docling + Hybrid RAG, Opt-in OS Perception + Dynamic Canvas)을 4단계로 구현하며, 기존 결합 코드는 무리하게 삭제하지 않고 동결·승격한다([ai-os-plan.md](ai-os-plan.md)).
- 연결 위치(이 기기 / 내 네트워크 / 클라우드)는 주소로 계산하고, 사용자는 더 엄격하게만 표시할 수 있다.
- 비공개 대화와 주기적 제안 자동 실행은 이 기기·내 네트워크 모델에서만 켜진다.
- 모델을 정하지 않은 에이전트는 분류기와 같은 연결일 때만 분류기의 채팅 모델을 빌린다(로컬 모델 이름을 다른 서버로 보내지 않음).
- MLX 모델은 고정한 리비전만 내려받고, 체크섬과 크기가 맞는 파일이 모두 있어야 "받음"으로 본다.

## 캘린더

- iCloud CalDAV는 모든 캘린더를 읽고 Argos가 만든 캘린더(`Argos`, 영역별 `Argos · 영역`)에만 쓴다. 반복 일정은 읽기 전용이다.
- 다른 캘린더 일정의 채널은 캘린더에 쓰지 않고 Argos 쪽 덧씌움(`event_channel`)에 둔다. 그래서 채널 변경은 항상 허용된다.
- 칸반 마감은 앱이 원본인 단방향으로 캘린더에 올리고, 제목은 할 일 제목 그대로다.
- 10분 폴링 + 앱에서 바꾸면 3초 뒤 동기화. ICS 구독 피드는 iCloud와 겹치는 항목을 뺀다.
- 에이전트의 일정 만들기는 같은 시간대에 같은(비슷한) 제목 일정이 있으면 거절하고, `force=true`일 때만 만든다.

## 옵시디언 볼트

- 볼트와 데일리 노트 폴더는 설정·옵시디언 설정(읽기 전용)으로 찾고, 과목 폴더는 사용자가 채널마다 정한다.
- 노트 수정은 블록 ID 추가와 체크 표시 바꾸기 두 가지뿐이다. 읽은 뒤 파일이 바뀌었으면 중단하고, 수정 전에 백업하고, 원자적으로 바꾼다.
- 제목·마감은 노트가 원본이다. 앱에서 지운 할 일은 노트 줄을 그대로 둔다.

## LMS

- 기본 연결은 Canvas 개인 액세스 토큰(키체인)으로 서버가 15분마다 읽는 방식이다. 브라우저 확장은 설정에서 접힌 대안이다.
- 토큰은 설정한 주소의 `/api/v1/`로만, GET만, 리다이렉트를 따르지 않는다.
- 과목 이름은 학교별 문자열이 아니라 형태 규칙으로 정리하고, 사용자가 바꾼 이름은 건드리지 않는다.
- 알림은 `lms_notice`로 구조화하고 긴 알림만 분류기 채팅 모델로 요약한다. 원문당 재시도는 5번까지.
- 과목 채널 대화에는 그 과목의 공지·과제를 관련도순으로 골라 컨텍스트에 넣는다.

## 알림과 오늘 화면

- 알림은 앱 안 목록 + macOS 알림 + (설정 시) `hermes send` 메신저. 아침 요약은 기본 꺼짐, 정오 이후엔 그날 건너뛴다.
- 오늘 화면은 브리핑 컴패니언 시안을 따른다: 브리핑, 하루 띠, 먼저 해 둔 일, 같이 정할 일, 기억. 문장은 DB에서 고정 틀로 만들고 LLM을 부르지 않는다.
- 제안 카드는 보여 준 상태의 지문(`token`)이 맞을 때만 수락·되돌리기를 받는다.
- 주기적 제안 생성은 읽기 전용 스냅샷에서 최대 3개를 만들고 48시간 뒤 만료한다.

## 데스크톱 앱과 배포

- Tauri v2 + PyInstaller(onedir) 서버, ad-hoc 서명. 데이터는 `~/Library/Application Support/Argos`.
- 창을 닫으면 숨기고 메뉴 막대에 남는다. 빠른 입력은 `⌘⇧Space`.
- 자동 업데이트는 GitHub Releases. 릴리스 노트와 앱의 "새 기능"은 `CHANGELOG.md` 섹션 하나를 원본으로 쓴다.
- 앱 삭제는 휴지통으로 옮긴다(영구 삭제 안 함).
- 폰에서 열기는 Tailscale serve(tailnet 전용) + 허용한 Tailscale 계정 목록. funnel은 쓰지 않는다.
- 소개 사이트는 `site/`, `.github/workflows/pages.yml`이 GitHub Pages로 배포한다.

## AI OS 커널 (단계 0: 커널과 얇은 셸, `feat/ai-os-renewal`)

- 모든 쓰기는 `services._create/_update/_delete`를 거쳐 같은 트랜잭션에 `event_log`(before/after 스냅샷, 시각은 UTC ISO)를 남기고, 커밋 뒤 `/ws`로 `object.*`를 보낸다. `event_log.seq`는 `AUTOINCREMENT`라 재사용되지 않고, `GET /api/v1/events-log?after_seq=N`이 놓친 이벤트를 오래된 순으로 다시 준다.
- 되돌리기(`POST /api/v1/events-log/{id}/undo`)는 새 `event_log` 줄로 기록되고(되돌리기도 되돌릴 수 있음), 그 뒤 객체가 바뀌었으면(`updated_at` 제외 비교) 409로 거절한다.
- 영역(`space`) 삭제는 할 일·일정·메시지가 남아 있으면 409(외래 키 RESTRICT, 연쇄 삭제는 되돌릴 수 없어서). `system` 영역(#today)은 삭제 불가(422).
- 백그라운드 작업은 모두 `JobSupervisor`로 시작하고, 종료 때 취소·대기한 뒤 `engine.dispose()`.
- 쓰기(`services.create/update/delete/undo`)는 읽기 전에 `write_lock`(SQLite `BEGIN IMMEDIATE`)을 잡고 행을 새로 읽는다(`populate_existing`). 그래서 before 스냅샷과 되돌리기 검사가 다른 세션의 커밋을 놓치지 않는다.
- API 오류는 `{"detail", "code"}`. 화면은 `code`(없으면 상태 코드)로 한국어 문구를 고르고 영어 `detail`은 보여 주지 않는다(`frontend/src/api.ts`의 `errorText`).
- 일정은 시간 일정(`starts_at`/`ends_at`)과 종일 일정(`start_date`/`end_date`) 필드를 섞을 수 없다. `exdates`는 ISO 날짜·시각 또는 iCal `YYYYMMDD`/`YYYYMMDDTHHMMSSZ`를 받아 v0.3 형식(종일은 날짜, 시간 일정은 UTC 시각)으로 저장하고, 종류가 안 맞으면 422.
- `/ws`는 Origin이 없거나(브라우저가 아닌 클라이언트) 루프백(`localhost`·`127.0.0.1`·`[::1]`)이거나 `ARGOS_WS_ALLOWED_ORIGINS`에 있을 때만 연결(그 밖은 1008로 거절). Host 헤더는 믿지 않는다(DNS 리바인딩). 폰에서 tailscale serve로 열려면 그 주소(`https://<기기>.<tailnet>.ts.net`)를 설정에 넣는다.
- 기본 DB는 `data/argos-os.db`(v0.3의 `argos.db`와 다른 파일). 앱 시작과 `alembic upgrade` 모두 v0.3 스키마(`channel` 테이블)가 보이면 아무것도 쓰지 않고 멈춘다. 검사는 `make_engine`이 엔진을 만들기 전에 읽기 전용(`immutable=1`)으로 한다. 경로는 심볼릭 링크를 풀어서 본다(SQLite는 `-wal`을 링크 대상 옆에 둠). 본 파일만으로 판단이 안 되면(표가 아직 `-wal`에만 있음) 임시 복사본을 연다. 거부할 때 본 파일·`-wal`·`-shm`은 한 바이트도 바뀌지 않는다(`db.refuse_legacy_database`, `LegacyDatabaseError`).
- `JobSupervisor`는 작업마다 한 번만 취소한다(`cancel()`과 `stop()`이 같은 기록을 씀). `stop()`은 끝날 때까지 기다리고 정리 코드를 다시 끊지 않는다(`grace`초마다 경고).
- 화면은 `/ws`가 처음 연결될 때도 모든 쿼리를 오래된 것으로 표시하고, 진행 중인 요청을 취소(`cancelQueries`)한 뒤 보이는 쿼리를 다시 받는다(첫 HTTP 로드와 연결 사이의 쓰기를 놓치지 않게).
- `make app`/`make release`는 데스크톱 셸을 다시 만들 때까지 안내 문구와 함께 실패한다.
- 프런트엔드 라우터는 React Router v7(`react-router@7`), 테스트 HTTP 클라이언트는 `httpx2`(Starlette가 `httpx` 사용을 경고).

## AI OS 런타임·라우터·예산 (단계 1: 런타임과 네이티브 하네스, `feat/ai-os-renewal`)

- 모델 연결은 `model_provider` 행(종류 `openai`·`ollama`·`anthropic`·`mlx_local`·`claude_code`·`codex`). API 키는 키체인(`keychain.py`, 서비스 이름 `Argos`, 테스트는 `ARGOS_SECRET_BACKEND=memory`)에만 두고, 환경 변수 `ANTHROPIC_API_KEY`·`OPENAI_API_KEY`는 읽지 않으며 Claude Code·Codex CLI를 띄울 때 환경에서 지운다.
- 위치(이 기기/내 네트워크/클라우드)는 쓸 때마다 종류와 현재 주소로 계산한다(저장된 `locality` 열은 화면 표시용, `providers.LocalityProbe`). Ollama 모델은 서버의 `/api/tags`가 그 서버에서 도는 모델(`remote_host` 없음)로 보여 줄 때만 로컬이고, `remote_host`가 있거나 이름이 `*-cloud`·`*:cloud`이거나 목록에 없거나(별칭 포함) 서버에 묻지 못하면 클라우드로 본다(실패는 닫힘, 목록은 60초 캐시, 못 받은 목록은 다음에 바로 다시 물음). 러너는 실행 직전에 다시 확인해 그새 클라우드가 된 연결로 로컬 전용 턴을 돌리지 않는다.
- 라우터는 교체 가능한 어댑터(`router.py`): Tev1(기본, 작은 로컬 판단 모델), 직접 고른 모델(JSON 답), 규칙 기반. Tev1은 글을 쓰지 못해 질문(단계·민감 여부·도구 필요)마다 글자 보기 하나를 고른다: Ollama 연결은 `/v1/systemone` 한 번, 그 밖(앱 안 MLX, OpenAI 호환)은 모델 카드의 판단 지시문 + JSON 과제로 질문마다 한 턴. 설정은 `app_setting`의 `router` 키, 화면에서 바꾸면 바로 저장한다.
- 라우터 불변식: 모델을 직접 고르면 라우터를 건너뛰되 `source: "pinned"`로 남기고, 보호 규칙은 그대로 받는다(클라우드 모델이면 비공개 스페이스 403 `private_cloud_blocked`, 민감한 내용 403 `sensitive_cloud_blocked`, 예산 초과 429, 다른 모델로 몰래 바꾸지 않음). 라우터 모델이 시간 초과(`ARGOS_ROUTER_TIMEOUT`, 기본 8초)·알 수 없는 답·오류면 규칙으로 대신 정한다(`source: "fallback"`). 비공개 스페이스(`space.private`)와 민감한 내용(규칙의 낱말 검사를 어떤 모델보다 먼저)은 클라우드 모델로 가지 않고, 클라우드 라우터 모델에 보내지도 않는다(결정의 `local_only`).
- 예산(`budget_policy`, 전체·스페이스·봇 범위): 클라우드 호출마다(라우터 호출, 툴 루프의 매 단계 포함) 그 자리에서 `agent_run.cloud_tokens`·`cost_usd`에 더하고(클라우드 라우터 호출은 턴과 따로 `kind="router"` 행에 써서 턴이 거절돼도 남고, `GET /runs`에는 `kind="turn"`만), Tev1의 질문마다 호출 전에 한도를 본다. 사용량을 알려 주지 않는 원격 Ollama `/v1/systemone`은 클라우드 한도가 하나라도 있으면 쓰지 않고 규칙으로 정한다. `agent_run.space_id`는 `ON DELETE SET NULL`이라 계량 행만 남은 빈 스페이스도 지울 수 있고 사용량은 전체 합계에 남는다. 토큰은 그날 자정부터, 비용은 그달 1일부터(연결별 `config_json.prices` 1M 토큰당 가격) 센다. 클라우드 호출 전마다 한도를 다시 보고 넘었으면 run을 `budget_exceeded`로 멈춘다. 한도를 넘은 클라우드 턴은 빠른 로컬 모델로 바꾸고 `budget.downgraded`를 보내며, 로컬 모델이 없으면 429 `budget_exceeded`. 한도 0은 "클라우드 쓰지 않음"이다.
- `agent_run`·`agent_run_step`은 실행 기록(텔레메트리)이라 `services`를 거치지 않고 `event_log`에도 남기지 않는다. 답 메시지·승인·연결·예산·설정은 `services`로 쓴다.
- 클라우드 모델 run은 비공개 스페이스를 못 본다: 앞선 로컬 전용 턴(사용자 메시지와 그 답)과 규칙상 민감한 사용자 메시지는 대화 기록에서 빼고, 도구 목록에서 비공개 스페이스를 빼며 그 안의 id는 403 `private_space`로 거절한다. 쓰기 도구는 이 검사와 쓰기를 한 쓰기 잠금(`write_lock`, 중첩 가능) 안에서, 목록 도구는 `space.private = false` 조인을 읽는 쿼리 자체에 넣어 그사이 스페이스가 비공개로 바뀌어도 새지 않는다.
- 툴 권한 `decide()`: `ask`는 쓰기도 승인, `auto_edit`(기본)는 삭제만 승인, `full_auto`도 삭제는 항상 `approval` 행(`action="tool"`, `run_id`)을 만든다. run은 프로세스 안 future + 5초 DB 재확인으로 기다리고, 기다리는 동안 동시 실행 슬롯(`max_concurrent_jobs`)을 돌려준다. 시간 초과·취소·재시작 때 남은 툴 승인은 `expired`(사용자 결정과 같은 쓰기 잠금 안에서 `pending`일 때만, 먼저 내린 승인·거절을 덮지 않음). 슬롯은 run이 실제로 잡고 있을 때만 돌려준다.
- 실행은 `JobSupervisor` 작업으로 돌고 `/ws`로 `agent.token|step|status|done|error`를 보낸다. 앱 안 MLX 모델은 하나만 올린다: 불러오기와 생성이 한 잠금 안에서 하나씩 돌고, 호출한 쪽이 취소돼도 스레드가 끝날 때까지 잠금을 놓지 않고, 차례를 기다리던 호출이 취소되면 잠금 전후·스레드 안에서 취소 표시를 보고 모델을 불러오지 않고 끝난다. 유휴 시간(기본 1분)이 지나면 타이머 작업(`kind="timer"`)이 내린다. 타이머는 화면의 "실행 중" 수에 넣지 않는다.
- 단계 1의 Claude Code·Codex 어댑터는 텍스트 답만(툴 없이, `--tools ""`·`--sandbox read-only`). Anthropic은 `messages.stream()`, OpenAI 호환은 `chat.completions` 스트리밍.
- Alembic(SQLite)은 마이그레이션 동안 외래 키를 끄고(batch 모드가 다른 행이 가리키는 표를 다시 만들 수 있게) 커밋 전에 `PRAGMA foreign_key_check`로 전체를 검사한다. 드라이버 자동 트랜잭션 대신 명시적 `BEGIN` + `transactional_ddl`이라 실패한 실행은 DDL까지 통째로 되돌아간다(`alembic/env.py`).
- `SelectMenu`는 항상 아래로 열린다(화면 아래쪽에서 잘릴 수 있음, 필요해지면 위치 계산 추가).
- UI는 [`design-system.md`](design-system.md)의 모든 배치·부품을 그대로 따르지 않고 핵심 요소와 메인 컬러 토큰만 따른다. 3D 모델(마스코트)은 지금 넣지 않는다.

## 문서

- `docs/`에는 지금 유효한 결정·구조·안내만, 이유·실험·검증 기록·옛 설계안은 `experiments/`에 둔다([`README.md`](README.md)).
- 문서에는 `Phase 15a`, `P1`, `가안 A` 같은 코드 이름만 쓰지 않고 무엇인지 바로 알 수 있는 이름을 함께 쓴다.
