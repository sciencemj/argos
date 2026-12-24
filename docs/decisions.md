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

- 모델 연결은 여러 개 등록한다. 종류는 Ollama, OpenAI 호환, Anthropic, Google(Gemini API 키), 그리고 내장 "이 Mac (MLX)"·Claude Code·Codex, 그리고 Strata(따로 설치한 로컬 서버, 기본 `http://127.0.0.1:8080/v1`, 켜진 모델 조회·생각 깊이).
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
- 쓰기(`services.create/update/delete/undo`)는 읽기 전에 `write_lock`(SQLite `BEGIN IMMEDIATE`)을 잡고 행을 새로 읽는다(`populate_existing`). 그래서 before 스냅샷과 되돌리기 검사가 다른 세션의 커밋을 놓치지 않는다. 잠금은 중첩되고, 가장 바깥 잠금이 끝날 때 그 안의 모든 쓰기를 한 번에 커밋한 뒤에야 WS 이벤트를 보낸다(실패하면 전부 롤백, 이벤트 없음). 예: 승인된 MCP 삭제와 승인의 `executed` 표시는 한 트랜잭션.
- API 오류는 `{"detail", "code"}`. 화면은 `code`(없으면 상태 코드)로 한국어 문구를 고르고 영어 `detail`은 보여 주지 않는다(`frontend/src/api.ts`의 `errorText`).
- 일정은 시간 일정(`starts_at`/`ends_at`)과 종일 일정(`start_date`/`end_date`) 필드를 섞을 수 없다. `exdates`는 ISO 날짜·시각 또는 iCal `YYYYMMDD`/`YYYYMMDDTHHMMSSZ`를 받아 v0.3 형식(종일은 날짜, 시간 일정은 UTC 시각)으로 저장하고, 종류가 안 맞으면 422.
- `/ws`는 Origin이 없거나(브라우저가 아닌 클라이언트) 루프백(`localhost`·`127.0.0.1`·`[::1]`)이거나 `ARGOS_WS_ALLOWED_ORIGINS`에 있을 때만 연결(그 밖은 1008로 거절). Host 헤더는 믿지 않는다(DNS 리바인딩). 폰에서 tailscale serve로 열려면 그 주소(`https://<기기>.<tailnet>.ts.net`)를 설정에 넣는다.
- 기본 DB는 `data/argos-os.db`(v0.3의 `argos.db`와 다른 파일). 앱 시작과 `alembic upgrade` 모두 v0.3 스키마(`channel` 테이블)가 보이면 아무것도 쓰지 않고 멈춘다. 검사는 `make_engine`이 엔진을 만들기 전에 읽기 전용(`immutable=1`)으로 한다. 경로는 심볼릭 링크를 풀어서 본다(SQLite는 `-wal`을 링크 대상 옆에 둠). 본 파일만으로 판단이 안 되면(표가 아직 `-wal`에만 있음) 임시 복사본을 연다. 거부할 때 본 파일·`-wal`·`-shm`은 한 바이트도 바뀌지 않는다(`db.refuse_legacy_database`, `LegacyDatabaseError`).
- `JobSupervisor`는 작업마다 한 번만 취소한다(`cancel()`과 `stop()`이 같은 기록을 씀). `stop()`은 끝날 때까지 기다리고 정리 코드를 다시 끊지 않는다(`grace`초마다 경고).
- 화면은 `/ws`가 처음 연결될 때도 모든 쿼리를 오래된 것으로 표시하고, 진행 중인 요청을 취소(`cancelQueries`)한 뒤 보이는 쿼리를 다시 받는다(첫 HTTP 로드와 연결 사이의 쓰기를 놓치지 않게).
- `make app`/`make release`는 데스크톱 셸을 다시 만들 때까지 안내 문구와 함께 실패한다.
- 프런트엔드 라우터는 React Router v7(`react-router@7`), 테스트 HTTP 클라이언트는 `httpx2`(Starlette가 `httpx` 사용을 경고).

## AI OS 런타임·라우터·예산 (단계 1: 런타임과 네이티브 하네스, `feat/ai-os-renewal`)

