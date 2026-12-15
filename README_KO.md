# 천리안위성 2B호 AI Agent 플랫폼 — 로컬 실행 안내

현행화된 GK-2B AI Agent 플랫폼(v0.5.0)을 개인 PC에서 바로 실행하는 안내입니다.
기존 패키지에 빠져 있던 웹 UI를 추가하고, Windows/macOS/Linux 실행 파일과
포트 자동 선택, 브라우저 자동 열기를 넣었습니다.

- Python **3.10 이상**만 필요합니다.
- `pip install` 할 외부 패키지가 없습니다. Python 표준 라이브러리만 사용합니다.
- 기본 주소: <http://127.0.0.1:8080>
- 기본 설정에서는 **이 PC에서만** 접속할 수 있습니다.

## 가장 쉬운 실행 방법

ZIP 압축을 푼 뒤 운영체제에 맞는 파일을 실행하세요.

### Windows

1. `START_WINDOWS.bat`를 더블클릭합니다.
2. 검은 실행 창이 열리고 브라우저가 자동으로 열립니다.
3. 종료할 때는 실행 창에서 `Ctrl+C`를 누릅니다.

Python이 없다면 <https://www.python.org/downloads/>에서 Python 3.10 이상을 설치하세요.
설치 화면에서 **Add python.exe to PATH**를 선택하는 것이 좋습니다.

### macOS

1. `START_MAC.command`를 더블클릭합니다.
2. 보안 경고가 나오면 파일을 우클릭하고 **열기**를 선택합니다.
3. 종료할 때는 터미널 창에서 `Ctrl+C`를 누릅니다.

권한 오류가 나면 터미널에서 다음을 한 번 실행하세요.

```bash
chmod +x START_MAC.command
```

### Linux

```bash
chmod +x start_linux.sh
./start_linux.sh
```

## 터미널에서 직접 실행

```bash
python run_local.py          # Windows에서 py를 쓰는 경우: py -3 run_local.py
python3 run_local.py         # macOS/Linux
```

옵션:

```bash
python3 run_local.py --port 8090       # 포트 지정
python3 run_local.py --no-browser      # 브라우저 자동 열기 끄기
python3 run_local.py --strict-port     # 지정 포트가 사용 중이면 종료
```

8080 포트가 사용 중이면 기본적으로 8081, 8082처럼 다음 빈 포트를 자동으로 찾고,
실제 주소를 실행 창과 브라우저에 표시합니다.

같은 네트워크의 다른 기기에서 접속하게 하려면 아래처럼 실행할 수 있습니다.
신뢰할 수 있는 네트워크에서만 사용하세요. 이 프로토타입에는 로그인 기능이 없습니다.

```bash
python3 run_local.py --host 0.0.0.0 --port 8080
```

## 화면에서 할 수 있는 것

- 사용자 유형 선택: 일반 국민 / 연구자 / 유관기관
- 자연어 질문 실행과 Agent 도구 실행 추적 확인
- 산출물·지역에 따라 제목, 단위, 축 범위가 바뀌는 월별 시계열 차트 확인
  - SST: 2026년 남해 사전계산 월평균(℃)
  - 엽록소-a(mg/m³), 총부유물질(g/m³), CDOM(m⁻¹), Rrs(sr⁻¹)
  - 적조·괭생이모자반 지수(0–1), 해무 발생 빈도(%), 표준영상 상대 복사휘도
- GOCI-II 산출물 카탈로그 탐색
- 브이월드 백지도 배경의 동아시아 지도(20–53°N, 117–150°E) 확인
  - 브이월드 백지도(gray) WMTS 타일을 로컬 서버 프록시+타일 캐시로 표시
  - 인증키가 없거나 오프라인이면 단순화 해안선 배경지도로 자동 전환
  - 위경도 격자선, 국가·바다 이름, 선택 지역 점선 박스 표시
  - 산출물마다 해양 격자의 공간 패턴이 달라짐
- 플랫폼 사용자 통계 확인(요청 수·사용자 수·성공률·많이 쓴 산출물/지역)
- 산출물 키워드가 없는 질문은 임의 분석 대신 지원 산출물·지역을 안내
- OPeNDAP 데이터 접근 템플릿과 출처 확인

## 브이월드 백지도 설정(로컬 타입)

배경지도는 **브이월드 백지도**를 로컬 타입으로 사용합니다. 브라우저가 브이월드를
직접 호출하지 않고, 로컬 서버가 인증키를 붙여 타일을 받아
`data/tile-cache/`에 캐시한 뒤 제공합니다. 한 번 받은 타일은 이후 로컬 캐시에서
표시되므로 반복 실행과 오프라인 확인에 유리합니다. 인증키는 브라우저로 전송되지 않습니다.

