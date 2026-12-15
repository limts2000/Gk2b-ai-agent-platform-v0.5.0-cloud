# Render 무료 플랜 임시 배포 가이드

대상: 시연·검증용. 운영용이 아닙니다. 설정 파일은 저장소 루트의 `render.yaml`입니다.

## 1. 배포 절차

1. 이 폴더를 GitHub 저장소로 올립니다. `.env*`, `data/`는 `.gitignore`/`.dockerignore`에 의해 제외됩니다.
2. Render 대시보드 → **New → Blueprint** → 저장소 선택. `render.yaml`을 읽어 웹 서비스 `gk2b-agent`가 만들어집니다.
3. 값 입력을 요청하는 변수(`sync: false`)는 비워 두어도 시연은 됩니다. 필요한 것만 입력합니다.
4. 빌드(Docker)가 끝나면 `https://gk2b-agent-xxxx.onrender.com` 로 접속합니다.
5. 확인: `/healthz`(200), `/readyz`(200), 첫 화면, 채팅 질의.

## 2. 환경변수 목록

### render.yaml에서 이미 지정되는 값

| 변수 | 값 | 설명 |
|---|---|---|
| `GK2B_ENV` | `cloud` | 클라우드 프로파일. 본문의 tenant/user_id는 무시되고 서버가 신원을 판정 |
| `HOST` | `0.0.0.0` | 컨테이너 외부 접속 허용 |
| `PORT` | `8080` | Dockerfile의 HEALTHCHECK 포트와 일치 |
| `GK2B_TRUSTED_PROXIES` | `1` | 신뢰할 프록시 단수. X-Forwarded-For의 해당 위치 값을 클라이언트 IP로 사용 |
| `GK2B_ALLOW_ANONYMOUS` | `true` | 로그인 없이 접속 허용(시연) |
| `GK2B_ANON_SALT` | 자동 생성 | 익명 사용자 식별자 해시용 솔트 |
| `LLM_ENABLED` | `false` | LLM 서버가 없으므로 규칙 기반 응답 |
| `GK2B_MAX_INFLIGHT` | `32` | 동시 처리 상한. 초과 시 503 + Retry-After |

### 대시보드에서 직접 입력(선택)

| 변수 | 형식 | 설명 |
|---|---|---|
| `GK2B_API_KEYS` | `sha256:tenant:user[:role]` (쉼표로 여러 개) | `python scripts/make_api_key.py --tenant researcher --user lab-kim` 의 ENTRY 값. 평문 KEY는 호출자에게만 전달 |
| `GK2B_ADMIN_TOKENS` | 64자 hex(sha256) 쉼표 구분 | 관리자 토큰 해시. `/metrics`와 상세 통계 조회용 |
| `VWORLD_API_KEY` | 문자열 | 브이월드 배경지도 키. 없으면 타일 없이 동작. 서버에만 보관되고 브라우저로 나가지 않음 |
| `DATABASE_URL` | `postgresql://...` | 설정하면 통계가 PostgreSQL에 저장됨(render.yaml의 주석 참조). 미설정이면 컨테이너 내부 SQLite |

### 필요할 때만 쓰는 값

| 변수 | 기본값 | 설명 |
|---|---|---|
| `GK2B_JWT_SECRET` | 없음 | 32자 이상. 설정하면 HS256 JWT 인증 사용. `GK2B_JWT_ISSUER`, `GK2B_JWT_AUDIENCE`와 함께 사용 |
| `GK2B_STRICT_CONFIG` | `false` | `true`면 설정 경고가 있을 때 기동을 거부. 시연에서는 켜지 마세요(아래 경고가 정상) |
| `GK2B_FORCE_HSTS` | `false` | HSTS 헤더 강제 |
| `GK2B_TILE_RPM` | `600` | 지도 타일 프록시 분당 한도(IP 기준) |
| `GK2B_SHUTDOWN_DELAY` | `5` | 종료 신호 후 드레인 대기(초) |
| `GK2B_DB_POOL_MIN` / `GK2B_DB_POOL_MAX` | | PostgreSQL 연결 풀 크기 |
| `GK2B_DB_CONNECT_TIMEOUT` / `GK2B_DB_RETRY_SECONDS` | `2` / `5` | DB 장애 시 대기·재시도 간격(초) |
| `GK2B_STATS_DB` | `data/gk2b_usage.sqlite3` | SQLite 경로. 지정하면 `DATABASE_URL`보다 우선 |
| `VWORLD_LAYER` / `VWORLD_CACHE_TTL_DAYS` / `VWORLD_TILE_CACHE_DIR` | `gray` / `30` / `data/tile-cache` | 타일 레이어·캐시 |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL_MAIN`, `LLM_MODEL_SMALL`, `LLM_TIMEOUT`, `LLM_MAX_TOKENS` | | `LLM_ENABLED=true`일 때만 사용하는 OpenAI 호환 서버 설정 |
| `GK2B_MODEL_REGISTRY` | | 모델 레지스트리 파일 경로 |

## 3. 기동 로그의 경고

`DATABASE_URL 미설정`, `인증 수단 없음`, `관리자 자격 없음` 경고가 기동 시 나오는 것은 이 시연 구성에서 정상입니다.
서버는 그대로 동작하며 모든 요청이 익명(일반 국민) 등급으로 처리됩니다.

## 4. 무료 플랜의 한계

- 15분 동안 요청이 없으면 잠들고, 다음 접속 때 깨어나는 데 약 1분이 걸립니다.
- 디스크가 비영속이라 재시작·재배포 시 SQLite 통계와 타일 캐시가 사라집니다. 유지하려면 `DATABASE_URL`을 설정합니다(무료 Postgres는 생성 30일 후 만료).
- 인스턴스가 1개라 분당 한도·캐시는 그 프로세스 안에서만 적용됩니다.
- 메모리 512MB. 이 앱은 시험에서 약 40MB를 썼으므로 여유가 큽니다.

## 5. 확인되지 않은 점

- 이 `render.yaml`은 YAML 문법과, 같은 환경변수로 서버를 직접 띄운 기동·헬스·UI 응답까지만 확인했습니다. Render에서 Blueprint를 실제 적용한 시험과 Docker 이미지 빌드는 하지 못했습니다.
- `GK2B_TRUSTED_PROXIES=1`이 Render의 실제 프록시 단수와 맞는지는 배포 후 확인이 필요합니다. 맞지 않으면 익명 방문자 일부가 같은 IP로 묶여 분당 한도를 공유할 수 있습니다. 반대 방향(스푸핑 허용)으로는 실패하지 않습니다. 단수가 다르면 값을 조정하세요.
- Render의 요금제·한도·리전 이름은 바뀔 수 있습니다. 적용 전 공식 문서를 확인하세요.
