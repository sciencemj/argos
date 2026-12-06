# Argos 문서

`docs/`에는 **지금 유효한** 결정·설계·사용 안내만 둔다. 결정의 이유, 버린 대안, 실험·검증 기록, 옛 설계안과
구현 계획은 [`experiments/`](../experiments/README.md)에 있다.

## 문서 규칙

1. **`docs/`와 `experiments/`를 나눈다.**
   - `docs/`: 확정된 현재 결정, 아키텍처·설계, 사용자·개발자 안내. 지난 경과 없이 지금 기준으로 고쳐 쓴다.
   - `experiments/`: 실험 결과, 검증 기록, 벤치마크, 디자인 시안, 결정의 이유(왜 A를 고르고 B를 버렸는지, 득실, 날짜별 기록).
2. **코드 이름만 쓰지 않는다.** `P1`, `D3`, `Phase 15a`, `M3`, `H1`, `가안 A` 같은 약칭은 그대로 두지 말고
   무엇인지 바로 알 수 있는 이름을 함께 쓴다. 예: `Phase 15a: LMS 알림 요약`, `오늘 컴패니언 대시보드`, `로컬 MLX 인앱 실행`.
3. **깨진 링크 0개.** `docs/`에서 `experiments/`로 옮기거나 이름을 바꾸면 `README.md`, `README.ko.md`, `CLAUDE.md`,
   `docs/*.md`, `experiments/*.md`의 상대 링크를 함께 고친다. `docs/images/`와 `docs/promo/`는 README와
   `.github/workflows/pages.yml`이 직접 가리키므로 옮기지 않는다.

## 목록

| 문서 | 내용 |
|---|---|
| [PLAN.md](PLAN.md) | 전체 설계, 단계(Phase)별 범위와 완료 기준, 보안·동기화·볼트 안전 규칙 |
| [ai-os-plan.md](ai-os-plan.md) | Personal AI OS 리뉴얼 마스터 플랜(확정 9개 기능 및 4단계 로드맵) |
| [design-system.md](design-system.md) | 디자인 시스템: 색 토큰(라이트·다크), 글꼴, 배치, 부품, 아이콘·마스코트 |
| [decisions.md](decisions.md) | 지금 유효한 결정 요약(이유·경과는 [experiments/decision-log.md](../experiments/decision-log.md)) |
| [backlog.md](backlog.md) | 미뤄 둔 개선 사항 |
| [desktop.md](desktop.md) | 데스크톱 앱 설치·구조·업데이트·릴리스 |
| [mcp-setup.md](mcp-setup.md) | 에이전트에 Argos MCP 도구 연결 |
| [hermes-setup.md](hermes-setup.md) | Hermes 게이트웨이 연결 |
| [lms-token.md](lms-token.md) | LMS 연결 기본 방법(Canvas 액세스 토큰) |
| [lms-extension.md](lms-extension.md) | LMS 연결 대안(LearningX 브라우저 확장) |
| [sft-training.md](sft-training.md) | 툴콜 모델 SFT 데이터 추출·학습·평가 |
| `design/` | 화면 디자인 캔버스(`*.dc.html`, 라이트/다크 쌍). UI는 이것을 따른다 |
| `images/`, `promo/` | README·소개 사이트용 스크린샷과 영상(옮기지 않음) |