1. 브이월드(<https://www.vworld.kr>)에 로그인해 **오픈API → 인증키 발급**에서
   **WMTS/TMS API**를 선택해 인증키를 발급받습니다.
2. `.env.local.example` 파일을 `.env.local`로 복사합니다.
3. `.env.local`에 본인 키를 넣습니다.

```text
VWORLD_API_KEY=발급받은_인증키
VWORLD_LAYER=gray
```

4. 서버를 다시 실행하면 배경지도가 브이월드 백지도로 바뀝니다.
   지도 우하단에 출처(공간정보 오픈플랫폼(브이월드))가 표시됩니다.

인증키가 없으면 기존 동아시아 단순 해안선 지도로 표시되며 나머지 기능은 그대로 동작합니다.
`.env.local`과 `data/`(타일 캐시·통계 DB)는 배포 ZIP에 포함되지 않으니, 키를 넣은 파일을
다른 사람에게 공유하지 마세요. 인증키의 유효기간·도메인 조건은 브이월드 정책에 따라
확인하세요.

## 사용자 통계 DB

서버를 처음 실행하면 로컬 SQLite 통계 DB(`data/gk2b_usage.sqlite3`)와 아래
테이블/뷰가 자동 생성됩니다. 질문을 실행할 때마다 사용자·테넌트·산출물·지역·의도·
성공 여부·응답시간이 기록되고, 화면 오른쪽 **플랫폼 사용자 통계** 카드와
`/api/stats/summary`에서 확인할 수 있습니다. 원문 질의는 저장하지 않고
SHA-256 해시와 길이만 저장합니다.

| 테이블/뷰 | 용도 |
|---|---|
| `platform_users` | 사용자·테넌트·최초/최근 접속 |
| `usage_events` | 요청별 이벤트 원장 |
| `daily_user_stats` | 일별·사용자별 집계 |
| `product_daily_stats` | 일별·산출물·지역별 집계 |
| `v_daily_platform_stats` | 일별 요청·사용자·성공률·평균 응답 |
| `v_tenant_stats` / `v_product_stats` / `v_region_stats` | 테넌트/산출물/지역별 통계 |

수동으로 테이블을 만들거나 리포트를 뽑을 수도 있습니다.

```bash
python3 scripts/init_stats_db.py     # 테이블 생성
python3 scripts/stats_report.py --days 30
```

스키마 파일은 `db/schema_sqlite.sql`(로컬)과 `db/schema_postgres.sql`(운영 PostgreSQL
목표)입니다. 운영 단계에서는 같은 테이블 이름으로 PostgreSQL에 옮기면 됩니다.

예시 질문:

```text
2026년 남해 SST 월평균 분석해줘
남해 엽록소-a 월별 시계열 분석해줘
서해 총부유물질 월별 시계열 분석해줘
제주 괭생이모자반 월별 변화 분석해줘
동해 해무 월별 변화 분석해줘
남해 적조 지수 월별 변화 분석해줘
```

## 클라우드 배포 (v0.5.0)

공공 클라우드(Kubernetes + 관리형 PostgreSQL) 배포용 개선이 들어 있습니다.
`GK2B_ENV=cloud`로 실행하면 인증(API 키/JWT), 사용자별 쿼터, 일일 한도, nonce CSP,
`/healthz`·`/readyz`·`/metrics`, JSON 로그, 우아한 종료가 활성화됩니다.

**Render 무료 플랜 임시 시연**: `render.yaml`, `docs/render_deploy.md`
개선 목록, 환경변수, 배포 순서, 남은 과제는 **`docs/cloud_deployment_guide.md`**,
매니페스트는 `deploy/k8s/`를 보세요. 로컬 실행 방식(이 문서의 나머지)은 그대로입니다.

```bash
pip install -r requirements-cloud.txt pytest
python3 -m pytest tests -q          # PostgreSQL 검증은 GK2B_TEST_DATABASE_URL 지정 시 실행
```

## 중요한 한계

이것은 **로컬 플랫폼 프로토타입**이며 운영 서비스가 아닙니다.

- 실제 LLM에 연결되어 있지 않습니다. 의도 라우팅과 도구 호출은 결정적 규칙으로 동작합니다.
- NOSC Open API/OPeNDAP 실시간 자료에 연결되어 있지 않습니다.
- SST 월평균은 패키지에 들어 있던 KHOA_NRTSST L4 사전계산값입니다.
  2026년 12월 값은 1–11일 평균입니다.
- SST를 제외한 산출물별 월별 시계열은 계절 패턴을 반영한 UI 검증용 데모
  합성 프로파일이며 실제 관측값이 아닙니다. 차트 제목에도 지역·산출물·단위와
  함께 `데모`라고 표시됩니다.
- 브이월드 백지도는 실제 배경지도이지만, 그 위에 겹치는 해양 격자값은 UI 검증용
  합성값이라 실제 관측값이 아닙니다. 인증키가 없을 때의 단순 해안선도 데모용입니다.
  운영 단계에서는 QC 육지-바다 마스크와 OPeNDAP/Open API subset 결과로 교체해야 합니다.
- OPeNDAP 주소는 템플릿입니다. 실제 dataset 경로는 운영 카탈로그와 서비스키를 확인한 뒤 확정해야 합니다.
- 쿼터는 서버 프로세스 메모리에만 저장되며 재시작하면 초기화됩니다.
  사용자 통계는 로컬 SQLite DB에 누적됩니다.

운영 단계에서는 FastAPI, LangGraph/MCP, vLLM, Qdrant/PostgreSQL,
격리된 NetCDF 분석 샌드박스, 인증·감사 로그를 연결하는 구조를 전제로 합니다.
자세한 내용은 `docs/implementation_report.md`를 보세요.

## API

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/health` | 서버 상태 |
| GET | `/api/catalog` | GOCI-II 산출물 카탈로그 |
| GET | `/api/architecture` | 5계층 플랫폼 구조 |
| GET | `/api/demo/east-asia-grid?product=CHL&region=남해` | 동아시아 데모 격자 |
| GET | `/api/basemap/config` | 브이월드 백지도 설정 상태(키 미노출) |
| GET | `/api/basemap/vworld/gray/{z}/{y}/{x}.png` | 로컬 캐시 타일 프록시 |
| GET | `/api/stats/summary?days=30` | 사용자 통계 요약 |
| GET | `/api/stats/daily` · `/api/stats/products` · `/api/stats/tenants` | 일별/산출물/테넌트 통계 |
| POST | `/api/chat` | Agent 질문 실행(통계 기록 포함) |

```bash
curl http://127.0.0.1:8080/health

curl -X POST http://127.0.0.1:8080/api/chat \
  -H "Content-Type: application/json" \
  -d '{"message":"2026년 남해 SST 월평균 분석해줘","tenant":"researcher"}'
```

Windows PowerShell에서는 `curl.exe`를 사용하세요.

## 테스트

pytest가 설치되어 있으면:

```bash
python3 -m pytest tests/ -q
```

pytest 없이 핵심 테스트만 직접 확인할 수도 있습니다.

```bash
python3 -m py_compile run_local.py app/server.py app/agent_core.py app/basemap.py app/usage_stats.py
python3 run_local.py --no-browser --port 8090
```

다른 터미널에서 `http://127.0.0.1:8090/health`를 확인하세요.

## Docker로 실행하기(선택)

Docker가 설치된 PC에서는 다음처럼 실행할 수 있습니다.

```bash
docker build -t gk2b-local-prototype .
docker run --rm -p 8080:8080 -e VWORLD_API_KEY=발급받은_인증키 gk2b-local-prototype
```

브라우저에서 <http://127.0.0.1:8080>을 엽니다.

## 폴더 구조

```text
gk2b_ai_agent_platform/
├─ START_WINDOWS.bat       Windows 더블클릭 실행
├─ START_MAC.command       macOS 더블클릭 실행
├─ start_linux.sh          Linux 실행
├─ run_local.py            포트 선택·브라우저 열기 런처
├─ .env.local.example      브이월드 인증키 설정 예시(.env.local로 복사)
├─ app/
│  ├─ agent_core.py        의도 라우팅·안내형 폴백·카탈로그·분석 코어
│  ├─ basemap.py           브이월드 백지도 로컬 타일 캐시·프록시
│  ├─ usage_stats.py       사용자 통계 DB(SQLite) 기록·조회
│  ├─ local_config.py      .env.local 로컬 설정 로더
│  ├─ model_update.py      월간 모델 갱신 게이트 로직
│  ├─ server.py            표준 라이브러리 HTTP API 서버
│  └─ static/index.html    웹 UI(백지도·통계 카드 포함)
├─ db/                     통계 DB 스키마(SQLite/PostgreSQL)
├─ scripts/                통계 DB 생성·리포트 스크립트
├─ data/                   실행 시 생성(통계 DB·타일 캐시, ZIP 미포함)
├─ tests/                  단위·서버 테스트
└─ docs/                   기존 구현 보고서와 보안 체크리스트
```

## 문제 해결

### 브라우저가 열리지 않아요

실행 창에 표시된 주소를 브라우저에 직접 입력하세요. 보통
<http://127.0.0.1:8080>입니다.

### 포트가 이미 사용 중이라고 나와요

기본 실행은 빈 포트를 자동으로 찾습니다. 직접 지정하려면:

```bash
python3 run_local.py --port 8090
```

### Windows에서 Python을 찾지 못해요

Python을 다시 설치하면서 **Add python.exe to PATH**를 선택하거나,
Microsoft Store에서 Python을 설치한 뒤 `START_WINDOWS.bat`를 다시 실행하세요.

### 화면은 열리는데 답변이 데모라고 나와요

정상입니다. 실제 관측자료 연동 전 단계라 격자 지도는 합성값으로 표시됩니다.
