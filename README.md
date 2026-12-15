# 천리안위성 2B호 AI Agent 플랫폼

공공 클라우드 기반 GOCI-II 해양위성정보 AI Agent 플랫폼 앱입니다.
로컬 프로토타입에서 개선한 내용을 원본 `gk2b_ai_agent_platform` 앱에
현행화한 버전(v0.4.0)입니다. Python 3.10 이상, 표준 라이브러리만으로
실행되며 `pip install`이 필요 없습니다.

## 현행화 내역 (프로토타입 → 앱 반영)

- 웹 UI 추가: 자연어 질문, Agent 실행 추적, 산출물 카탈로그, 플랫폼 구조
- 산출물·지역별 시계열 차트: 제목·단위·축 범위·계절 패턴이 산출물에 따라 변경
  (SST는 2026년 남해 사전계산 월평균, 그 밖의 산출물은 `데모` 표기 합성 프로파일)
- 동아시아 배경지도(20–53°N, 117–150°E): 위경도 격자, 국가·바다 이름,
  선택 지역 점선 박스, 산출물별 해양 격자 패턴
- 브이월드 백지도(로컬 타입): 서버 프록시 + 로컬 타일 캐시(`data/tile-cache/`),
  인증키는 브라우저에 노출되지 않으며, 키가 없으면 단순 해안선으로 자동 전환
- 사용자 통계 DB: 로컬 SQLite 자동 생성, 화면 통계 카드와 통계 API 제공
  (원문 질의는 저장하지 않고 해시·길이만 저장)
- 안내형 폴백: 산출물 키워드가 없는 질문은 임의 분석 대신 지원 범위 안내
- 실행 파일: Windows/macOS/Linux 런처, 포트 자동 선택, 브라우저 자동 열기
- 서버 강화: localhost 기본 바인딩, 본문 크기 제한, 테넌트 검증, 보안 헤더

## 실행 (로컬)

ZIP 압축을 푼 뒤 운영체제에 맞는 파일을 실행하세요.

- Windows: `START_WINDOWS.bat` 더블클릭
- macOS: `START_MAC.command` 더블클릭 (보안 경고 시 우클릭 → 열기)
- Linux: `./start_linux.sh`

터미널에서는 다음처럼 실행합니다. 기본 주소는 <http://127.0.0.1:8080>이며,
8080이 사용 중이면 다음 빈 포트를 자동으로 찾습니다. 종료는 `Ctrl+C`입니다.

```bash
python3 run_local.py                 # --port 8090 / --no-browser / --strict-port
python3 run_local.py --host 0.0.0.0  # LAN 공개 시에만 (로그인 없음, 주의)
cd app && python3 server.py          # API 서버만 직접 실행
```

## 브이월드 백지도 설정