- 모델 연결은 `model_provider` 행(종류 `openai`·`ollama`·`anthropic`·`mlx_local`·`claude_code`·`codex`·`strata`). API 키는 키체인(`keychain.py`, 서비스 이름 `Argos`, 테스트는 `ARGOS_SECRET_BACKEND=memory`)에만 두고, 환경 변수 `ANTHROPIC_API_KEY`·`OPENAI_API_KEY`는 읽지 않으며 Claude Code·Codex CLI를 띄울 때 환경에서 지운다.
- 프로바이더는 한 번만 등록하고 모델은 쓸 때 고른다. `model_provider.model_id`는 기본 모델(라우터·봇이 모델을 따로 정하지 않았을 때)이고, 모델 목록은 저장하지 않고 그때그때 묻는다(`model_list.py`, 화면 캐시 1분): 등록 화면은 `POST /providers/models`(저장 전 주소·키), 저장된 연결은 `GET /providers/{id}/models`(기본 모델이 맨 앞, 못 불러오면 기본 모델만 + `error`). 출처는 OpenAI 호환·Strata `GET /models`, Ollama `/api/tags`, Anthropic `GET /v1/models`, 앱 안 MLX는 받아 둔 대화 모델, Codex는 `codex debug models`, Claude Code는 목록 명령이 없어 별칭(`opus`·`sonnet`·`haiku`·`fable`). 임베딩·음성·이미지처럼 대화할 수 없는 이름은 목록에서 빼고, 빠진 이름은 설정에서 직접 적을 수 있다. 가격(`config_json.prices`)은 모델별로 적고 없으면 `*`(모든 모델)을 쓴다.
- 채팅 입력창의 모델 메뉴(`modelPicker.tsx`)는 켜진 모든 연결의 모델을 연결별로 묶어 검색과 함께 보여 준다. 고른 모델은 스페이스별로 이 기기에만 기억하고(`localStorage`의 `argos.model.<스페이스 id>`), 메시지에 `provider_id`·`model_id`로 붙어 봇의 모델보다 우선한다. 맨 위는 "모델 자동"(봇에 연결이 있으면 "봇 모델"). 기억한 연결이 꺼졌거나 그 모델이 없어졌거나, 비공개 스페이스인데 클라우드 모델이면 자동으로 돌아간다. 비공개 스페이스에서는 클라우드 연결에 목록도 묻지 않는다.
- 위치(이 기기/내 네트워크/클라우드)는 쓸 때마다 종류와 현재 주소로 계산한다(저장된 `locality` 열은 화면 표시용, `providers.LocalityProbe`). Ollama 모델은 서버의 `/api/tags`가 그 서버에서 도는 모델(`remote_host` 없음)로 보여 줄 때만 로컬이고, `remote_host`가 있거나 이름이 `*-cloud`·`*:cloud`이거나 목록에 없거나(별칭 포함) 서버에 묻지 못하면 클라우드로 본다(실패는 닫힘, 목록은 60초 캐시, 못 받은 목록은 다음에 바로 다시 물음). 러너는 실행 직전에 다시 확인해 그새 클라우드가 된 연결로 로컬 전용 턴을 돌리지 않는다.
- 라우터는 교체 가능한 어댑터(`router.py`): Tev1(기본, 작은 로컬 판단 모델), 직접 고른 모델(JSON 답), 규칙 기반. Tev1은 글을 쓰지 못해 질문(단계·민감 여부·도구 필요)마다 글자 보기 하나를 고른다: Ollama 연결은 `/v1/systemone` 한 번, 그 밖(앱 안 MLX, OpenAI 호환)은 모델 카드의 판단 지시문 + JSON 과제로 질문마다 한 턴. 설정은 `app_setting`의 `router` 키, 화면에서 바꾸면 바로 저장한다.
- 라우터 불변식: 모델을 직접 고르면 라우터를 건너뛰되 `source: "pinned"`로 남기고, 보호 규칙은 그대로 받는다(클라우드 모델이면 비공개 스페이스 403 `private_cloud_blocked`, 민감한 내용 403 `sensitive_cloud_blocked`, 예산 초과 429, 다른 모델로 몰래 바꾸지 않음). 라우터 모델이 시간 초과(`ARGOS_ROUTER_TIMEOUT`, 기본 8초)·알 수 없는 답·오류면 규칙으로 대신 정한다(`source: "fallback"`). 비공개 스페이스(`space.private`)와 민감한 내용(규칙의 낱말 검사를 어떤 모델보다 먼저)은 클라우드 모델로 가지 않고, 클라우드 라우터 모델에 보내지도 않는다(결정의 `local_only`).
- 예산(`budget_policy`, 전체·스페이스·봇 범위): 클라우드 호출마다(라우터 호출, 툴 루프의 매 단계 포함) 그 자리에서 `agent_run.cloud_tokens`·`cost_usd`에 더하고(클라우드 라우터 호출은 턴과 따로 `kind="router"` 행에 써서 턴이 거절돼도 남고, `GET /runs`에는 `kind="turn"`만), Tev1의 질문마다 호출 전에 한도를 본다. 사용량을 알려 주지 않는 원격 Ollama `/v1/systemone`은 클라우드 한도가 하나라도 있으면 쓰지 않고 규칙으로 정한다. `agent_run.space_id`는 `ON DELETE SET NULL`이라 계량 행만 남은 빈 스페이스도 지울 수 있고 사용량은 전체 합계에 남는다. 토큰은 그날 자정부터, 비용은 그달 1일부터(연결별 `config_json.prices` 1M 토큰당 가격) 센다. 클라우드 호출 전마다 한도를 다시 보고 넘었으면 run을 `budget_exceeded`로 멈춘다. 한도를 넘은 클라우드 턴은 빠른 로컬 모델로 바꾸고 `budget.downgraded`를 보내며, 로컬 모델이 없으면 429 `budget_exceeded`. 한도 0은 "클라우드 쓰지 않음"이다.
- `agent_run`·`agent_run_step`은 실행 기록(텔레메트리)이라 `services`를 거치지 않고 `event_log`에도 남기지 않는다. 답 메시지·승인·연결·예산·설정은 `services`로 쓴다.
- 클라우드 모델 run은 비공개 스페이스를 못 본다: 앞선 로컬 전용 턴(사용자 메시지와 그 답)과 규칙상 민감한 사용자 메시지는 대화 기록에서 빼고, 도구 목록에서 비공개 스페이스를 빼며 그 안의 id는 403 `private_space`로 거절한다. 쓰기 도구는 이 검사와 쓰기를 한 쓰기 잠금(`write_lock`, 중첩 가능) 안에서, 목록 도구는 `space.private = false` 조인을 읽는 쿼리 자체에 넣어 그사이 스페이스가 비공개로 바뀌어도 새지 않는다.
- 툴 권한 `decide()`: `ask`는 쓰기도 승인, `auto_edit`(기본)는 삭제만 승인, `full_auto`도 삭제는 항상 `approval` 행(`action="tool"`, `run_id`)을 만든다. run은 프로세스 안 future + 5초 DB 재확인으로 기다리고, 기다리는 동안 동시 실행 슬롯(`max_concurrent_jobs`)을 돌려준다. 시간 초과·취소·재시작 때 남은 툴 승인은 `expired`(사용자 결정과 같은 쓰기 잠금 안에서 `pending`일 때만, 먼저 내린 승인·거절을 덮지 않음). 슬롯은 run이 실제로 잡고 있을 때만 돌려준다.
- 실행은 `JobSupervisor` 작업으로 돌고 `/ws`로 `agent.token|step|status|done|error`를 보낸다. 앱 안 MLX 모델은 하나만 올린다: 불러오기와 생성이 한 잠금 안에서 하나씩 돌고, 호출한 쪽이 취소돼도 스레드가 끝날 때까지 잠금을 놓지 않고, 차례를 기다리던 호출이 취소되면 잠금 전후·스레드 안에서 취소 표시를 보고 모델을 불러오지 않고 끝난다. 유휴 시간(기본 5분)이 지나면 타이머 작업(`kind="timer"`)이 내린다. 타이머는 화면의 "실행 중" 수에 넣지 않는다.
- 앱 안 MLX 대화는 읽은 내용의 K/V 캐시를 두 곳(도구·시스템 프롬프트 끝, 직전 프롬프트 끝)에 남긴다(`prompt_memo.py`, 1024토큰 이상만). 라우터·임베딩 모델로 바꿔도 남고, 유휴 내리기와 모델 삭제 때 지운다. 지금 시각은 시스템 프롬프트가 아니라 마지막 사용자 메시지 뒤에 붙인다. 8192토큰 이상이면 일반 층의 K/V를 8비트로 줄인다(미끄러지는 창 층과 머리 크기가 64의 배수가 아닌 모델은 그대로). 모델 목록은 가중치가 메모리의 45%를 넘으면 빠듯함, 70%를 넘으면 어려움을 알리고 막지는 않는다.
- 입력창의 "생각" 선택(봇 선택 옆, `MessageIn.effort`, 입력창 상태로만 기억)은 모델이 받는 것만 보인다: 앱 안 MLX는 설치된 채팅 템플릿에 `enable_thinking`이 있을 때만 켬/끔(Qwen3.5·LFM·Gemma 4, 템플릿이 받는 생각 단계 값이 없어 단계는 없음), Strata는 안 함·낮게·보통·높게(`reasoning_effort`), Claude Code는 `--effort` low~max, Codex는 `--effort` low·medium·high(공식 문서는 단계를 모델에 맡겨 흔한 셋만). 그 밖(Ollama·OpenAI 호환·Anthropic)은 모델마다 받는 값이 달라 내놓지 않는다. 연결별 목록은 `ProviderOut.efforts`, 연결을 정한 봇은 봇의 모델(덮어쓴 모델 포함) 기준 `BotOut.efforts`(둘 다 `efforts_for`), 라우터가 고른 모델이 받을 때만 `RouteDecision.effort`에 남겨 적용하고 답의 배지에 보인다. "생각 기본"은 연결에 정해 둔 대로. 앱 안 MLX는 기본 꺼짐이고 라우터·받아쓰기 정리는 항상 끈다. `enable_thinking`은 늘 명시한다(빼면 mlx-lm이 켠다). 생각 내용은 중첩까지 세어 마커(mlx-lm이 어휘에서 읽은 `<think>`/`</think>`, Gemma `<|channel>thought`/`<channel|>`)로 걸러 보이지도 저장되지도 않고, 생각(한 번의 생성에서 여러 블록을 모두 합쳐)이 강제 마무리(Qwen 문서의 마무리 문장, 열린 블록마다 끝 마커)까지 2048토큰을 넘기 전에 닫고 그 뒤로는 생각을 다시 열지 못하게 해 답에 4096토큰을 남긴다. 캐시는 토큰 앞부분이 같을 때만 다시 쓰므로 켬/끔을 바꿔도 맞다.
- 앱 안 MLX 대화·라우터 모델은 고른 목록(`mlx_models.py`의 `CHAT_CATALOG`: 대화 Qwen3.5-4B(추천)·Qwen3.5-2B·[Ornith 1.5 9B](https://huggingface.co/ornith-ai/Ornith-1.5-9B-MLX-4bit)·Gemma 4 12B QAT·Phi-4-mini-instruct·LFM3-1.7B·LFM3-VL-2B, 라우터 Tev1-0.8B·Tev1-4B)만 설정 → 모델 · 라우터의 "앱 안 MLX 모델"에서 받고 지운다(`GET /mlx/models`, `POST /mlx/models/{key}/download`, `DELETE /mlx/models/{key}`). 받기·검증·취소는 임베딩 모델과 같은 엔진(`MlxDownloads`)이고 폴더는 `<모델 저장 위치>/mlx/<key>`. "기본 모델로 사용"·"라우터로 사용"(`POST /mlx/models/{key}/use`)은 모든 앱 안 모델이 같이 쓰는 `mlx_local` 연결 하나(`이 Mac`)를 만들거나 다시 켜고, 대화 모델이면 그 연결의 기본 모델로, 라우터 모델이면 라우터를 Tev1 어댑터 + 그 연결·모델로 바꾼다. 켜진 연결의 기본 모델이거나 라우터·단계·봇이 가리키는 모델은 지울 수 없고(409 `mlx_in_use`), 받는 중이면 409 `mlx_downloading`. 받아 둔 목록 저장소를 쓰는 연결은 검증한 로컬 폴더에서 불러온다(`MlxLocalRuntime.resolve`). `mlx-lm`은 기본 의존성(플랫폼 표시로 Apple Silicon Mac에만 설치, Linux CI는 건너뜀)이고 없거나 다른 기기면 이유를 보여 주고 받기·사용을 막는다. mlx-lm이 못 읽는 구조(LFM3·LFM3-VL)는 `mlx-vlm`(기본 의존성, 데스크톱 번들 포함)으로 가중치를 읽고 토크나이저(채팅 템플릿·생각 마커·도구 형식)는 mlx-lm으로 읽어, 언어 부분을 mlx-lm 모델처럼 불러 같은 생성·프롬프트 캐시·생각 닫기·도구 해석을 쓴다(`runtime._vlm_load`). 이 경우 K/V 캐시는 mlx-vlm 종류라 8비트로 줄이지 않는다. LFM3-1.7B는 v0.3이 받은 리비전(`91f3408`)에 고정해 그때 받은 폴더를 그대로 쓴다.
- 앱 안 MLX 대화 모델의 양자화 판(`ChatModel.family`·`variant`): 같은 모델의 MLX 판(4비트·8비트, Gemma 4 12B는 4비트·QAT 혼합 4비트·8비트; Ornith 1.5 9B는 Ornith가 낸 MLX 4비트·8비트, 6비트는 다른 모델처럼 뺌)은 각자 고정 리비전·크기·체크섬을 가진 목록 항목이고 폴더도 따로(`<모델 저장 위치>/mlx/<key>`)라 여러 판을 받아 두고 판마다 지운다. 기존 키·저장소(예: `gemma-4-12b` = QAT OptiQ 4비트)는 그대로라 받은 폴더와 연결이 계속 맞는다. 화면은 모델마다 한 줄에 판 고르기를 두고, 추천(`mlx_models.recommended`)은 메모리에 여유 있게 들어가는(`fit` = `ok`) 가장 품질 높은 판, 없으면 가장 작은 판. 직접 돌려 보지 않은 판은 `verified=False`로 표시한다(같은 구조·일반 affine 양자화). 앱 안 엔진은 **MLX만** 쓰고 GGUF(llama.cpp)는 넣지 않는다.
- 사진 붙이기(앱 안 MLX 비전 모델만): 입력창의 사진 버튼·붙여 넣기·끌어다 놓기로 한 메시지에 4장까지. 사진은 `POST /images`(20MB, 4천만 화소까지)로 올리면 Pillow로 열리는 PNG·JPEG·WebP·GIF만 받아 JPEG로 다시 저장한다(EXIF·위치 등 메타데이터 제거, 긴 변 2048px, `data_dir/images/<id>.jpg`, `images.py`). 메시지는 `message.images_json`에 id만 둔다. 사진을 읽는 모델 = 설정 폴더에 `vision_config`가 있는 앱 안 모델(Qwen3.5, Gemma 4, LFM3-VL; Phi·LFM3-1.7B·Tev1은 아님)이고 `mlx-vlm`이 있어야 한다(`runtime.takes_images`, 연결·봇의 `images`). 입력창은 고른 봇의 모델이, 자동이면 켜진 연결 중 하나가 사진을 읽을 때만 사진 버튼을 보이고, 못 읽으면 붙인 사진을 버리지 않고 이유를 말한다. 서버는 사진이 있는 턴을 사진을 읽는 앱 안 모델로만 보낸다: 라우터가 고른 모델이 못 읽으면 켜진 앱 안 비전 연결로 바꾸고, 직접 고른 모델이거나 그런 연결이 없으면 409 `images_unsupported`. 사진은 클라우드·네트워크 모델에 절대 가지 않고, 그런 모델이 나중에 그 대화를 이어받으면 "사진이 있었지만 볼 수 없다"는 표시만 받는다. 실행은 같은 폴더를 비전 부분까지 불러(`<폴더>#vision`, 모델은 여전히 하나) mlx-vlm의 생성으로 돌리고, 도구 형식·생각 마커·생각 강제 닫기는 글 경로와 같다. 사진이 든 프롬프트는 프롬프트 캐시를 읽지도 남기지도 않는다(사진 토큰 id가 사진과 무관해 다른 사진의 K/V를 받을 수 있음). 글만 있는 턴은 예전 mlx-lm 경로 그대로.
- 받은 모델 한꺼번에 지우기: 모델 저장 위치 줄의 "받은 모델 정리"가 대화·라우터·자료 검색·음성 인식 카탈로그의 받은 모델을 크기와 함께 보여 주고(`GET /mlx/downloaded`), 고른 것들을 확인 창(목록과 비울 크기) 뒤에 한 번에 지운다(`POST /mlx/downloaded/delete`, 최대 64개). 규칙은 하나씩 지울 때와 같다: 켜진 연결·라우터·단계가 쓰거나 자료 검색·음성 인식에 고른 모델은 이유를 보여 주고 고를 수 없으며, 하나라도 쓰는 중·받는 중·옮기는 중이면 하나도 지우지 않는다(409). 세 카탈로그의 잠금을 늘 같은 순서로 잡고 확인과 삭제 사이에 다른 선택이 끼지 않는다.
- 모델 받기·옮기기 진행은 작업의 `done`/`total`(받기는 바이트, `JobOut`)로 보낸다. `JobSupervisor.progress`가 0.5초에 한 번(끝날 때는 바로)만 `job.updated`를 보내고, 작업은 메모리에만 있어 DB에는 쓰지 않는다. 화면은 이미 목록에 있는 실행 중 작업이면 받은 값으로 캐시를 고치고 다시 불러오지 않으며, 모델 목록은 작업이 시작·끝날 때만 새로 읽는다. 대화·라우터, 임베딩, 음성 목록과 저장 위치가 같은 막대(`JobProgress`, 소수점 한 자리 + 받은 양/전체)를 쓴다.
- 앱 안 모델(대화·라우터·임베딩·음성)의 저장 위치는 하나다. 기본은 `data_dir/models`이고, 설정 → 모델 · 라우터 → 앱 안 MLX 모델의 "저장 위치"에서 바꾸거나 기본으로 되돌린다(`GET`/`PUT /mlx/location`). 고른 위치는 `app_setting`이 아니라 `data_dir/models-location.json`(되돌리기·DB 백업 복원과 무관, 에이전트·MCP 도구 없음)에 둔다. 절대 경로이고 있는 폴더(기본 위치만 만들어 줌), 쓸 수 있고, 지금 모델 폴더의 안쪽·바깥쪽이 아니어야 한다. 받는 중(`mlx_downloading`)이거나 모델이 실행 중(`mlx_busy`)이면 거부하고, 바꾸기 전에 올린 모델을 내린다. 받은 모델이 있으면 옮길지 위치만 바꿀지 묻는다. 옮기기는 "모델 옮기기" 작업(`kind="move"`): 목록의 완전한 받기만, 각 모델의 매니페스트에 적힌 파일만 새 위치의 숨은 `.moving-<key>`에 모은다(같은 볼륨은 하드 링크, 다른 볼륨은 복사 후 크기·가중치 SHA-256 재확인). 새 위치에 같은 받기가 이미 있으면 그대로 쓰고, 그 밖의 같은 이름 폴더가 있으면 덮어쓰지 않고 거부한다(`models_target_exists`). 다른 볼륨이면 여유 공간을 먼저 본다. 모두 제자리에 놓인 뒤에야 위치를 바꾸고, 예전 파일(목록에 적힌 것만)은 모델마다 새 사본을 파일별 크기·체크섬으로 다시 확인하고 예전 파일과 다른 파일임(링크를 따라가 디스크의 같은 파일인지 비교)을 확인한 뒤에만 지운다. 확인이 안 되면(사본 손상, 드라이브 분리) 예전 파일을 남기고 끝에 알린다. 새 위치나 그 `mlx` 같은 폴더가 링크·대소문자 차이 등으로 지금 모델 폴더와 같은 곳이면 거부한다(`models_path_same`). 그 전에 실패·취소하면 이번에 만든 사본만 지우고 예전 위치를 그대로 쓴다. DB 쓰기 잠금은 잡지 않는다. 지우기·받기 시작·연결 중(카탈로그 잠금)이면 위치 바꾸기를 거부한다(`models_busy`): DB를 기다리는 지우기가 새 위치의 파일을 지우지 않게. Argos는 만들었다고 증명할 수 있는 것만 지운다: 모델 폴더에서는 그 매니페스트에 적힌 파일(폴더 안의 것만)과 그래서 빈 폴더, 받기·옮기기의 숨은 작업 폴더는 Argos 표시 파일(`.argos-scratch`)이 있을 때만. 모델 폴더 안에서는 심볼릭 링크를 따라가지도, 링크를 거쳐 지우거나 옮기지도 않는다: 카탈로그 폴더(`mlx` 등)·모델 폴더·작업 폴더·매니페스트·목록의 파일(가는 길의 폴더 포함)·표시 파일 중 하나라도 링크면 그 자리는 사용자의 것으로 보고 받은 모델로 치지 않으며(`is_complete`도 같은 `owned_files` 규칙) 그대로 둔다. 새 위치의 카탈로그 폴더가 링크면 옮기기를 거부하고, v0.3 받기 옮기기도 링크 폴더로는 하지 않는다. 이상한 폴더가 있어도 목록 API는 오류 없이 답한다. macOS가 스스로 남기는 파일(`.DS_Store`, 외장 드라이브의 `._*`, `mlx_models.os_metadata`)은 사용자 파일로도 소유의 증거로도 치지 않는다: 바꾸기·지우기·옮기기·v0.3 받기 옮기기를 막지 않고, Argos가 폴더를 지울 때 함께 지운다. 예전 리비전을 새로 받을 때는 지우기 전에 확인하고, 예전 사본은 새 사본이 제자리에 놓일 때까지(숨은 `.replaced-*`로 이름만 바꿔) 그대로 둔다. Argos가 데이터·모델 폴더에 쓰는 파일은 링크를 따라가지 않고 배타적으로 새로 만들며(`O_EXCL | O_NOFOLLOW`, 그새 생긴 파일이나 링크가 있으면 쓰기가 실패), 있는 파일은 그렇게 만든 새 파일로 원자적으로 바꾼다(`files.py`: 저장 위치 파일, 사진, 받기 파일·매니페스트·작업 폴더 표시, 서버 로그는 `O_NOFOLLOW` 덧붙이기). 매니페스트 없는 같은 이름 폴더가 있으면 받기를 거부한다(`models_folder_taken`). 고른 위치가 없어지면(외장 드라이브 분리) 설정에 오류를 보이고 다시 만들거나 기본으로 바꾸지 않으며, 받기·옮기기를 막고, 목록 저장소를 쓰는 연결은 받지 않은 모델이거나 폴더가 없어도 Hub에서 새로 받지 않고 "설정에서 받거나 드라이브를 연결"하라는 오류로 끝난다. v0.3이 `data_dir/models/<key>`에 받은 대화·라우터 모델은 시작할 때 지금 목록과 같은 리비전의 완전한 받기이고, 폴더에 매니페스트의 파일 말고 다른 것이 없고, 새 폴더가 비어 있으면 `mlx/<key>`로 옮긴다(나머지는 그대로).
- 단계 1의 Claude Code·Codex 어댑터는 텍스트 답만(툴 없이, `--tools ""`·`--sandbox read-only`). Anthropic은 `messages.stream()`, OpenAI 호환은 `chat.completions` 스트리밍.
- Alembic(SQLite)은 마이그레이션 동안 외래 키를 끄고(batch 모드가 다른 행이 가리키는 표를 다시 만들 수 있게) 커밋 전에 `PRAGMA foreign_key_check`로 전체를 검사한다. 드라이버 자동 트랜잭션 대신 명시적 `BEGIN` + `transactional_ddl`이라 실패한 실행은 DDL까지 통째로 되돌아간다(`alembic/env.py`).
- `SelectMenu`는 기본으로 아래로 열리고, 화면 아래에 붙은 채팅 입력창 막대에서는 위로(`up`) 연다(위치 계산은 하지 않음).
- UI는 [`design-system.md`](design-system.md)의 모든 배치·부품을 그대로 따르지 않고 핵심 요소와 메인 컬러 토큰만 따른다. 3D 모델(마스코트)은 지금 넣지 않는다.

## AI OS 셸·오늘 컴패니언·기본 뷰 (단계 2: OS 셸과 오늘 컴패니언, `feat/ai-os-renewal`)

- 명령 창(`⌘K`·`Ctrl+K`·`⌘⇧Space`, 사이드바·휴대폰 상단 버튼)은 `POST /api/v1/command` 하나를 쓴다. `run: false`는 쓰기 없이 검색 결과(스페이스·봇·할 일·일정·기억, 종류마다 5개, 대소문자 무시 부분 일치)와 Enter가 할 일 설명만, `run: true`는 슬래시 명령(`/task /event /note /space`, 모델 없이 날짜 `오늘·내일·모레·2026-12-24·12/24`와 시각 `14:00`, `9:30-10:00`만 해석)을 실행하고 그 밖의 글은 지금 스페이스(없으면 #today)의 에이전트 턴으로 보낸다. 이동·테마 같은 빠른 동작은 화면에서 처리한다.
- 날짜·시각은 띄어 쓴 낱말일 때만 읽고 뒤의 `까지`·`에`는 함께 뺀다(`내일까지 보고서`는 "보고서", `오늘의 회고`는 그대로).
- `/task`는 날짜만 있으면 그날 23:59 마감, `/event`는 날짜가 꼭 필요하고 시각이 없으면 종일, 끝 시각이 없으면 1시간. `/note`는 #today에서는 전체 기억, 다른 스페이스에서는 그 스페이스 기억. `/space`의 주소가 겹치면 `-2`, `-3`을 붙인다. 없는 날짜(`2026-02-30`, `2/30`)와 시각(`24:61`)은 미리 보기·실행 모두 422(`command_date`·`command_time`).
- 오늘 브리핑(`GET /api/v1/today`)은 모델을 부르지 않고 DB만 읽는다: 오늘(설정 시간대) 일정(종일 먼저, 반복 일정은 DAILY·WEEKLY만 그날로 옮겨 보여 줌, COUNT와 다른 주기, 읽을 수 없는 규칙은 첫날만), 오늘 밤까지 마감인 안 끝난 할 일(지난 것 먼저), 지난 24시간에 끝낸 할 일, 대기 중 승인(결정 카드는 연결된 할 일 제목 `task_title` 포함)과 기한 안 지난 제안, 쓰이는 최근 기억 5개와 확인 대기 기억(`pending_memories`).
- Dreaming(`dreaming.py`)은 수동("지금 제안 생성")이든 주기든 **항상 이 기기·내 네트워크 모델만** 쓴다(실행 때 `LocalityProbe`, 라우터의 `fast_local` 단계를 `local_only`로). 스냅샷에는 비공개 스페이스의 할 일·일정·기억을 넣지 않는다: 수락한 제안은 #today 대화로 가고 그 턴은 클라우드로 갈 수 있기 때문이다. 로컬 모델이 없으면 아무것도 보내지 않고 `no_local_provider`로 건너뛴다. 한 번에 제안 3개까지, 제목 지문(소문자·공백·문장부호 무시 SHA-256)이 한 번이라도 나온 제안은 다시 만들지 않고, 48시간이 지나면 `expired`. 한 번에 하나만 돈다(두 번째 요청은 409 `dream_running`).
- Dreaming 주기는 `app_setting`의 `dream` 키(`{"interval_hours"}`, 설정 → 오늘 컴패니언)가 `ARGOS_DREAM_INTERVAL_HOURS`(기본 0 = 끔)를 덮는다. 타이머는 `ARGOS_DREAM_CHECK_INTERVAL`초(기본 60)마다 보고, 첫 실행은 서버 시작 후 한 주기 뒤.
- 제안 수락(`POST /today/dream/{id}/accept`)은 서버가 `accepted`로 잡은 뒤 그 프롬프트로 #today 턴을 바로 시작하고(응답에 `posted`), 턴이 거절되면(모델 없음·예산 등) 다시 `pending`으로 돌려 오류를 그대로 낸다. 넘기기는 `dismissed`. 둘 다 `pending`이고 기한 안일 때 한 번만(409 `dream_resolved`).
- 봇(`/api/v1/bots`): 이름(아이디 `[a-z0-9_-]`, 행위자 `agent:<이름>`), 지침, 모델 연결(비우면 라우터), 권한 모드. 봇과 스페이스 모두 권한 모드가 있으면 **더 엄격한 쪽**(`ask` > `auto_edit` > `full_auto`)을 쓴다. 스페이스 모드가 없으면 앱 전체 모드(`ARGOS_PERMISSION_MODE`)와 비교한다. 봇이 스페이스 설정을 느슨하게 만들지 못하게.
- 기억(`memory.scope`): `main`(어디서나) 또는 `space:<id>`. 네이티브 하네스·MCP 도구 `remember`·`recall`. 클라우드 run·MCP는 `main`과 **지금 있는 공개 스페이스**의 기억만 읽는다(허용 목록, 읽는 쿼리 안의 하위 쿼리). 지운 스페이스의 기억은 사용자 화면에만 남는다. 비공개 스페이스 기억은 쓰지도 못한다.
- 주간 회고(`/review`, 사이드바 "주간 회고", `review.py`): `GET /review/weekly`(`space_id` 선택)는 모델 없이 DB에서 지난 7일을 읽는다: 끝낸 할 일(완료이고 7일 안에 바뀜), 사용자가 처리한 결정·승인(`approved`·`denied`, `resolved_at` 기준, 결정의 선택 포함), 쓰이는 기억 중 7일 안에 저장·확인된 것, 남은 질문 · 미결(대기 중 승인, 마감 지난 할 일, 답을 기다리는 후속 질문). `POST /review/weekly/summarize`는 Dreaming과 같은 규칙(`dreaming.pick_local`: 라우터의 `fast_local` 단계가 지금 이 기기·내 네트워크일 때만)으로 3~5문장 요약을 쓴다. 로컬 모델에만 가므로 비공개 스페이스도 들어간다. 로컬 모델이 없으면 `no_local_provider`, 실패하면 `model_error`, 기록이 없으면 `empty`로 아무것도 보내지 않고 화면은 DB 목록만 보인다. 요약은 저장하지 않는다.
- 후속 질문(`follow_up` 표, `follow_ups.py`): 한 번만 묻는 질문(`prompt`, `due_at`, `status` `scheduled`·`snoozed`·`asked`·`answered`·`dismissed`, `target_ref`, `asked_message_id`, 스페이스는 외래 키 없이 id). 에이전트는 `schedule_follow_up`(쓰기 도구, MCP에는 없음, 지금 스페이스에)으로, 사용자는 주간 회고의 "후속 질문 약속"이나 `POST /follow-ups`로 만든다. 같은 스페이스·시각·대상(대상이 없으면 같은 질문)의 약속은 하나만 남고(도구 결과 `duplicate: true`), Dreaming 제안 지문과는 따로다. `due_at`은 미래 1년 안(아니면 422 `follow_up_due`). 타이머(`FollowUps`, `ARGOS_FOLLOW_UP_TICK` 기본 30초, 작업 감독자 "후속 질문")가 때가 된 질문을 그 스페이스에 Argos 메시지(`후속 질문: …`)로 올리고 같은 트랜잭션에서 `asked`로 바꿔 두 번 묻지 않는다. 스페이스가 지워졌으면 `dismissed`. 물은 개수만 알림(웹 푸시·Mac 알림 설정 그대로)으로 보낸다. `PATCH /follow-ups/{id}`: `answered`(답 필수, 아니면 422 `follow_up_answer`)는 `[후속 질문] 질문 / 답: …`을 그 스페이스의 사용자 메시지로 올려 새 턴을 시작하고(결정 카드와 같은 `post_answer`, 모델이 없으면 메시지만), `snoozed`는 `due_at`(기본 하루 뒤)에 다시 묻고, `dismissed`는 묻지 않는다. 답했거나 그만 받은 질문은 409 `follow_up_closed`. 오늘의 같이 정할 일에는 `asked` 후속 질문이 답하기·내일로 미루기·그만 받기와 함께 나온다(`TodayOut.follow_ups`).
- 초안 나란히 검토(`draft`·`draft_comment` 표, `drafts.py`, `DraftPanel.tsx`): 초안은 신뢰하는 앱 화면에서 그리는 Markdown이고, 샌드박스 아티팩트 프레임은 그대로다(아티팩트 코드는 초안에 펜스 코드 블록 글자로만 들어가고 실행되지 않는다). 초안 행은 `space_id`(외래 키 없이 id)·`title`·`content`·`revision`(1부터, 저장할 때마다 +1)·`source_step_id`(`render_artifact` 단계)·`source_message_id`(Argos 답)·`task_id`. 같은 답·아티팩트에서 다시 열면 같은 초안(200, 새로 만들면 201), 내용 없이 출처만 주면 답 본문이나 아티팩트 코드로 채운다. 문단은 빈 줄로 나눈 블록이고 펜스 코드 블록은 한 문단(서버 `drafts.paragraphs`와 화면 `paragraphs`가 같은 규칙). 모든 쓰기는 본 판(`expected_revision`/`revision`)을 함께 보내고, 그사이 바뀌었으면 409 `draft_conflict`로 거절하고 화면은 최신을 다시 불러온다(합치지 않는다). 문단 의견(`POST /drafts/{id}/comments`, `quote`는 서버가 그 문단 앞 120자로)은 `request_revision`(기본 참)이면 그 스페이스 채팅에 `[초안 수정 요청] …` 사용자 메시지로 새 턴을 시작하고(`post_answer`), 에이전트는 `propose_draft_edit`(쓰기, MCP에는 없음)로 `proposed_text`만 저장한다. 초안 본문은 사용자가 적용(`PATCH …/comments/{id}` `applied`, 본 판 + 그 문단이 아직 `quote`로 시작할 때만, 아니면 409 `draft_conflict`)할 때만 바뀐다. 닫힌 의견은 409 `comment_closed`. `create_draft`(쓰기, MCP에는 없음)는 지금 스페이스에 초안을 만든다. 화면: 스페이스 채팅 탭에서 문단 2개 이상인 답, `render_artifact` 아래, `create_draft` 결과에 "초안 열기 · 나란히 보기"가 나오고 `?draft=<id>`로 데스크톱은 왼쪽 대화·오른쪽 초안(고정 패널), 모바일은 대화/초안 전환. Today 채팅에는 나란히 보기가 없다. 초안은 되돌리기(`MODELS`) 대상이 아니다(판 번호가 되돌아가면 낡은 판의 저장이 다시 통과함).
- 다른 봇에 검토 맡기기(`POST /drafts/{id}/handoff`, `bot_id`·`instruction`·`include_task` 기본 참): 사용자가 고른 봇 하나에 한 번만 넘기는 단일 홉이다(봇이 다시 다른 봇에 넘기지 않고, 대화 전체를 옮기지 않는다). 시작 직전에 확인: 봇이 없으면 404, 봇이 고정한 모델 연결이 없거나 꺼졌으면 422 `handoff_bot_unavailable`, 비공개 스페이스인데 봇이 클라우드 모델에 고정돼 있으면 403 `handoff_private_cloud`(위치는 `LocalityProbe`로 지금 계산, Ollama는 이 Mac 목록에 없는 모델을 클라우드로 침). 고정하지 않은 봇은 라우터가 고르고 비공개는 로컬로만 간다. 그다음은 일반 턴과 같은 `begin_turn`(라우팅이 메시지 저장보다 먼저라 거절되면 아무것도 남지 않음, 예산·`no_provider`·봇과 스페이스 중 더 엄격한 권한 모드 그대로). 스페이스에 `[검토 요청 → @봇] 제목 · N판 / 요청: … / (draft_id …)` 사용자 메시지와 `[paragraph_index i]`로 번호 붙인 문단(앞 2만 자)을 올리고 그 봇으로 한 턴을 시작한다(run `bot_id`). 검토 봇은 `propose_draft_edit`로 제안만 하고 적용은 사용자가 한다. 초안에 `task_id`가 있으면 그 할 일이 이 run을 가리키고 run이 도는 동안 `봇 작업 중`(결정 카드 후속 턴과 같은 `wait_on_run`). 화면: 초안 패널 머리의 "검토 봇에 보내기"가 패널 안 대화 상자(전달 내용 미리보기, 비공개면 "비공개 스페이스 — 로컬 봇만 선택 가능"과 클라우드 고정 봇 숨김, 봇 `SelectMenu`, 요청 입력, 보내기)를 열고, 보내면 닫혀 옆 대화에서 검토 턴이 이어진다.
- 누르고 말하는 빠른 메모(`voice.ts`, 명령 창 `⌘K`와 빠른 입력 창 `/quick`): 마이크 버튼을 누르는 동안만(`pointerdown` 시작, `pointerup`·`pointercancel`·`pointerleave` 멈춤, 포커스한 버튼에서 Space로 켜고 끄기) 받아쓴다. 앱 안 음성 인식 모델을 골랐고 이 브라우저가 녹음할 수 있으면 그 모델(아래 줄)로, 아니면 브라우저의 `SpeechRecognition`/`webkitSpeechRecognition`(`ko-KR`, 중간 결과 켬, `continuous` 끔)으로. 듣는 동안 "듣는 중… 놓으면 멈춰요"와 중간 글자를 보이고, 끝나면 글자를 입력창에 넣어(이미 쓴 글이 있으면 뒤에 붙임) 사용자가 고친 뒤 Enter로 보낸다(`/note`·명령·Argos에게, 자동 실행 없음). 브라우저 받아쓰기일 때 Argos는 소리를 받지 않는다. 그 엔진은 브라우저 것이라 Chrome은 소리를 Google 음성 서비스로, Safari·WebKit은 Apple 서비스나 기기 안에서 처리한다(버튼 설명에 "소리는 저장하지 않아요"만 적음). 명령 창을 닫으면 듣기를 멈춘다(`abort`). API가 없으면 버튼은 `aria-disabled`이고 누르면 "이 브라우저에서는 음성 받아쓰기를 지원하지 않아요. macOS 받아쓰기(Fn 두 번)를 써 보세요."를 보인다. 데스크톱 앱은 `desktop/src-tauri/Info.plist`에 `NSMicrophoneUsageDescription`·`NSSpeechRecognitionUsageDescription`, `Entitlements.plist`에 `com.apple.security.device.audio-input`을 둔다(없으면 WebView의 마이크 요청이 앱을 끝낼 수 있음).
- 앱 안 음성 인식(`mlx_voice.py`, 설정 → 모델 · 라우터 "음성 인식 (로컬 MLX)"): 카탈로그 4개(Whisper large-v3-turbo `mlx-community/whisper-large-v3-turbo-asr-4bit` 추천, Qwen3-ASR-1.7B·0.6B 4비트, SenseVoice Small)를 채팅·임베딩과 같은 받기 엔진(고정 리비전, 가중치 SHA-256, 1.25배 상한, `<모델 저장 위치>/mlx-voice/<key>`)으로 받고, 같은 `MlxLocalRuntime`(모델 하나, 한 번에 한 호출, 쉬면 내림)에서 `mlx-audio`로 돌린다(Apple Silicon만, 없으면 `unavailable`). 고른 모델은 `app_setting` "voice"(`model`, `polish_enabled` 기본 켬). 쓰는 중인 모델은 못 지운다(`mlx_in_use`). 명령 창은 누르는 동안 `MediaRecorder`로 메모리에만 녹음하고, 놓으면 `AudioContext`로 16 kHz 모노 16비트 WAV로 바꿔 `POST /voice/transcribe`(25 MB 상한)로 보낸다. 서버는 WAV를 메모리에서만 읽고 디스크에 쓰지 않는다(임시 파일 없음). 권한 창이 떠 있는 사이 손을 떼면 받은 마이크를 바로 끈다.
- 받아쓰기 정리(`voice_polish.py`, Typeless 방식): 추임새·반복 삭제, 말하다 고친 부분은 고친 내용만, 문장부호·문단·목록 정리, 뜻·고유명사·숫자 보존, 정리한 글만 출력. 라우터의 빠른 로컬 모델(`dreaming.pick_local`, 이 Mac·내 네트워크)만 쓰고, 없으면 원문 그대로(`polish_skipped_reason: "no_local_provider"`). 앱 안 MLX 모델이면 생각 단계를 끄고(`MlxChatLLM.thinking = False`, Qwen 템플릿의 `enable_thinking`) 부른다. 빈 답이나 원문보다 훨씬 긴 답(1.5배 + 40자 초과)은 모델이 말을 덧붙인 것으로 보고 원문을 쓴다(`model_error`). `/voice/transcribe`는 정리까지 해서 돌려주고, 브라우저 받아쓰기는 `POST /voice/polish`로 같은 정리를 받는다. 정리됐으면 명령 창에 "원문 보기 / 정리본 보기"를 두고, 사용자가 입력을 고치면 숨긴다.
- 맡긴 일과 결정 카드: `task`에 `source_message_id`·`run_id`·`bot_id`·`artifact_step_id`(외래 키 없이 id만)와 `waiting_on`(`none`·`user`·`bot`, 칸반 상태와 따로 다음에 누가 움직일지)을 둔다. 네이티브 run의 `create_task`는 메시지·run·봇을, `update_task`는 run·봇을 붙인다. run이 끝나면(성공·오류·취소) 그 run이 맡은 할 일의 `봇 작업 중`을 풀고 마지막 `render_artifact` 단계를 초안(`artifact_step_id`)으로 단다. 서버를 다시 켜면 `봇 작업 중`은 모두 풀린다. 에이전트는 `ask_decision`(질문·근거·선택지 2~5개·추천 번호·`task_id`, 권한 게이트 없음, MCP에는 없음)으로 `approval`(`action="decision"`, 내용은 `payload_json`, 물은 스페이스·봇 포함)을 만들고 연결된 할 일은 `내 결정 대기`가 된다. run은 답을 기다리지 않고 턴을 끝낸다(오류로 끝나거나 서버가 다시 켜져도 결정 카드는 남음). 사용자가 `POST /approvals/{id}/resolve`에 `choice`(선택지 중 하나, 아니면 422 `decision_choice`)나 `note`를 보내면 한 번만(두 번째는 409 `approval_resolved`) `payload_json.choice`·`note`를 남기고, 물은 스페이스에 `[결정] 질문 / 선택 / 메모` 사용자 메시지로 새 턴을 시작한다(같은 봇, 라우터·비공개 규칙 그대로). 앞 run의 도구 호출은 다시 실행하지 않고 새 턴이 대화(초안 포함)와 결정을 읽는다. 턴을 시작할 수 없으면(모델 없음·거부) 메시지만 남긴다. 연결된 할 일은 그 턴이 도는 동안 `봇 작업 중`, 아니면 대기 없음. "정하지 않음"은 거절(`denied`)이고 턴을 시작하지 않는다. 결정 카드(`chat.tsx`의 `ApprovalCard`)는 오늘의 같이 정할 일, 승인 대기 화면, 물은 스페이스 대화 아래에 같은 모양으로 나오고(질문·근거·선택지 버튼, 추천 강조, 직접 답하기, 연결된 할 일 링크), 빠른 두 번 클릭도 답을 한 번만 보낸다. 할 일 목록·보드는 `내 결정 대기`·`봇 작업 중` 표시와 `초안 보기`·`대화 보기`(그 스페이스 채팅) 링크를 보인다.
- 기억에는 출처와 상태가 있다(`memory`의 `source_message_id`·`source_space_id`·`origin`·`status`·`expires_at`·`superseded_by_id`, 외래 키 없이 id만 둬 메시지·스페이스가 지워져도 기억은 남음). 예전 기억과 화면·API로 직접 쓴 기억은 `explicit`·`active`·출처 미지정. `remember` 툴은 run이 답하는 사용자 메시지와 그 스페이스를 출처로 붙이고(MCP는 메시지가 없어 출처 없음), `inferred: true`(모델이 짐작한 취향)면 `pending`으로 저장돼 사용자가 확인해야 쓰인다. `expires_at`(지난 시각은 422 `memory_expired`)이 지나면 쓰지 않는다. 쓰이는 기억(`usable_memory`: `active`, 정정되지 않음, 만료 전)만 `recall`, 명령 창 검색, 오늘 브리핑, Dreaming에 들어간다. `main` 범위라도 출처 스페이스가 비공개이거나 지워졌으면 클라우드 run·MCP·Dreaming에서 빠지고(`shareable_memory`), 자동화도 그 스페이스의 규칙만 깨운다. `PATCH /memories/{id}`: `status` `active`(확인)·`retracted`(사용 중지·거절), `expires_at`(null이면 지움), `content`는 정정으로 새 기억을 만들고 옛 기억에 `superseded_by_id`를 단다(옛 기억은 더 못 고침, 409 `memory_superseded`). 모든 변경은 `services`와 `event_log`를 거친다. `GET /memories`는 `status`(`active` 기본·`pending`·`retracted`·`all`)와 출처 메시지 미리 보기(`source`: 스페이스 이름, 앞 200자)를 주고, `space_id`면 그 스페이스 범위와 그 스페이스에서 말한 기억을 함께 준다. 스페이스 기억 탭은 확인 대기(확인·거절), 쓰는 중(수정·사용 중지), 접힌 사용 중지·만료(다시 사용)로 나눠 보이고, 오늘 화면 기억에는 확인 대기가 위에 붙는다. 사용 중지는 확인 창에서 앞으로 검색·대화·요약·제안에 쓰이지 않고 기록은 활동 기록에 남는다고 알린다.
- MCP 서버(`/mcp`, Streamable HTTP, 같은 프로세스, stateless JSON 응답)는 네이티브 하네스의 도구 목록(`core_tools`)을 그대로 내보낸다. 호출자는 `?agent=` 또는 `X-Argos-Agent`(모르면 `agent:mcp`). 바깥 에이전트는 클라우드 모델로 보고(`cloud=True`) 비공개 스페이스를 보여 주지 않는다. 스페이스 없이 만든 항목은 personal 스페이스로. 삭제 도구는 대상을 확인한 뒤 `approval`(`action="mcp_tool"`, 요청한 에이전트와 항목 제목 포함)만 만들고, 사용자가 승인하면 그 에이전트 이름으로 같은 검사를 거쳐 실행한다(서버 재시작에도 남음). 그사이 대상이 사라졌거나 비공개가 되어 실행하지 못하면 승인은 `failed`. 새 삭제 도구는 `mcp_server.TARGETS`에 대상을 적지 않으면 서버가 뜨지 않는다.
- 프로세스 관리자: 작업은 `ref`(에이전트 run id)와 최근 기록 20줄(`log`)을 갖고 `GET /jobs?status=&kind=`로 거른다. 감사·되돌리기 원장: `GET /events-log?object_type=&actor=user|system|agent|agent:<이름>&before_seq=`(최신부터 50개씩).
- 셸은 접을 수 있는 사이드바(224px) 하나와 본문이다. 사이드바: 검색·명령, 오늘·활동/프로세스·승인 대기, 스페이스(머리글의 `+`로 추가), 봇(누르면 `/today?bot=<id>`로 그 봇과 대화, 연필 버튼으로 고치기), 맨 아래 설정. 접기는 사이드바 버튼이나 `⌘\`(`Ctrl+\`), 기기별 localStorage(`argos.sidebarCollapsed`)에 남고 접힌 동안 왼쪽 위에 펼치기 버튼만 둔다. 접기·펼치기는 폭이 0.2초 동안 줄고 늘며(안쪽은 224px 그대로라 글자가 줄바꿈되지 않음), 접힌 사이드바는 `inert`라 Tab·스크린 리더가 닿지 않는다. 휴대폰 서랍은 미끄러져 들어오고 나가며 뒤 배경이 흐려졌다 사라진다. 움직임 줄이기 설정이면 둘 다 바로 바뀐다. 상태 표시줄은 두지 않고, 실시간 연결이 2초 넘게 끊겨 있을 때만 위쪽에 알림이 뜬다. 휴대폰은 상단 막대에 지금 화면 이름(`오늘`, `# 스페이스`)을 쓰고 같은 사이드바를 서랍으로 연다.
- 스페이스 화면은 탭(채팅 기본·할 일·일정·기억·자료, `?tab=`)과 머리글의 설정 버튼(이름 바꾸기, 비공개 · 클라우드 안 씀 켜기, 삭제)이다. 할 일 탭은 `목록 | 보드` 보기(`?view=board`)다. 보드는 상태별 네 열(대기·진행·검토·완료, 개수 표시)이고 카드를 끌어다 놓거나(브라우저 기본 드래그) 카드의 ←·→ 버튼(키보드·휴대폰)으로 옮긴다. 상태·제목 변경은 낙관적으로 바로 보이고 실패하면 되돌린 뒤 오류를 보인다. 카드는 제목을 눌러 고치고, 마감이 지난 할 일은 "지남" 표시, 지우기 버튼이 있다. 새 할 일 입력은 두 보기가 같이 쓴다. 삭제는 확인 창을 거치고, 대화·할 일·일정이 남은 스페이스는 서버가 지우지 않는다(409 `foreign_key`). 새 스페이스도 처음부터 비공개로 만들 수 있다. #today는 오늘 화면에 메인 채팅으로 들어간다.
- 설정 화면은 탭 네 개(`?tab=`): 모델 · 라우터(모델 연결·라우터·예산), 지식 · 커넥터(자료와 지식·외부 연결), 자동화 · 알림(오늘 컴패니언·자동화·알림), 시스템(맥락 감지·백업·화면 테마·버전).
- 오늘 화면은 하루를 말하는 첫 문장과 하루 띠, 오늘까지의 마감, 접힌 한 줄(끝낸 일·기억·확인할 기억·"지금 제안 생성"), 오늘 나눈 #today 대화 순서다. 같이 정할 일(승인·후속 질문·Dreaming 제안)은 입력창 위에 한 번에 하나씩 나오고 "나중에"로 접는다. 결정 카드의 선택지를 고르면 5초 동안 되돌릴 수 있고 그 뒤(또는 화면을 닫을 때) 전한다. 도구 승인과 글로 쓴 답은 바로 보낸다. 스페이스 채팅에는 그 스페이스의 결정 카드가 같은 자리에 나온다. 입력창(여러 줄, Enter 보내기·Shift+Enter 줄바꿈, 첨부·답할 봇·권한 모드, 보내기/중지)은 화면 아래에 붙고, 보낸 말은 바로 보이며 실패하면 입력창으로 돌아온다. 대화는 끝을 보고 있을 때만 따라 내려간다.
- 할 일·일정·기억은 묻지 않고 바로 지우고 5초 동안 되돌리기를 준다(원장의 `object.deleted` 되돌리기). 올린 자료는 파일까지 지워 되돌릴 수 없으므로 5초 뒤에 지운다.
- 할 일·일정 탭의 한 줄 입력(`quickAdd.tsx`)은 날짜·시각이 보이면 `/task`·`/event` 미리 보기로 읽은 시각을 보여 주고 저장한다. ×를 누르면 글자 그대로 둔다. 날짜 칸을 직접 열 수도 있다.
- 활동의 시스템 타이머는 접힌 한 줄로만 보이고 화면에서 취소할 수 없다.
- 입력창의 첨부(버튼이나 끌어다 놓기)는 메시지 첨부가 아니라 그 스페이스 자료 업로드(`POST /spaces/{id}/files`)다. 색인이 끝나면 에이전트가 `search_knowledge`로 찾아 쓴다.
- 에이전트 답은 Markdown(GFM: 제목·목록·굵게·기울임·인라인 코드·코드 블록·표)으로 그린다(`react-markdown` + `remark-gfm`). 원문 HTML은 버리고(`skipHtml`), 안전하지 않은 링크 주소는 글자로만, 링크는 새 창(`noopener`), 이미지는 불러오지 않고 대체 글만. 코드 블록에는 복사 버튼.
- 답 위의 라우터 표시는 실행 위치 한 칩(`이 기기`·`내 네트워크`·`클라우드`, 대체·예산 한도면 덧붙임)이고, 라우터·연결·모델·이유는 마우스를 올리면 보인다. 도구 인자는 원시 JSON 대신 `키 값` 쌍(값은 80자까지)으로 보여 준다.
- "더 강한 모델로 다시 답하기": 설정 → 라우터의 `strong_cloud` 단계가 정해져 있고 켜져 있으면, 끝난 답과 실패한 답 아래에 버튼을 두고 같은 질문을 그 연결·모델로 고정해(`provider_id`·`model_id`, 라우터를 거치지 않는 기존 경로) 다시 보낸다. 이미 그 모델로 답했거나, 단계가 클라우드인데 비공개 스페이스이거나 민감한 턴(`private`)이면 버튼을 두지 않는다. 백엔드 변경 없음.
- 켜진 모델 연결이 하나도 없으면 채팅 위에 "아직 연결된 모델이 없어요"와 설정으로 가는 버튼을 먼저 보여 준다.
- 스페이스의 대화는 `message.thread_id`로 나눈다: 비어 있으면 기본 대화, 새 대화의 첫 글은 자기 id를 가리킨다. 모델 문맥·답·결정 카드 답변·초안 수정 요청은 같은 대화에 남고, 명령 창·자동화·후속 질문·제안 수락은 기본 대화로 간다. 화면은 `?c=`로 고른 대화를 보인다.
- 첫 실행 안내는 오늘 화면의 카드(모델 → 첫 스페이스 → 캘린더·LMS → 알림)이고 건너뛰면 이 기기에서 다시 나오지 않는다. 데이터 폴더에 v0.3의 `argos.db`가 있으면 가져오지 않았다는 안내를 같은 카드에 보인다(`GET /health`의 `legacy_db`).

## AI OS 지식 엔진 (단계 3: 문서 해석과 하이브리드 검색, `feat/ai-os-renewal`)

- 자료 출처는 세 가지: 스페이스 업로드(`data_dir/workspaces/<스페이스 id>/uploads`), 연결 폴더(읽기 전용), 옵시디언 볼트(설정에서 경로를 직접 입력, 하나만, 기본은 personal 스페이스). 연결 폴더·볼트는 `ARGOS_KNOWLEDGE_ROOTS`(비우면 홈 폴더) 안이어야 하고 Argos 데이터 폴더와 겹칠 수 없다. 숨김 파일·폴더(`.obsidian` 포함), `node_modules`, `__pycache__`는 건너뛰고, 심링크는 따라가지 않으며, 폴더당 `ARGOS_KNOWLEDGE_MAX_FILES`(기본 5000)개까지.
- 업로드는 multipart 없이 요청 본문이 파일, `?name=`이 파일 이름(`POST /spaces/{id}/files`). 이름은 경로 구분자·`..`·숨김 이름을 거부하고 확장자는 `.pdf .docx .pptx .xlsx .md .markdown .txt`만, 크기는 `ARGOS_KNOWLEDGE_MAX_UPLOAD_MB`(기본 100). 같은 이름은 덮어쓰지 않고 `이름 (2)`. 업로드 폴더가 심링크면 403. 지우기(`DELETE /knowledge/docs/{id}`)는 업로드만, 연결 폴더 파일은 폴더 연결 해제로 색인에서만 뺀다.
- 변경 감지: "지식 감시" 타이머 작업이 `ARGOS_KNOWLEDGE_SCAN_INTERVAL`초(기본 300)마다, 그리고 업로드·연결 직후 모든 출처를 훑는다. 크기·수정 시각이 바뀌면 SHA-256을 비교해 내용이 바뀐 것만 다시 색인. 해석할 문서가 있을 때만 "지식 색인" 작업(`kind="indexing"`)을 만들어 `/activity`에 진행 기록을 남긴다. 출처 폴더가 잠시 사라져도 색인은 지우지 않는다.
- 문서 해석: Docling이 설치돼 있으면 PDF·DOCX·PPTX·XLSX에 쓰고, 없거나 실패하면 내장 해석기(PDF는 `pypdf`, Office 파일은 표준 라이브러리 zip+XML, Markdown·TXT는 직접). 쪽(PDF 쪽·슬라이드 번호)과 절(제목) 정보를 조각마다 남긴다. 조각은 약 900자, 150자 겹침, 절을 넘지 않는다. 해석 실패는 문서 상태 `error`와 메시지.
- 검색은 FTS5 trigram(글자) + 벡터(의미)를 RRF(k=60)로 합친다. 벡터는 sqlite-vec의 `vec_distance_cosine`을 `knowledge_chunk.embedding`(float32 BLOB)에 쓰고, 확장을 불러올 수 없으면 Python으로 같은 계산. 결과(`Citation`)에는 절대 경로 없이 출처 기준 상대 경로·쪽·절·발췌만.
- 임베딩 모델은 설정 → 자료와 지식(`app_setting`의 `knowledge` 키, `source`: `off`·`mlx`·`provider`)에서 고른다. 기본 추천은 **앱 안 MLX 모델**(Ollama 없이): 카탈로그는 `mlx_embed.CATALOG`의 Qwen3-Embedding-0.6B(4bit DWQ, 1024차원)와 multilingual-e5-small(384차원), 둘 다 한국어 포함 다국어. 그 밖에 Ollama·OpenAI 호환 연결 중 **이 기기·내 네트워크 모델만**(저장 때와 실행 때 모두 `LocalityProbe`, 클라우드면 403 `embed_cloud`). 비공개 자료도 임베딩하기 때문. 모델이 없으면 글자 검색만.
- 앱 안 임베딩 모델은 고정한 리비전만 "모델 받기" 작업(`kind="download"`, `/activity`에서 진행·취소)으로 `<모델 저장 위치>/mlx-embeddings/<key>`에 받는다: 가중치는 공개된 SHA-256과 맞아야 하고, 숨은 임시 폴더에 모은 뒤 매니페스트를 마지막에 써서 통째로 옮긴다. 실패·취소하면 아무것도 남지 않는다. 받을 곳은 `ARGOS_HF_ENDPOINT`(기본 Hugging Face). 실행은 채팅과 같은 `MlxLocalRuntime`(모델 하나만 메모리에, 한 번에 한 호출, 유휴 시 내림). 질문·문서 앞에 모델 카드의 접두어(Qwen3 지시문, e5 `query: `·`passage: `)를 붙인다. `mlx-embeddings`는 기본 의존성(Apple Silicon Mac에서만 `uv sync`가 설치)이고 없거나 다른 기기면 설정 화면이 이유를 보여 주고 받기·사용을 막는다. 쓰는 중인 모델은 지울 수 없다(409 `mlx_in_use`). 모델 고르기·받기 시작·지우기는 잠금 하나로 하나씩 돈다. 받은 바이트는 목록 크기가 없어도 실제로 받은 양으로 모델 크기의 1.25배까지. 취소된 받기는 파일 작업 스레드가 끝날 때까지 "받는 중"으로 남는다.
- 모델이 바뀌면 모든 문서를 다시 색인한다. 문서마다 만든 모델 이름(앱 안 모델은 `mlx:<저장소>`)과 차원을 남기고, 의미 검색은 질문과 같은 모델·차원의 조각만 비교한다. 색인 중에 설정이 바뀌면 그 패스는 멈추고 하던 문서는 다시 대기로 돌아가 새 모델로 색인된다. 모델을 불러오지 못하면(라이브러리 없음 등) 한 번 시험해 보고 그 패스는 글자 검색만 색인한다.
- `search_knowledge` 도구(네이티브 하네스·MCP 공용)는 클라우드 run·MCP 호출에서 비공개 스페이스 문서를 SQL 조건으로 빼고, 비공개 스페이스를 직접 지정하면 거부한다. 사용자 화면 검색(`GET /knowledge/search`)은 전부 본다.
- 폴더·파일 권한은 쓰는 시점마다 다시 본다: 훑기와 색인 직전에 출처 폴더가 허용 루트 안인지, 연결 뒤 심링크로 바뀌지 않았는지(바뀌면 403 `folder_link`, 문서는 `error`). 색인할 파일은 `/`부터 경로 조각마다 링크를 따르지 않고(`O_NOFOLLOW`) 열어 일반 파일·크기를 확인한 뒤, 그 바이트를 `data_dir/tmp`(링크가 아닌 내 폴더, 0700)의 사본(0600, umask와 무관)으로 복사해 해석기는 사본만 읽는다(검사와 읽기 사이에 바꿔치기해도 밖을 읽지 못함). 감시의 변경 확인 해시도 같은 방식으로 연다. 그 자리에 링크가 생겼으면 "그대로"로 넘기지 않고 다시 색인해 `error`로 남긴다. 검색 결과를 읽는 마지막 쿼리에도 비공개 조건을 다시 건다. 색인 결과는 쓰기 잠금 안에서 문서가 아직 `indexing`일 때만 저장한다(그사이 바뀌어 `pending`이 되면 버리고 새 버전을 다시 색인). Office 파일(zip)은 실제로 푼 크기로 부분당 64MB·파일당 256MB까지. 업로드 지우기는 파일을 먼저 지우고, 실패하면 문서를 남긴 채 409 `file_delete`.
- FTS 행은 `knowledge_chunk.fts_rowid`로 지우고, 폴더 연결 해제와 전체 재색인 표시는 문서 20개씩 커밋한다. 두 글자 낱말(한글, 대문자 약어)이 있는 검색은 낱말별 `LIKE`로 찾아 맞은 낱말 수로 순위를 매긴다.
- 지식 문서·출처 쓰기는 `services`를 거쳐 감사 원장에 남지만 조각·FTS 행은 문서에서 다시 만들 수 있는 파생 데이터라 원장에 남기지 않는다. 같은 이유로 문서(`knowledge_doc`)는 되돌리기 대상이 아니다(422 `undo_unsupported`).

## AI OS 커넥터·자동화·알림·데스크톱 (단계 4: 외부 연결과 자동화, `feat/ai-os-renewal`)

- 외부 연결(`connectors.py`)은 모듈 하나가 커넥터 하나: iCloud 캘린더(CalDAV), Canvas LMS, GitHub. 기본은 꺼짐. 설정은 `app_setting`의 `connector:<key>`(켜짐·주기·커넥터 설정), 상태(마지막 성공·시도, 오류, 개수, 계정, 과목·캘린더 목록)는 `runtime_state`, 비밀(앱 전용 암호·토큰)은 키체인 `connector:<key>`에만. 켜려면 비밀과 필수 항목이 있어야 한다(422 `connector_secret`·`connector_incomplete`). 켜거나 새 비밀을 저장하면 바로 한 번 동기화하고, "커넥터 주기 확인" 타이머가 `ARGOS_CONNECTOR_CHECK_INTERVAL`초(기본 60)마다 주기(CalDAV 10분, Canvas·GitHub 15분, 1분~24시간)가 지난 것을 `kind="sync"` 작업으로 돌린다. 같은 커넥터는 하나씩(409 `sync_running`).
- 커넥터가 만든 할 일·메시지는 `services`를 거쳐 행위자 `connector:<key>`로 남고, 바깥 항목과는 `source_link`(source, external_id)로 잇는다. 사용자가 바꾼 할 일 상태는 덮지 않는다(바깥이 닫히면 `done`, 다시 열리면 `todo`만).
- CalDAV는 v0.3 규칙 그대로: 쓰기는 'Argos'(설정으로 이름 변경)와 스페이스별 'Argos · <스페이스>' 캘린더에만, 나머지 캘린더는 읽기 전용으로 고른 스페이스에 가져온다. UID 유지, 반복 일정 EXDATE, 할 일 마감은 제목만(접두어 없음) 30분 투명 일정으로. 네트워크 호출은 쓰기 잠금 밖에서 하고, 양쪽이 바뀐 일정은 충돌로 남겨 설정에서 "앱 쪽/캘린더 쪽 남기기"로 고른다.
- CalDAV 비밀번호는 설정한 https 호스트(같은 포트)로만 간다. 예외는 설정 호스트가 `caldav.icloud.com`일 때의 계정별 샤드 `p<숫자>-caldav.icloud.com`뿐이고, 공유 도메인의 다른 하위 호스트는 믿지 않는다. 리다이렉트는 손으로 최대 5번 따라가며 매번 검사하고, 서버가 알려 준 주소(사용자 정보, 캘린더 홈, 캘린더·일정 href)도 보내기 전에 검사한다. 밖을 가리키는 캘린더·일정은 목록에서 뺀다.
- Canvas·GitHub는 `JsonApi`로만 부른다: GET만, 설정한 주소(https)의 정해진 경로(Canvas `/api/v1/`, GitHub `api.github.com` 또는 Enterprise `/api/v3/`) 밖으로는 보내기 전에 거부(`..`·`.` 조각, `//`, 역슬래시, 인코딩된 `/`·점은 여러 번 인코딩해도 거부, 보낼 때의 URL로 한 번 더 확인), 리다이렉트는 따르지 않고 오류, 다음 쪽(Link rel=next)도 같은 주소일 때만. 401·403은 "토큰이 맞지 않거나 권한이 없어요". Canvas는 과목 목록을 상태에 보여 주고 사용자가 스페이스를 고른 과목만 과제(할 일)·최근 30일 공지(메시지)를 가져온다. GitHub는 맡은 이슈·리뷰 요청(할 일)과 알림(메시지)을 고른 스페이스 하나에. 목록이 쪽 한도에 걸렸거나 검색이 `incomplete_results`·전체 수보다 적으면 그 종류는 빠진 할 일을 닫지 않는다(중간 오류면 동기화 실패).
- 자동화(`automation.py`, `automation_rule` 표)는 반복(cron 5필드, 앱 시간대, 일·요일을 둘 다 정하면 둘 중 하나) 또는 변화(`event_log`의 객체 종류·created/updated/deleted·행위자 접두어)에 봇 턴을 시작한다. "자동화" 타이머가 `ARGOS_AUTOMATION_TICK`초(기본 5)마다 본다. 변화는 저장한 커서(`automation:cursor`) 다음부터라 서버가 꺼진 동안의 변화도 본다. 처음 시작할 때 커서(자동화·알림 둘 다)는 요청을 받기 전 서버 시작 단계에서 가장 최근 기록으로 정해, 시작 직후 요청이 쓴 변화도 놓치지 않는다. 반복은 분마다 한 번.
- 고리 방지: 자동화·`app_setting`·`automation_rule` 자신의 변화, 행위자 `automation:*`, 규칙이 쓰는 봇이 만든 변화는 무시하고, 규칙마다 `ARGOS_AUTOMATION_COOLDOWN`초(기본 60) 안의 두 번째 실행은 `skipped`. 비공개 스페이스(이전·이후 값, 기억의 `space:` 범위, 승인을 요청한 run의 스페이스 포함, 지워져 모르는 스페이스도 비공개로 봄)를 건드린 변화는 같은 스페이스의 규칙만 깨우고, 맞춰 볼 때와 시작 직전에 두 번 확인한다. 맞은 규칙은 커서 이동과 같은 트랜잭션에서 `automation_run`(`pending`)으로 남고, 시작은 먼저 `starting`과 쓸 메시지 id를 커밋한 뒤 하므로 재시작해도 빠지거나 두 번 돌지 않는다(그 메시지의 run이 있으면 시작한 것으로, 메시지만 있으면 그 메시지를 지우고 다시 시작). 이 프로세스에서 시작 중인 행은 따로 기억해 주기 처리가 살아 있는 수동 실행을 또 시작하지 않는다(수동 실행의 행 저장이 실패하면 그 기억도 바로 지움). 반복 규칙은 분 단위 키(`event_seq`)로 한 번. 턴은 `begin_turn`(채팅과 같은 길: 라우터·예산·로컬 전용 규칙)으로 시작하고, "승인 후 실행"(기본 켬)이면 그 run의 권한 모드를 `ask`로 강제해 모든 쓰기가 승인을 기다린다. 실행 기록은 `automation_run`(텔레메트리, 원장에 안 남음), 규칙 자체는 되돌리기 대상.
- 알림(`push.py`)은 Web Push(RFC 8291 aes128gcm, VAPID ES256, 개인 키는 키체인 `webpush:vapid`)와 macOS 알림(osascript, 앱이 돌 때) 두 길. 구독은 알려진 푸시 서비스(`ARGOS_PUSH_HOSTS`: FCM·Mozilla·Apple·Windows)의 https 주소만 받고(403 `push_endpoint`), 404·410이면 지운다. 구독 키는 원장·WS에 남기지 않는다. 보내는 것은 새 승인 요청과 하루 브리핑(설정 시각 이후 정오 전에 하루 한 번)뿐이고, **알림에는 개수만** 담는다(제목·내용 없음). 웹 푸시는 https(tailnet PWA)에서만, 데스크톱 앱 웹뷰는 macOS 알림.
- 백업(`backup.py`)은 SQLite `backup` API로 메모리에 일관된 사본을 만들고(SQLite는 백업 폴더의 경로를 열지 않음) 그 바이트를 숨은 임시 파일(`.tmp-argos-…`, 링크를 따르지 않고 연 폴더 안에 0600, 미리 연 설명자)에 써서 끝난 뒤에야 `data_dir/backups/argos-os-<시각>.db`(폴더 0700·링크 거부)로 이름을 바꾸며(남은 임시 파일은 다음 백업 때 지움, 목록·보관 수에 안 셈; 목록과 오래된 백업 지우기도 링크를 따르지 않고 연 폴더 설명자 기준이라 폴더가 링크로 바뀌면 아무것도 보이거나 지워지지 않음), 최신 N개(`app_setting`의 `backup`, 기본 `ARGOS_BACKUP_KEEP` 14)만 남긴다. "DB 백업 주기 확인"이 서버 시작 2분 뒤부터 한 시간마다 보고 `ARGOS_BACKUP_INTERVAL_HOURS`(기본 24)가 지났으면 `kind="backup"` 작업으로. 데스크톱 앱은 새 마이그레이션 전에도 백업한다.
- 데스크톱 앱(`desktop/`, Tauri v2)은 v0.3 셸을 옮겼다: PyInstaller 서버(`argos.desktop`, 빌드된 화면을 같은 포트 8000에서 `ARGOS_STATIC_DIR`로), 메뉴 막대 상주, `⌘⇧Space` 빠른 명령 창(`/quick`, 명령 창만), 앱 명령은 알림·빠른 창 숨기기·메인 창 열기·업데이트·삭제만. 첨부 열기·LMS 확장 명령은 뺐다. 서버 확인은 `/api/v1/health`. `make app`은 `--group desktop`(MLX 패키지는 기본 의존성), 서명·공증은 릴리스 워크플로에서만.

## AI OS 맥락 감지·동적 캔버스 (단계 5: 선택형 OS 맥락과 아티팩트, `feat/ai-os-renewal`)

- 맥락 감지(`perception.py`)는 클립보드, 앞에 있는 앱·창 제목, macOS 단축어 세 가지이고 **모두 기본 꺼짐**(`app_setting`의 `perception`). 읽기는 사용자가 "지금 읽기"(`POST /perception/capture`)를 누를 때만 한다(주기적 감시 없음). 꺼져 있으면 403 `perception_off`. 읽는 코드는 `OsPerceptionReader`(앱은 `MacReader`: `pbpaste`·`osascript`를 인자 배열로, 3초 제한, 테스트는 가짜만).
- 읽은 글은 저장·표시 전에 가린다: API 키(`sk-`, `ghp_`·`github_pat_`, `xox*-`, `AKIA`, `AIza`), JWT, Bearer, `password=`·`비밀번호:` 류 값, 개인 키 블록, 주민등록번호, 카드 번호, 이메일, 휴대폰 번호. 그 뒤 4000자로 자른다. 비밀번호 관리자(1Password, 키체인 접근, Bitwarden, 암호, KeePassXC, LastPass, Dashlane)가 기본 제외 목록이고, 제외한 앱(이름이나 번들 ID, 설정에서 편집)이 앞에 있으면 **클립보드도 읽지 않고** 앱 이름도 남기지 않는다(`reason: "denylisted"`). 앞 앱의 이름이나 번들 ID를 알 수 없으면(osascript 실패·권한 없음 포함) 같은 이유로 아무것도 읽지 않는다(`reason: "unknown_app"`, 실패 시 닫힘).
- 최근 감지 맥락(최대 20개)은 `runtime_state`의 `perception:recent`에만 두고 감사 원장에 남기지 않는다. "최근 감지 맥락 지우기"가 정말로 지우게 하려는 것.
- 감지한 맥락은 이 기기·내 네트워크 run만 읽는다: 도구 `os_context`는 `local_only`라 클라우드 run에는 도구 목록에서 빠지고 호출해도 "unknown tool", 도구 자체도 클라우드 문맥이면 거부, MCP에는 등록하지 않는다. `os_context`를 부른 run은 `router_decision_json.local_only`가 되어 그 질문·답이 이후 클라우드 대화 기록에서 빠지고, 그 도구 결과는 `agent_run_step`·`/ws`에 개수(`{"items": n, "kept_local": true}`)만 남긴다(맥락 원문은 모델에만 간다). "최근 감지 맥락 지우기"는 `os_context`를 부른 run에서 맥락에서 나왔을 수 있는 것을 모두 지운다: 에이전트 답 본문은 "[감지 맥락이 지워져 답을 비웠어요]"로(원장 `event_log`의 `body`도), 첫 `os_context` 호출 뒤의 도구 단계는 입력·결과를 비우고(`{"cleared": true}`), 그 단계가 그린 아티팩트의 상태와 그 원장 사본은 지운 뒤 `/ws`로 알린다. 지운 시각(`runtime_state`의 `perception:cleared_at`)을 남겨, 그보다 먼저 맥락을 읽고 아직 도는 run은 이후 도구 단계와 답을 쓸 때 같은 규칙으로 비운다(run이 처음 읽은 시각 `router_decision_json.os_context_at` 기준, 지운 뒤에 처음 읽은 run은 그대로). 아직 도는 그런 run은 취소하고(대기 중이던 승인은 만료), 첫 `os_context` 뒤에 그 run이 요청한 승인의 `payload_json`(과 원장 사본)도 비운다. `os_context`를 부른 run은 그 뒤 쓰기·삭제 도구를 권한 모드와 상관없이 항상 사용자 승인을 거쳐 실행하고, 맥락이 지워진 뒤에는 어떤 도구도 부르지 못한다(`context_cleared`). 이 확인은 도구를 부르기 전 한 번에 그치지 않고, 그 run의 도구 쓰기와 승인 만들기가 잡는 쓰기 잠금(`services.write_lock`의 `WRITE_GUARD`, run 전용 세션) 안에서 쓰기 직전에 다시 해, 그 사이에 지워도 쓰지 않는다. 승인받아 이미 만든 할 일·메모 같은 객체는 사용자 데이터라 남는다. 클라우드로 보내는 opt-in은 두지 않았고, 사용자가 직접 붙여 넣거나 단축어로 보낸 글만 일반 메시지처럼 간다.
- 맥락 감지의 모든 API(설정 읽기·쓰기, 읽기, 지우기, 토큰 바꾸기, 웹훅)는 요청 주소가 루프백이나 tailnet(100.64.0.0/10, fd7a:115c:a1e0::/48)일 때만 답한다(403 `not_local`). 다른 사이트에서 온 요청(`Sec-Fetch-Site`가 `same-origin`·`none`이 아니거나 `Origin`이 `ws_allowed_origins` 밖)은 403 `cross_site`. Tailscale serve를 거친 요청(`Tailscale-User-Login`·`X-Forwarded-For`·`Forwarded` 머리글이 있거나 루프백이 아닌 주소)은 설정 읽기·쓰기와 지우기에 `ARGOS_PERCEPTION_REMOTE_USERS`(기본 비어 있음)에 든 Tailscale 로그인이 필요하고(403 `remote_user`), 지금 읽기와 토큰 바꾸기는 이 Mac에서만 된다(403 `this_mac_only`). 웹훅은 Bearer 토큰으로 따로 확인한다.
- 단축어 웹훅 `POST /api/v1/perception/shortcut`: Bearer 토큰(키체인 `perception.shortcut_token`, 설정에서 만들기·바꾸기, 응답에서 한 번만 보임, `hmac.compare_digest` 비교), 토큰이 없거나 틀리면 401 `bad_token`, 꺼져 있으면 403 `shortcut_off`. 본문 `text`(8000자)·`url`·`action`(`task`·`note`·`ask`)·`space_id`. 글은 같은 규칙으로 가리고, `url`은 사용자 정보(`user:pw@`)를 빼고 이름이 자격 증명 같은 쿼리·프래그먼트 값(`token`, `key`, `code`, `secret`, `auth`, `password`, `session`, `sig` 등)을 `[REDACTED]`로 바꾼 뒤 할 일(기본 개인 스페이스), 기억, 또는 #today(또는 지정 스페이스) 턴(`begin_turn`, 라우터·비공개 규칙 그대로)으로. 행위자는 `shortcut`.
- 동적 캔버스: 도구 `render_artifact`(`title`, `kind` html·svg·mermaid(정적)·tsx(코드가 도는 유일한 종류), `code` 10만 자, 선택 `state`)는 읽기 종류라 승인 없이 인자만 검사하고, 화면이 그 tool_call 단계의 인자를 그린다(아티팩트 표 없음, 코드는 단계에). MCP에는 등록하지 않는다(`mcp=False`).
- 아티팩트 상태는 `artifact_state`(id = render_artifact tool_call 단계 id, 스페이스와 함께 지워짐)에 `services`로 저장(원장·실시간 반영). `GET/PUT /api/v1/artifacts/{step_id}/state`, 상태 JSON 64KB까지(422 `artifact_state_size`). 처음 그릴 때 저장된 상태가 도구 인자의 `state`보다 우선. 맥락 지우기로 입력이 비워진 아티팩트(단계 `args_json`이 없음)는 PUT이 쓰기 잠금 안에서 409 `artifact_cleared`(열려 있던 화면이 지운 상태를 되살리지 못함). PUT은 `expected_updated_at`(아직 저장된 적 없으면 null)이 지금 값과 같아야 하고 아니면 409 `state_conflict`(낙관적 동시성). 프레임(워커의 `argos.version`)이 지금 적용해 둔 버전을 스스로 들고 있다가 저장 메시지마다 `base`로 함께 보내고(처음 값은 srcdoc, 화면이 `{type:"state", state, version}`을 보내면 워커가 적용할 때 바뀜), 화면은 그 `base`를 그대로 `expected_updated_at`으로 쓴다(화면 쪽 값으로 대신하지 않음). PUT은 한 번에 하나씩, 0.4초 모으며, 내 저장이 성공하면 프레임에 `{type:"saved", version, base}`를 보내 그 위에서 만든 편집이 새 버전을 기준으로 하게 한다. 409면 다시 받아 더 새 상태를 프레임에 넣고 "다른 화면에서 바뀐 상태로 맞췄어요."를 보인다(다시 저장하지 않음).
- 아티팩트는 모두 `allow-same-origin`·`allow-top-navigation`·`allow-popups`·`allow-forms` 없는 iframe에, CSP `default-src 'none'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; base-uri 'none'; form-action 'none'; object-src 'none'; media-src 'none'; frame-src 'none'; connect-src 'none'`(tsx만 `script-src 'unsafe-inline'; worker-src blob:` 추가). html·svg·mermaid는 `sandbox=""`(스크립트 없음, 자동 새로고침도 없음)이고 소스의 `<a>`·`<area>`·`<link>`·`<meta>`·`<base>`·`<form>`·`<iframe>`·`<frame>`·`<frameset>`·`<object>`·`<embed>`·`<portal>`·`<fencedframe>`는 `<x-…>`로 이름을 바꿔 무력화한다(`defuse`). mermaid는 부모에서 `securityLevel: "strict"`로 SVG로 만든 뒤 넣는다. tsx는 sucrase로 변환해 **문서가 아닌 전용 Worker**(blob)에서 Preact로 돈다(`artifactRuntime.ts`): 워커의 `location`은 읽기 전용이라 이동할 수 없고 CSP로 네트워크도 없다. Preact는 워커 안의 작은 DOM 대역에 그리고, 그 변경이 연산 목록으로 프레임의 우리 호스트 스크립트에 가서 허용 목록대로만 실제 DOM에 적용된다(요소는 이름공간별 허용 목록: HTML 이름공간의 글·목록·표·입력 요소와 SVG 이름공간의 도형·글자·그라디언트·필터 요소만 그대로, `:`가 든 이름, 모르는 이름이나 이름공간, MathML, 다른 이름공간의 이름은 모두 `<span>`으로, `on*`·URL 속성(`href`·`src`·`srcset`·`action`·`srcdoc` 등, `data:image/` `img src`만 예외)·이름공간 속성은 버림, `innerHTML`은 없음). 사용자 이벤트는 호스트가 워커로 넘긴다. 앱 코드는 워커 안에서 대역과 같은 실행 환경을 쓰므로 대역이 보낼 수 있는 메시지는 무엇이든 직접 보낼 수 있다. 그래서 호스트는 nonce 없이 워커가 보내는 모든 메시지(연산, `save_state`, `action`, `error`)를 믿지 않는 입력으로 보고 위 허용 목록·속성 검사로 거르며, 저장 기준 버전은 문자열이 아니면 null, 동작은 부모의 허용 목록과 확인 창을 거친다. 아티팩트 코드는 `argos`(`state`, `theme`, `save(state)`, `action(name, payload)`, `onState(fn)`)를 쓴다. 호스트는 `MessageChannel`을 만들어 한쪽 포트를 토큰과 함께 부모에게 한 번 넘기고 스스로 DOM에서 빠진다. 부모는 origin `"null"`, 보낸 창이 그 iframe, 토큰이 맞는 첫 포트만 프레임마다 하나 받고, 그 뒤 주고받기는 모두 그 포트로만 한다(부모가 프레임 창에 `postMessage`하지 않음). `save_state`는 0.4초 모아 PUT, 다른 화면에서 저장된 더 새 상태(`updated_at` 기준, 내 저장이 진행 중이면 기다림)는 포트로 보낸다. 같은 문서가 두 번째로 로드되면(이동) 통로를 닫고 프레임을 내린다(예비 방어). 동작은 `create_task`(제목, 선택 마감)·`send_message`(그 스페이스에 보내기)만 허용하고 매번 확인 창을 거친다(한 번에 하나). 그 밖의 요청은 막고 아티팩트 아래에 알린다. "크게 보기"는 같은 iframe을 화면 가득으로(다시 불러오지 않음, Esc로 닫기).

## 문서

- `docs/`에는 지금 유효한 결정·구조·안내만, 이유·실험·검증 기록·옛 설계안은 `experiments/`에 둔다([`README.md`](README.md)).
- 문서에는 `Phase 15a`, `P1`, `가안 A` 같은 코드 이름만 쓰지 않고 무엇인지 바로 알 수 있는 이름을 함께 쓴다.

## 에이전트 브라우저

- Playwright 헤드리스 Chromium(첫 사용 때 내려받음), 빈 프로필. 화면은 `/ws/browser`로 보내며, 대화의 노트북 카드를 누르면 앱 패널이 열리고 사용자가 직접 조작할 수 있다.
- 모델은 페이지 글로 읽고, 요청할 때만 스크린샷을 받는다. 스크린샷은 저장하지 않는다.
- 모든 트래픽은 공인 주소만 연결하는 로컬 프록시를 거친다. 제출·결제·삭제로 보이는 클릭은 항상 승인, 암호 칸 입력은 하지 않는다. MCP로는 내보내지 않는다.

## 첫 실행 셋업

- 첫 실행(0.4의 첫 시작 포함)은 전체 화면 셋업(`/setup`)으로 시작하고, 설정 → 시스템에서 다시 연다. 모델·연결·알림은 설정 화면의 컴포넌트를 그대로 쓴다.
- 0.3에서는 캘린더·LMS·모델 연결만 가져온다. 예전 DB와 키체인 항목은 읽기만 하고, 가져온 연결은 사용자가 켠다.
- 0.3이 올린 마감 일정은 같은 LMS 과제가 새로 올라간 것만, 확인을 받고 지운다.


## Anthropic ant 로그인

- Anthropic 연결은 API 키 대신 `ant` CLI 로그인을 고를 수 있다. 토큰은 `ant`가 관리하고 Argos는 저장하지 않으며, 입력한 주소와 관계없이 `api.anthropic.com`에만 보낸다. 고르지 않으면 쓰지 않는다.
