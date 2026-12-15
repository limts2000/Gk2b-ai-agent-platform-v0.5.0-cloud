# 클라우드 배포 가이드 (v0.5.0)

대상: 공공 클라우드(CSAP 인증 IaaS/PaaS의 Kubernetes + 관리형 PostgreSQL)에 GK-2B AI Agent 플랫폼 배포.
코드 검증 범위와 클라우드 계정·키가 있어야만 확인 가능한 범위를 구분해 적었다.

## 1. 이번 개선 요약 (미흡 → 조치)

| # | 미흡 사항 (v0.4.0) | 위험 | 조치 (v0.5.0) | 코드 |
|---|---|---|---|---|
| 1 | 요청 본문의 `tenant`를 그대로 신뢰 | 일반 사용자가 `agency`(120 RPM)로 위장 | 클라우드 모드에서 본문 `tenant`/`user_id` 무시. API 키·JWT 검증 또는 해시 IP | `auth.py` |
| 2 | `daily_quota` 정의만 있고 집행 안 됨 | 일일 한도 무의미 | 공유 DB의 일일 성공 건수로 집행, 429 + `Retry-After` | `agent_core.py`, `usage_stats.py` |
| 3 | 쿼터가 테넌트 단위·프로세스 메모리 | 한 사용자가 테넌트 전체 한도 소진, replica별로 분리 | 사용자/IP 단위 RPM, 메모리 상한(eviction) | `ratelimit.py` |
| 4 | 통계 API 무인증 | 기관별 사용량·DB 경로 노출 | 비관리자는 집계만, 상세·`/metrics`는 관리자 전용 | `server.py` |
| 5 | SQLite 파일 통계 | 다중 replica에서 분산·유실, 요청마다 스키마 재실행 | `DATABASE_URL`이면 PostgreSQL(풀·advisory lock), 초기화 1회 | `usage_stats.py` |
| 6 | `script-src 'unsafe-inline'` | XSS 완화 약함 | 응답마다 nonce CSP, HSTS, COOP/CORP, Permissions-Policy | `server.py` |
| 7 | `/health` 하나, DB 경로 노출 | 프로브 오용, 정보 노출 | `/healthz`(liveness)·`/readyz`(DB·drain) 분리, 경로 제거 | `server.py` |
| 8 | SIGTERM 미처리, 무제한 스레드 | 롤링 업데이트 시 요청 유실, 과부하 | 종료 시 readiness off → drain → 정지, 동시 처리 상한(503), 소켓 타임아웃 | `server.py` |
| 9 | 로그에 평문 IP, 비구조화 | 개인정보·분석 곤란 | JSON 로그(요청 ID, 해시 클라이언트), 질의 원문 미기록 | `server.py` |
| 10 | 메트릭 없음 | 운영 가시성 부재 | Prometheus 텍스트 `/metrics`(지연 히스토그램·쿼터·LLM·타일) | `metrics.py` |
| 11 | 타일 프록시 무제한 | 브이월드 키 쿼터 소진 | IP별 분당 제한 | `server.py` |
| 12 | `LLM_BASE_URL`이 코드에서 미사용 | LLM 계층 부재 | vLLM(OpenAI 호환) 어댑터: 숫자·데모 표기 검증, 타임아웃, 서킷브레이커, 실패 시 원문 | `llm_client.py` |
| 13 | `"api"` 부분 문자열 라우팅 | "capital" 등이 data_access로 오분류 | 단어 경계 매칭 | `agent_core.py` |
| 14 | 모델 레지스트리를 읽기 전용 경로에 저장, 비원자적 | 컨테이너에서 쓰기 실패·파일 손상 | `GK2B_MODEL_REGISTRY`, 원자적 저장, `--approve` 없으면 승격 안 함 | `model_update.py` |
| 15 | 로그 보관 정책 없음 | 개인정보 보관기간 위반 | 보관기간 초과 사용자 단위 행 삭제 CronJob | `purge_stats.py` |
| 16 | K8s: `vllm` Service 없음, CronJob 경로 오류, 리소스 8CPU/32Gi, 보안 컨텍스트·NetworkPolicy 부재, `latest` 태그 | 배포 불가·과다 비용·횡이동 | 매니페스트 전면 재작성(아래 3장). kubeconform 21개 리소스 통과 | `deploy/k8s/` |
| 17 | 이미지: 미사용 패키지(fastapi 등) 목록, 헬스체크가 `/health` | 공격면·크기 | `requirements-cloud.txt`(psycopg만), `.dockerignore`, 비루트, SIGTERM | `Dockerfile` |

