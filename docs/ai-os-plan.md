# Argos AI OS 리뉴얼 계획 (그린필드 재구축)

`main` 브랜치(`v0.3.0`)를 동결한 상태에서 `feat/ai-os-renewal` 브랜치의 기존 코드베이스를 비우고, [`docs/design-system.md`](design-system.md)의 핵심 요소와 메인 컬러 토큰만 유지한 채(3D 모델 제외) **Personal AI OS(능동형 개인 AI 운영체제)**로 처음부터 다시 구축하는 마스터 플랜이다.

---

## 1. 정체성과 원칙

- **핵심 정체성**: AI가 맥락·프로세스·권한·지식을 OS 레이어에서 관리하고, 사용자는 의도 전달·승인·대화에만 집중한다.
- **로컬 우선 · 프라이버시 경계**: 개인 데이터와 백그라운드 판단(라우팅·분류·요약·Dreaming·문서 파싱)은 기본적으로 이 Mac 안에서 돌며, 클라우드 전송은 사용자가 허용한 범위와 명시적 요청으로 제한한다.
- **그린필드 단순화**: 과거 학업 대시보드 잔재(`course` vs `project` 분리, `Feed` vs `Chat` 이중화, `Hermes`·`/debate`·`ICS` 하드코딩)를 처음부터 없애고, 범용 **`Space` + 단일 `event_log`(감사·롤백·영속 버스 통합) + 커넥터 인터페이스** 위에 모든 기능을 올린다.
- **데이터 & 캘린더 호환**: 개발 환경은 빈 새 DB로 시작하되, iCloud CalDAV 동기화(기존 `Argos` / `Argos · 영역` 캘린더, UID 규칙, `EXDATE` 예외 처리, 마감 접두어 없음)는 `v0.3`과 호환되도록 유지한다.

---

## 2. 확정된 핵심 기능 (9개 OS 프리미티브 + 기본 제품 기능)

### OS 프리미티브 (9개)
1. **LLM 라우터 모델**: 로컬 판단 모델(`Tev1-0.8B`/`4B` 인앱 MLX, 미설치 시 규칙 폴백)이 요청의 복잡도·도구 필요성·프라이버시·예산을 판별해 `Local Fast` / `Standard` / `Frontier·Coding` 티어로 자동 분배. 답변마다 라우팅 결과 표시 + 원클릭 "더 강한 모델로 다시 답하기(Escalate)".
2. **글로벌 Command & Intent Bar**: 글로벌 단축키(`⌘⇧Space`)로 어디서든 자연어 의도를 입력해 검색·일정·할 일·봇·자동화·파일 작업을 한 곳에서 실행하는 OS 셸.
3. **Process Manager / Activity Center**: 실행 중인 봇·코딩 잡·Dreaming·문서 파싱/인덱싱·동기화를 한눈에 보고 일시정지·취소·로그·토큰 사용량을 제어.
4. **Undo / Audit Ledger**: 단일 `event_log`(`before`/`after` 포함)를 OS 레벨 자율 행동 감사 타임라인 + 원클릭 롤백 원장으로 제공.
5. **Resource Budgets**: 토큰·API 비용·로컬 MLX 메모리·실행 시간 상한을 OS 레벨에서 통제하고 LLM 라우터와 연동(한도 임박 시 비중요 작업 자동 로컬 하향).
6. **Durable Event Bus + Trigger/Automation 엔진**: `event_log` 기반 영속 이벤트 버스 위에 시간(크론)·파일 변경·커넥터 이벤트를 조건으로 봇 실행 + 승인 게이트 자동화 구축.
7. **Connector 모듈화 + Web Push**: 학교 LMS(LearningX/Canvas)·iCloud 캘린더·옵시디언·GitHub 등을 켜고 끄는 커넥터 모듈로 분리하고, Tailscale PWA/모바일로 직접 Web Push 전송.
8. **Docling + Hybrid RAG 파이프라인**: `Docling` 기반 구조화 문서 파싱(PDF 표·수식·슬라이드·스캔 OCR, DOCX/PPTX/XLSX) → 청킹 → 로컬 임베딩(`sqlite-vec` + `FTS5` trigram) → RRF 하이브리드 검색으로 출처(`파일 · 페이지/섹션`) 포함 반환.
9. **Opt-in OS Perception + Dynamic Canvas**: 사용자가 명시적으로 켠 범위(클립보드·활성 창·macOS 단축어)만 선택적 감지하고, `render_artifact`를 인터랙티브 미니 앱으로 승격.

### 유지·재구축할 기본 제품 기능
- 네이티브 에이전트 하네스(권한 모드·인라인 승인·도구·비공개 대화), 통합 모델 연결(URL + Claude Code + Codex + 인앱 MLX), 사용자 봇(`봇 +`), 오늘 컴패니언(`/today`) + 메인 채팅 + Dreaming, MCP 서버(`/mcp`), 일일 DB 백업 및 Tauri v2 데스크톱 앱·자동 업데이트.

---

## 3. 그린필드 단계별 구현 로드맵

