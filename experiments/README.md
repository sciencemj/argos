# Argos 실험·기록

결정의 이유와 경과, 실험·검증 기록, 디자인 시안, 지난 설계안과 구현 계획을 둔다. 지금 유효한 결정과 안내는
[`docs/`](../docs/README.md)를 본다. 여기 문서는 쓴 당시 기준이라 현재 코드와 다를 수 있다.

| 위치 | 내용 |
|---|---|
| [decision-log.md](decision-log.md) | 날짜별 전체 결정 로그: 결정, 이유, 대체된 옛 결정, 실측 기록. 요약은 [docs/decisions.md](../docs/decisions.md) |
| [lms/materials-verification.md](lms/materials-verification.md) | LMS 주차학습 자료(PDF) 수집 실검증, 2026-10-08 |
| [lms/extension-verification.md](lms/extension-verification.md) | LearningX 확장 설치 도우미·자동 갱신 실검증, 2026-10-09 |
| [lms/assignment-verification.md](lms/assignment-verification.md) | LMS 과제 본문·과목 자료 컨텍스트 실검증, 2026-10-13 |
| [system-prompt.md](system-prompt.md) | 새 시스템 프롬프트를 작은 모델 두 개로 비교한 결과와 요청 모음(`system_prompt_eval.py`), 2026-12-24 |
| [qwen-sampling.md](qwen-sampling.md) | Qwen3.5-2B 샘플링 값별 도구 호출·표·긴 답 되풀이 측정, 2026-12-24 |
| [qwen4/README.md](qwen4/README.md) | Qwen4-35B-A3B를 약 6.5GB(앱에서는 약 8GB)로 돌리는 자체 엔진: 정확도, 속도, 병목, 앱에서 잰 값, 2026-12-25 |
| `design-explorations/` | 오늘 화면 v0.3 대시보드 시안 A·B·C(A "브리핑 컴패니언"을 채택) |
| `superpowers/specs/` | 기능별 설계안(채팅 첨부, LMS 알림 요약, 아침 요약, 칸반 마감 캘린더, 변경 내역, 모델 연결, 비공개 대화) |
| `superpowers/plans/` | 위 설계안의 단계별 구현 계획 |

새 기록을 넣을 때: 결정의 이유·버린 대안은 `decision-log.md`에 날짜와 함께, 실험·검증·벤치마크는 주제 폴더에
날짜를 넣은 파일로 둔다. 확정된 결과만 `docs/`에 한 줄로 반영한다.