## 2. 설정 (환경변수)

`deploy/.env.example` 전체 목록 참조. 필수:

| 변수 | 설명 |
|---|---|
| `GK2B_ENV=cloud` | 클라우드 프로파일(본문 tenant 무시, 상세 통계 보호) |
| `DATABASE_URL` | 관리형 PostgreSQL(`sslmode=require`) |
| `GK2B_ANON_SALT` | 익명 식별자 해시 키(모든 replica 동일) |
| `GK2B_TRUSTED_PROXIES` | 앞단 프록시 hop 수. 직접 노출이면 `0` |
| `GK2B_API_KEYS` | `sha256hex:tenant:user[:role]`. `python scripts/make_api_key.py`로 생성 |
| `GK2B_ADMIN_TOKENS` / 관리자 키 | `/metrics`·상세 통계 접근 |

`GK2B_STRICT_CONFIG=1`이면 위 필수값 누락 시 기동을 거부한다.

## 3. 배포 순서

1. **데이터 등급·CSAP 등급 확정**(`docs/csap_security_checklist.md`), 국내 리전 선택.
2. 관리형 PostgreSQL 생성 → `DATABASE_URL`. 스키마는 기동 시 자동 생성(advisory lock으로 동시 기동 안전).
3. 이미지 빌드·푸시: `docker build -t <registry>/gk2b/agent-api:0.5.0 .` 후 `deploy/k8s/*.yaml`의 이미지 교체(운영은 digest 고정).
4. 시크릿 생성: `deploy/k8s/secrets.example.yaml` 참고, Secret Manager 연동 권장.
5. `kubectl apply -f deploy/k8s/platform.yaml` (도메인, 인그레스 클래스, DB 서브넷 CIDR `CHANGE_ME` 교체).
6. 브이월드 인증키에 **서비스 도메인 등록**(키는 도메인 조건이 있음). 타일 캐시·재배포 허용 범위는 브이월드 이용약관으로 확인.
7. GPU 노드풀 확보 후 `vllm.yaml` 적용(`<PINNED_TAG>` 교체, 가중치 반입). 평가 게이트 통과 전까지 `LLM_ENABLED=false` 유지.
8. 부하 시험: `scripts/load_test.py`(URL을 서비스 주소로) → replica·리소스·GPU 수 확정.
9. 모니터링: `/metrics`를 관리자 토큰으로 수집, 경보(5xx 비율, p95 지연, `quota_rejected`, `llm_error`, `/readyz` 실패).

## 4. 운영 메모

- RPM 제한은 **파드 단위**다. replica N개이면 실효 한도가 최대 N배이므로 Ingress/API Gateway에서 전역 제한을 병행한다. 일일 한도는 DB 기준이라 replica와 무관하다.
- 익명 사용자는 IP 해시로 구분한다. NAT 뒤 다수 사용자는 하나로 보일 수 있다. 연구자·기관은 API 키를 발급한다.
- 비대칭 키 OIDC(RS256)는 앱이 직접 검증하지 않는다. API Gateway에서 검증하고 앱에는 API 키 또는 HS256 토큰으로 전달한다.
- 타일 캐시는 파드별 emptyDir이다(재시작 시 소실, 정확성 영향 없음). 공유가 필요하면 Object Storage로 교체한다.

## 5. 아직 남은 것 (이 패키지로 해결되지 않음)

1. **실데이터 연동**: 산출물 시계열·격자는 여전히 데모 합성값(SST 사전계산 제외). NOSC 서비스키·OPeNDAP dataset 경로 확정 후 데이터 접근 계층을 구현해야 한다. 대민 공개 전 이 한계를 화면에 명시한다(UI에 `데모 데이터 포함` 표시).
2. **분석 샌드박스**: NetworkPolicy만 제공. 격리 Job 실행기(gVisor 등 RuntimeClass, 일회성 Job)는 미구현. 현재 분석은 결정적 코드라 필요하지 않으나 LLM 생성 코드 실행 전에 필수.
3. **Qdrant/RAG, 평가셋·평가 하니스**: 미구현. 월간 갱신 CronJob은 평가 결과 파일이 없으면 후보를 기각한다.
4. 클라우드 계정이 필요한 검증(실제 Ingress/LB, 관리형 PG 연결, GPU 부하)은 수행하지 못했다. Docker 이미지 빌드도 이 환경에서는 실행하지 못했다.