1. 브이월드(<https://www.vworld.kr>) 로그인 → 오픈API → 인증키 발급에서
   **WMTS/TMS API**를 선택해 인증키를 발급받습니다.
2. `.env.local.example`을 `.env.local`로 복사하고 키를 넣습니다.

```text
VWORLD_API_KEY=발급받은_인증키
VWORLD_LAYER=gray
```

3. 다시 실행하면 배경지도가 브이월드 백지도로 표시되고, 지도에 출처
   (공간정보 오픈플랫폼(브이월드))가 표기됩니다.

`.env.local`과 `data/`는 배포 ZIP에 포함되지 않습니다. 키를 넣은 파일을
공유하지 마세요.

## 사용자 통계 DB

첫 실행 시 `data/gk2b_usage.sqlite3`에 아래 테이블/뷰가 자동 생성되고,
질문마다 사용자·테넌트·산출물·지역·의도·성공 여부·응답시간이 기록됩니다.

| 테이블/뷰 | 용도 |
|---|---|
| `platform_users` | 사용자·테넌트·최초/최근 접속 |
| `usage_events` | 요청별 이벤트 원장 |
| `daily_user_stats` | 일별·사용자별 집계 |
| `product_daily_stats` | 일별·산출물·지역별 집계 |
| `v_daily_platform_stats` | 일별 요청·사용자·성공률·평균 응답 |
| `v_tenant_stats` / `v_product_stats` / `v_region_stats` | 테넌트/산출물/지역별 통계 |

```bash
python3 scripts/init_stats_db.py        # 테이블 수동 생성
python3 scripts/stats_report.py --days 30
```

스키마: `db/schema_sqlite.sql`(로컬), `db/schema_postgres.sql`(운영 PostgreSQL).

## API

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/health` | 서버 상태·버전·배경지도/통계 DB 상태 |
| GET | `/api/catalog` | GOCI-II 산출물 카탈로그 |
| GET | `/api/architecture` | 5계층 플랫폼 구조 |
| GET | `/api/demo/east-asia-grid?product=CHL&region=남해` | 동아시아 데모 격자 |
| GET | `/api/basemap/config` | 브이월드 백지도 설정 상태(키 미노출) |
| GET | `/api/basemap/vworld/gray/{z}/{y}/{x}.png` | 로컬 캐시 타일 프록시 |
| GET | `/api/stats/summary?days=30` | 사용자 통계 요약 |
| GET | `/api/stats/daily` · `/api/stats/products` · `/api/stats/tenants` | 일별/산출물/테넌트 통계 |
| POST | `/api/chat` | Agent 질문 실행(통계 기록 포함) |

테넌트: `public`(20 RPM) / `researcher`(60 RPM) / `agency`(120 RPM)

```bash
curl -X POST http://127.0.0.1:8080/api/chat \
  -H "Content-Type: application/json" \
  -d '{"message":"2026년 남해 SST 월평균 분석해줘","tenant":"researcher"}'
```

## 테스트

```bash
python3 -m pytest tests/ -q
python3 scripts/load_test.py    # 서버 실행 중일 때
```

## 배포

- Docker: `docker build -t gk2b/agent-api:0.4.0 . && docker run -p 8080:8080 -e VWORLD_API_KEY=... gk2b/agent-api:0.4.0`
- Compose: `deploy/docker-compose.yml` (통계 DB·타일 캐시는 `gk2b-data` 볼륨에 보존)
- Kubernetes: `deploy/k8s/platform.yaml`, `deploy/k8s/vllm.yaml` (이미지·시크릿 교체 필요)
- 환경변수: `deploy/.env.example` → 시크릿 매니저/K8s Secret으로 주입. 실제 값 커밋 금지.
- 운영 스택 의존성: `requirements-prod.txt`

## 폴더 구조

```text
gk2b_ai_agent_platform/
├─ START_WINDOWS.bat / START_MAC.command / start_linux.sh
├─ run_local.py            포트 선택·브라우저 열기 런처
├─ .env.local.example      브이월드 인증키 설정 예시
├─ app/
│  ├─ agent_core.py        의도 라우팅·안내형 폴백·카탈로그·시계열·격자
│  ├─ basemap.py           브이월드 백지도 로컬 타일 캐시·프록시
│  ├─ usage_stats.py       사용자 통계 DB 기록·조회
│  ├─ local_config.py      .env.local 로더
│  ├─ model_update.py      월간 모델 갱신 게이트
│  ├─ server.py            HTTP API 서버
│  └─ static/index.html    웹 UI
├─ db/                     통계 DB 스키마(SQLite/PostgreSQL)
├─ deploy/                 Compose·Kubernetes·환경변수 예시
├─ scripts/                통계 DB 생성·리포트·부하 테스트
├─ tests/                  단위·서버 테스트
└─ docs/                   구현 보고서·CSAP 보안 체크리스트
```

## 주의 (현재 한계)

- 실제 LLM·NOSC 실시간 자료에는 아직 연결되지 않았습니다. 의도 라우팅과
  도구 호출은 결정적 규칙으로 동작합니다.
- SST 월평균은 실측 기반 사전계산값(KHOA_NRTSST L4, 2026-01-01–12-11)이며
  12월은 1–11일 평균입니다. 그 밖의 시계열과 해양 격자값은 UI 검증용
  데모 합성값으로, 차트 제목에 `데모`라고 표시됩니다.
- 브이월드 백지도는 실제 배경지도이지만 그 위의 격자값은 데모입니다.
  인증키가 없을 때의 단순 해안선도 데모용입니다.
- OPeNDAP dataset 경로는 운영 카탈로그 확인 후 확정해야 합니다.
- 실제 공공 클라우드 운영에는 기관 계정, GPU, CSAP 등급, NOSC Open API
  서비스키, 브이월드 운영용 인증키가 필요합니다.
  자세한 내용은 `docs/implementation_report.md`, `docs/csap_security_checklist.md` 참조.