### 단계 0: 커널 & 얇은 셸 (Kernel & Thin Shell)
- **데이터 커널**: SQLite(WAL) + Alembic, 범용 `space` + 타입별 핵심 테이블(`task`, `event`, `memory`, `message`, `bot`, `approval`).
- **통합 `event_log`**: 모든 쓰기 경로가 `before`/`after`를 남기며 **감사 로그 · Undo 원장 · 영속 Event Bus · 실시간 WebSocket**의 단일 원천으로 동작.
- **Job Supervisor**: 모든 백그라운드 태스크·봇·동기화의 생명주기·취소·종료 정리(`engine.dispose()` 전 완전 대기)를 일원화.
- **얇은 셸**: React 19 + Vite + Tailwind v4 + [`docs/design-system.md`](design-system.md) 토큰/컴포넌트(접을 수 있는 사이드바, 연결이 끊겼을 때만 뜨는 알림, 활동/프로세스 화면). 데스크톱 셸과 백업은 단계 4.

### 단계 1: 런타임 · LLM 라우터 · 예산 · 권한 (Runtime, Router & Budgets)
- **통합 모델 연결 & 인앱 MLX**: URL 프로바이더 + Claude Code SDK + Codex + 인앱 MLX(`Qwen3.5-2B`, `LFM3-1.7B`, `Tev1-0.8B`/`4B` 다운로드·60초 idle 언로드).
- **네이티브 하네스 & 권한**: `auto_edit`/`ask`, 인라인 승인, 파일 경로 가드, 비공개 대화.
- **LLM 라우터 모델**: `Tev1` MLX 기반 3티어(`Local Fast` / `Standard` / `Frontier·Coding`) 자동 라우팅 + 규칙 폴백 + 답변 라우팅 배지 및 원클릭 에스컬레이션.
- **Resource Budgets**: 토큰·비용·로컬 메모리·실행 시간 예산 설정 및 라우터 연동(한도 임박 시 자동 로컬 하향).

### 단계 2: OS 셸 · 오늘 컴패니언 · 기본 뷰 (Shell, Companion & Core Views)
- **글로벌 Command & Intent Bar**: `⌘⇧Space` 확장 OS 셸(자연어 의도 실행·검색·빠른 캡처).
- **오늘 컴패니언(`/today`) + 메인 채팅 + Dreaming**: 브리핑, 하루 리본, 제안 카드, 메인 채팅, 로컬 전용 주기적 Dreaming.
- **Process Manager & Undo Ledger 화면**: 실행 중 작업 관제(일시정지·취소·로그) + 자율 행동 감사 타임라인·원클릭 롤백.
- **Space 기본 뷰 & MCP 서버**: Space별 대화·할 일·일정·봇 관리(`봇 +`) 및 `/mcp` 서버.

### 단계 3: 지식 엔진 — Docling + Hybrid RAG (Knowledge Engine)
- **커넥터 인터페이스(로컬 소스)**: 채널 업로드·연결 폴더·옵시디언 볼트 변경 감지 → `event_log` 기반 자동 파이프라인.
- **Docling 파싱 워커**: PDF/DOCX/PPTX/XLSX/Markdown 구조화 파싱(`pypdf` 폴백, Process Manager 진행률 표시).
- **Hybrid RAG 인덱스**: `sqlite-vec` + 로컬 임베딩 + `FTS5` trigram RRF 결합 → 출처(`파일 · 페이지/섹션`) 포함 `search_knowledge`.

### 단계 4: 외부 커넥터 · 자동화 · Web Push → 컷오버 (Connectors, Triggers & Cutover)
- **외부 커넥터 모듈**: iCloud CalDAV, 학교 LMS(Canvas/LearningX), GitHub 등을 설정에서 켜고 끄는 모듈로 제공.
- **Trigger / Automation 엔진**: 크론·파일 변경·커넥터 이벤트 → 자연어 규칙 → 봇 초안 작성 + 승인 게이트.
- **Web Push**: Tailscale PWA 및 macOS 네이티브 알림으로 브리핑·승인 요청 직접 전송.
- **데스크톱 앱·백업**: Tauri v2 데스크톱 셸(PyInstaller 서버 사이드카, 메뉴 막대 상주, `make app`/`make release` 복원)과 일일 DB 백업.
- **컷오버**: `v0.3.0`에서 새 AI OS로 전환(데스크톱 앱 서명·자동 업데이트 검증).

### 단계 5: 컷오버 이후 — 선택적 OS 맥락 감지 & 동적 캔버스 (Ambient & Dynamic Apps)
- **Opt-in OS Perception**: 클립보드·활성 창·macOS 단축어 선택적 연동(기본 꺼짐).
- **Dynamic Canvas**: `render_artifact`를 양방향 인터랙티브 미니 앱으로 승격.

---

## 4. 완료 기준 (각 단계 공통)

- `make api-types`, `make lint`, `make test`, `alembic check` 전체 통과.
- 외부 시스템(모델·문서 파서·커넥터·OS API)은 테스트용 fake와 함께 구현.
- 코드 리뷰어(Codex) 최종 `APPROVE` 후 기능 단위로 `feat/ai-os-renewal`에 커밋.
