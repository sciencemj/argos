# 프로바이더 모델 고르기 구현 계획

**Spec:** [설계](../specs/2026-12-24-provider-model-picker-design.md). 이 세션에서 직접 구현, 묶음마다 테스트 먼저, 묶음마다 커밋.

## 1. 모델 목록 API (백엔드)

- `model_list.py`: `list_models(provider, key, ...) -> list[tuple[id, label]]`, 실패는 `models_unreachable`·`models_auth`·`strata_address`.
- `POST /providers/models`(`ProviderProbe`: 저장 전 값, `provider_id`면 저장된 키 사용), `GET /providers/{id}/models`
  (기본 모델을 맨 앞에 포함, 실패해도 200 + `error`). 응답 `ProviderModels {models: [{id, label, locality, efforts}], complete, error}`.
- `/strata/models` 제거. 테스트: `tests/test_model_list.py`.

## 2. 앱 안 MLX는 연결 하나 (백엔드)

- `POST /mlx/models/{key}/use`: 있는 `mlx_local` 연결을 재사용. 봇이 쓰는 모델도 "사용 중".

## 3. 화면

- `modelPicker.tsx`: `ModelMenu`(검색 + 묶음 목록), `ModelField`(한 프로바이더, 직접 입력 가능), `ChatModelMenu`, `useSpaceModel`.
- `ProvidersSection`, `RouterSection`, `botDialog`, `chat.tsx`에 연결.

## 4. 확인

- 별도 스택에서 실제 화면(라이트·다크·모바일), 전체 테스트·린트, 문서·CHANGELOG.

## 놓치기 쉬운 경우 (테스트로 고정)

1. 목록 서버가 꺼져 있음 → 기본 모델은 고를 수 있고 직접 입력도 됨.
2. 기억한 모델의 연결이 꺼지거나 지워짐 → "자동"으로 보냄.
3. 스페이스가 나중에 비공개가 됨 → 기억한 클라우드 모델을 쓰지 않음.
4. 키가 틀림 → 연결 실패와 구분되는 문구.
5. 모델이 수백 개 → 검색.
