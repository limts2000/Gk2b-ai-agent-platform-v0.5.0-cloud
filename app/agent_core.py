"""GK2B / GOCI-II AI Agent core (MVP).

Design rule from the report: the LLM does not invent numbers.
Routing and tool calls are deterministic in this MVP; in production the
same tool contracts are exposed to the LLM (LangGraph/MCP) and the model
only plans, calls tools, and explains tool results with citations.
"""
from __future__ import annotations

import hashlib
import math
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

try:
    from ratelimit import SlidingWindowLimiter
    from settings import data_mode
except ImportError:  # package import
    from app.ratelimit import SlidingWindowLimiter
    from app.settings import data_mode

KST = timezone(timedelta(hours=9))

# --- Real, previously computed NOSC SST monthly means (2026, South Sea) ---
# Source: KHOA_NRTSST L4, 33-35.5N / 126-129.5E, 2026-01-01..2026-12-11.
SST_MONTHLY_2026 = [
    {"month": 1, "mean": 14.72}, {"month": 2, "mean": 13.39},
    {"month": 3, "mean": 14.05}, {"month": 4, "mean": 15.80},
    {"month": 5, "mean": 19.10}, {"month": 6, "mean": 22.85},
    {"month": 7, "mean": 26.09}, {"month": 8, "mean": 27.93},
    {"month": 9, "mean": 26.38}, {"month": 10, "mean": 23.84},
    {"month": 11, "mean": 19.97}, {"month": 12, "mean": 17.90, "note": "1-11일"},
]

CATALOG = [
    {"code": "GOCI2_L1B", "name": "표준영상 L1B", "level": "L1B",
     "keywords": ["표준영상", "l1b", "복사", "rgb", "영상"],
     "unit": "radiance", "resolution": "250m (LA)", "cadence": "주간 매시간, LA 1일 10회 / FD 1일 1회",
     "format": "NetCDF, JPG", "access": "웹 다운로드, 웹디렉토리, OPeNDAP, Open API"},
    {"code": "CHL", "name": "엽록소-a 농도 (Chlorophyll-a)", "level": "L2",
     "keywords": ["엽록소", "클로로필", "chlorophyll", "chl", "식물플랑크톤"],
     "unit": "mg/m3", "resolution": "250m (LA)", "cadence": "주간 매시간",
     "format": "NetCDF", "access": "OPeNDAP subset, Open API"},
    {"code": "SPM", "name": "총부유물질 농도 (SPM/TSM)", "level": "L2",
     "keywords": ["총부유", "부유물질", "탁도", "spm", "tsm", "sediment"],
     "unit": "g/m3", "resolution": "250m (LA)", "cadence": "주간 매시간",
     "format": "NetCDF", "access": "OPeNDAP subset, Open API"},
    {"code": "CDOM", "name": "유색용존유기물 (CDOM)", "level": "L2",
     "keywords": ["용존유기물", "cdom", "유기물"],
     "unit": "1/m", "resolution": "250m (LA)", "cadence": "주간 매시간",
     "format": "NetCDF", "access": "OPeNDAP subset, Open API"},
    {"code": "RRS", "name": "원격탐사반사도 (Rrs)", "level": "L2",
     "keywords": ["반사도", "rrs", "해색"],
     "unit": "sr-1", "resolution": "250m (LA)", "cadence": "주간 매시간",
     "format": "NetCDF", "access": "OPeNDAP subset, Open API"},
    {"code": "RED_TIDE", "name": "적조 탐지", "level": "L2/활용",
     "keywords": ["적조", "red tide", "유해조류", "habs"],
     "unit": "index/class", "resolution": "250m-1km", "cadence": "주간 매시간-일별",
     "format": "NetCDF, PNG", "access": "활용산출물, OPeNDAP"},
    {"code": "SARGASSUM", "name": "부유조류·괭생이모자반", "level": "L2/활용",
     "keywords": ["괭생이모자반", "모자반", "부유조류", "sargassum"],
     "unit": "index/class", "resolution": "250m-1km", "cadence": "일별-시간별",
     "format": "NetCDF, PNG", "access": "활용산출물, OPeNDAP"},
    {"code": "SEA_FOG", "name": "해무 탐지", "level": "L2/활용",
     "keywords": ["해무", "안개", "sea fog"],
     "unit": "class", "resolution": "250m-1km", "cadence": "주간 매시간",
     "format": "NetCDF, PNG", "access": "활용산출물"},
    {"code": "SST_APP", "name": "해수면온도 SST (활용 융합산출물)", "level": "활용 L4",
     "keywords": ["해수면온도", "수온", "sst", "표층수온"],
     "unit": "degC", "resolution": "1km (0.01deg)", "cadence": "일별",
     "format": "NetCDF, PNG", "access": "활용산출물, OPeNDAP (KHOA_NRTSST/KHOA_SST)",
     "note": "GOCI-II 해색 자체 산출물이 아니라 다중위성·현장자료 융합 활용산출물"},
]

REGIONS = {
    "남해": {"lat": [33.0, 35.5], "lon": [126.0, 129.5]},
    "서해": {"lat": [34.0, 38.0], "lon": [124.0, 126.5]},
    "동해": {"lat": [35.0, 40.0], "lon": [129.0, 132.0]},
    "제주": {"lat": [32.8, 34.0], "lon": [126.0, 127.2]},
    "여수": {"lat": [34.3, 35.0], "lon": [127.3, 128.0]},
    "한반도": {"lat": [33.0, 39.0], "lon": [124.0, 132.0]},
}

TENANTS = {
    "public": {"label": "일반 국민", "rpm": 20, "daily_quota": 200},
    "researcher": {"label": "연구자", "rpm": 60, "daily_quota": 2000},
    "agency": {"label": "유관기관", "rpm": 120, "daily_quota": 10000},
}


def _seconds_until_kst_midnight() -> int:
    now = datetime.now(KST)
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((midnight - now).total_seconds()))


class Quota:
    """Per-subject RPM limiter plus a daily cap.

    * ``subject`` (user id or hashed IP) gets its own bucket, so one heavy
      user can no longer exhaust the limit of everyone in the same tenant.
    * RPM state is per process. With N replicas the effective limit is up to
      N x rpm unless the load balancer uses client affinity; enforce the
      hard global limit at the API Gateway/WAF layer as well.
    * ``daily_used`` is supplied by the caller from the shared statistics
      database (PostgreSQL), so the daily cap holds across replicas and restarts.
    """

    def __init__(self, max_subjects: int = 50_000):
        self._limiter = SlidingWindowLimiter(window=60.0, max_keys=max_subjects)
        self.used: dict[str, int] = {}

    def check(self, tenant: str, subject: str | None = None,
              daily_used: int | None = None) -> dict:
        cfg = TENANTS.get(tenant, TENANTS["public"])
        key = f"{tenant}:{subject}" if subject else tenant
        base = {"rpm": cfg["rpm"], "daily_quota": cfg["daily_quota"]}
        if daily_used is not None:
            base["used_today"] = daily_used
            if daily_used >= cfg["daily_quota"]:
                return {"allowed": False, "reason": "일일 한도 초과", "code": "daily_quota_exceeded",
                        "retry_after": _seconds_until_kst_midnight(), **base}
        allowed, used_minute, retry = self._limiter.hit(key, cfg["rpm"])
        if not allowed:
            return {"allowed": False, "reason": "RPM 초과", "code": "rpm_exceeded",
                    "retry_after": retry, "used_minute": used_minute,
                    "used_total": self.used.get(key, 0), **base}
        self.used[key] = self.used.get(key, 0) + 1
        if len(self.used) > 50_000:      # bounded memory
            self.used.clear()
        return {"allowed": True, "used_minute": used_minute,
                "used_total": self.used[key], **base}


def search_catalog(query: str, allow_fallback: bool = True) -> list[dict]:
    q = query.lower()
    scored = []
    for item in CATALOG:
        score = sum(2 + min(len(k), 6) for k in item["keywords"] if k.lower() in q)
        if item["code"].lower() in q:
            score += 10
        if score:
            scored.append((score, item))
    scored.sort(key=lambda x: -x[0])
    if scored:
        return [item for _, item in scored[:4]]
    return CATALOG[:4] if allow_fallback else []


def parse_region(query: str) -> tuple[str, dict]:
    for name, box in REGIONS.items():
        if name in query:
            return name, box
    return "남해", REGIONS["남해"]


# --- Product-specific monthly time-series profiles (local prototype) ---
# SST uses the precomputed values above. Every other product uses a clearly
# labelled DEMO seasonal profile so the UI can show how the chart, unit,
# scale and title change by product. These demo values are not observations.
SERIES_PROFILES = {
    "GOCI2_L1B": {
        "short_name": "표준영상 상대 복사휘도", "unit": "상대 지수", "decimals": 2,
        "base": 0.62, "amplitude": 0.14, "peak_month": 6,
        "minimum": 0.05, "maximum": 1.0,
        "note": "태양고도가 높은 여름철에 커지는 상대 복사휘도 데모 프로파일",
    },
    "CHL": {
        "short_name": "엽록소-a 농도", "unit": "mg/m³", "decimals": 2,
        "base": 1.75, "amplitude": 1.05, "peak_month": 4,
        "secondary_month": 10, "secondary_amplitude": 0.85,
        "minimum": 0.05, "maximum": None,
        "note": "봄철 식물플랑크톤 증가와 가을철 2차 증가를 반영한 데모 프로파일",
    },
    "SPM": {
        "short_name": "총부유물질 농도", "unit": "g/m³", "decimals": 1,
        "base": 8.0, "amplitude": 4.6, "peak_month": 7,
        "secondary_month": 9, "secondary_amplitude": 1.2,
        "minimum": 0.1, "maximum": None,
        "note": "여름철 강우·하천 유입으로 탁도가 높아지는 데모 프로파일",
    },
    "CDOM": {
        "short_name": "유색용존유기물(CDOM)", "unit": "m⁻¹", "decimals": 3,
        "base": 0.18, "amplitude": 0.07, "peak_month": 7,
        "minimum": 0.01, "maximum": None,
        "note": "여름철 육상 유입 증가를 반영한 데모 프로파일",
    },
    "RRS": {
        "short_name": "원격탐사반사도(Rrs)", "unit": "sr⁻¹", "decimals": 4,
        "base": 0.0080, "amplitude": 0.0024, "peak_month": 5,
        "minimum": 0.0005, "maximum": None,
        "note": "봄철 해색 변화에 따라 달라지는 반사도 데모 프로파일",
    },
    "RED_TIDE": {
        "short_name": "적조 탐지 지수", "unit": "지수(0–1)", "decimals": 2,
        "base": 0.20, "amplitude": 0.27, "peak_month": 8,
        "minimum": 0.02, "maximum": 1.0,
        "note": "수온이 높은 여름철에 높아지는 적조 위험 데모 프로파일",
    },
    "SARGASSUM": {
        "short_name": "부유조류·괭생이모자반 분포 지수", "unit": "지수(0–1)", "decimals": 2,
        "base": 0.27, "amplitude": 0.24, "peak_month": 5,
        "minimum": 0.02, "maximum": 1.0,
        "note": "봄철 유입·분포 증가를 반영한 데모 프로파일",
    },
    "SEA_FOG": {
        "short_name": "해무 발생 빈도", "unit": "%", "decimals": 1,
        "base": 14.0, "amplitude": 9.0, "peak_month": 6,
        "minimum": 0.0, "maximum": 100.0,
        "note": "따뜻하고 습한 공기가 차가운 해수면 위로 이동하는 초여름 데모 프로파일",
    },
    "SST_APP": {
        "short_name": "해수면온도(SST)", "unit": "℃", "decimals": 2,
        "base": None, "amplitude": None, "peak_month": 8,
        "minimum": None, "maximum": None,
        "note": "KHOA_NRTSST L4 사전계산값 · 12월은 1–11일 평균",
    },
}

# Demo-only regional scaling/phase. Production values must come from the
# selected product's OPeNDAP/Open API subset for the requested region.
REGION_SERIES_FACTOR = {
    "남해": 1.00, "서해": 1.16, "동해": 0.86,
    "제주": 0.94, "여수": 1.06, "한반도": 1.00,
}
REGION_SERIES_PHASE = {
    "남해": 0.0, "서해": -0.25, "동해": 0.35,
    "제주": -0.15, "여수": 0.0, "한반도": 0.1,
}


def _seasonal(month: float, peak_month: float) -> float:
    return math.cos((month - peak_month) / 12.0 * 2.0 * math.pi)


def _build_product_series_uncached(product: dict, region_name: str) -> dict:
    """Return a product-specific monthly series bundle for the chart.

    The bundle carries its own title/unit/scale metadata so the UI title
    above the chart always matches the selected product and region.
    """
    code = product["code"]
    profile = SERIES_PROFILES.get(code, SERIES_PROFILES["CHL"])

    if code == "SST_APP":
        # The only precomputed series in the package is for the South Sea.
        # Keep that in the title even if another region was requested.
        series = [
            {**item, "value": item["mean"]}
            for item in SST_MONTHLY_2026
        ]
        return {
            "series": series,
            "series_title": "2026년 남해 해수면온도(SST) 월평균 (℃)",
            "series_product_code": code,
            "series_product_name": profile["short_name"],
            "series_region": "남해",
            "series_unit": profile["unit"],
            "series_decimals": profile["decimals"],
            "series_is_demo": False,
            "series_note": profile["note"],
        }

    factor = REGION_SERIES_FACTOR.get(region_name, 1.0)
    phase = REGION_SERIES_PHASE.get(region_name, 0.0)
    seed = int(hashlib.sha256(f"series:{code}:{region_name}".encode()).hexdigest()[:8], 16)
    series = []
    for month in range(1, 13):
        value = profile["base"] + profile["amplitude"] * _seasonal(
            month + phase, profile["peak_month"]
        )
        if profile.get("secondary_month"):
            distance = min(
                abs(month - profile["secondary_month"]),
                12 - abs(month - profile["secondary_month"]),
            )
            value += profile["secondary_amplitude"] * math.exp(-(distance ** 2) / 1.8)
        # Small deterministic regional variation; not random at runtime.
        value *= factor
        value += profile["base"] * 0.035 * math.sin(month * 1.7 + (seed % 11))
        if profile["minimum"] is not None:
            value = max(profile["minimum"], value)
        if profile["maximum"] is not None:
            value = min(profile["maximum"], value)
        value = round(value, profile["decimals"])
        # ``mean`` is kept for compatibility with the original SST contract.
        series.append({"month": month, "value": value, "mean": value})

    return {
        "series": series,
        "series_title": (
            f"2026년 {region_name} {profile['short_name']} 월별 변화 "
            f"({profile['unit']}) · 데모"
        ),
        "series_product_code": code,
        "series_product_name": profile["short_name"],
        "series_region": region_name,
        "series_unit": profile["unit"],
        "series_decimals": profile["decimals"],
        "series_is_demo": True,
        "series_note": profile["note"] + " · 실제 관측값이 아닙니다.",
    }


def demo_grid(product_code: str, region: str, rows: int = 18, cols: int = 26) -> list[list[float]]:
    """Deterministic DEMO grid for UI development only.

    Production replaces this with OPeNDAP subset -> xarray statistics.
    Values are synthetic and must never be presented as observations.
    """
    seed = int(hashlib.sha256(f"{product_code}:{region}".encode()).hexdigest()[:8], 16)
    grid = []
    for i in range(rows):
        row = []
        for j in range(cols):
            v = (math.sin((i + seed % 7) / 3.1) + math.cos((j - seed % 5) / 4.3)) / 2
            v += math.sin((i * j + seed) / 37.0) * 0.25
            row.append(round(0.5 + 0.5 * v, 3))  # normalised 0..1 for colour scale
        grid.append(row)
    return grid


def opendap_subset_url(product_code: str, box: dict) -> str:
    # Template only: exact dataset path must be confirmed against the live
    # NOSC OPeNDAP catalogue / Open API specification before production use.
    return (
        "https://www.nosc.go.kr/opendap/  # dataset path 확인 필요\n"
        f"# product={product_code} lat={box['lat'][0]}..{box['lat'][1]} "
        f"lon={box['lon'][0]}..{box['lon'][1]}  (constraint expression으로 subset)"
    )


def route_intent(query: str) -> str:
    q = query.lower()
    # "api"/"url" must be whole words: plain substring matching misrouted
    # ordinary words such as "capital" or "curl" to the data-access intent.
    if (any(k in q for k in ["opendap", "다운로드", "subset"])
            or re.search(r"\b(api|url)\b", q)):
        return "data_access"
    if any(k in q for k in ["월평균", "시계열", "추이", "평균", "최고", "최저", "분석", "통계"]):
        return "analysis"
    if any(k in q for k in ["찾아", "목록", "산출물", "제품", "카탈로그"]):
        return "catalog"
    return "analysis"


def answer_query(query: str, tenant: str = "public", quota: Quota | None = None,
                 subject: str | None = None, daily_used: int | None = None) -> dict:
    quota_result = (quota.check(tenant, subject=subject, daily_used=daily_used)
                    if quota else {"allowed": True})
    if not quota_result["allowed"]:
        message = ("오늘 사용 가능한 요청 한도를 모두 사용했습니다. 내일 다시 이용해 주세요."
                   if quota_result.get("code") == "daily_quota_exceeded"
                   else "요청 한도를 초과했습니다. 잠시 후 다시 시도해 주세요.")
        return {"ok": False, "error": message, "quota": quota_result,
                "retry_after": quota_result.get("retry_after", 1)}

    intent = route_intent(query)
    region_name, box = parse_region(query)
    products = search_catalog(query, allow_fallback=False)
    has_sst_keyword = "sst" in query.lower() or "수온" in query or "해수면온도" in query

    # Guidance fallback (bundled into this revision at Lim's request):
    # a query with no product keyword must not silently become an L1B
    # analysis. Ask which product/region to look at instead.
    if not products and not has_sst_keyword:
        product_names = ", ".join(p["name"] for p in CATALOG)
        region_names = ", ".join(REGIONS.keys())
        map_bundle = east_asia_demo_grid("CHL", region_name=region_name)
        map_bundle["map_title"] = "동아시아 배경지도 · 산출물을 선택해 주세요"
        return {
            "ok": True,
            "data_mode": data_mode(),
            "intent": "guidance",
            "needs_clarification": True,
            "region": {"name": region_name, **box},
            "products": CATALOG,
            "primary_product": None,
            "answer": (
                "어떤 산출물과 지역을 볼까요? 질문에 산출물 이름이 없어서 "
                "분석을 임의로 실행하지 않았습니다.\n\n"
                f"지원 산출물({len(CATALOG)}종): {product_names}\n"
                f"지원 지역({len(REGIONS)}곳): {region_names}\n\n"
                "예: '남해 엽록소-a 월별 시계열 분석해줘', "
                "'서해 총부유물질 월별 변화 분석해줘', '2026년 남해 SST 월평균 분석해줘'"
            ),
            "series": [],
            "series_title": "산출물을 선택하면 시계열이 표시됩니다",
            "series_product_code": None,
            "series_product_name": None,
            "series_region": region_name,
            "series_unit": "",
            "series_decimals": 2,
            "series_is_demo": True,
            "series_note": "산출물 키워드가 없어 시계열을 생성하지 않았습니다.",
            **map_bundle,
            "grid_is_demo": True,
            "opendap_template": "",
            "trace": [
                {"step": "의도 파악 (Routing)",
                 "detail": f"intent=guidance, region={region_name}, tenant={tenant}"},
                {"step": "안내형 폴백",
                 "detail": "산출물 키워드 없음 — 임의 분석 대신 지원 범위 안내"},
            ],
            "quota": quota_result,
            "citations": ["국가해양위성센터 GOCI-II 산출물 안내"],
        }

    primary = products[0] if products else next(
        p for p in CATALOG if p["code"] == "SST_APP"
    )
    trace = [
        {"step": "의도 파악 (Routing)", "detail": f"intent={intent}, region={region_name}, tenant={tenant}"},
        {"step": "카탈로그 검색 Tool", "detail": ", ".join(p["code"] for p in products) or "SST_APP"},
    ]

    is_sst_query = primary["code"] == "SST_APP" or "sst" in query.lower() or "수온" in query
    if is_sst_query:
        # The chart/title must describe SST even when another keyword also
        # matched a different catalog product.
        primary = next(p for p in CATALOG if p["code"] == "SST_APP")
        products = [primary] + [p for p in products if p["code"] != "SST_APP"]

    series_bundle = build_product_series(primary, region_name)
    series = series_bundle["series"]
    series_high = max(series, key=lambda x: x["value"])
    series_low = min(series, key=lambda x: x["value"])
    decimals = series_bundle["series_decimals"]
    unit = series_bundle["series_unit"]

    if is_sst_query:
        trace.append({"step": "위성산출물 분석기 (Python Sandbox)",
                      "detail": "KHOA_NRTSST L4 월평균 통계 조회 (실측 기반 사전계산값)"})
        region_note = (
            "" if region_name == "남해" else
            f"요청 지역은 {region_name}이지만 현재 사전계산 시계열은 남해 기준입니다. "
        )
        answer = (
            region_note
            + f"2026년 남해 해수면온도(SST) 월평균은 가장 차가운 달이 "
            f"{series_low['month']}월 {series_low['value']:.2f}℃, 가장 뜨거운 달이 "
            f"{series_high['month']}월 {series_high['value']:.2f}℃였습니다. "
            "기간은 2026-01-01–12-11이며 12월은 1–11일 평균이라 연평균이 아닙니다. "
            "SST는 GOCI-II 해색 자체 산출물이 아니라 다중위성·현장자료를 융합한 활용산출물입니다."
        )
    elif intent == "data_access":
        trace.append({"step": "OPeNDAP/API 연동기", "detail": "subset 조건 생성 (원본 중복 적재 없음)"})
        answer = (
            f"{primary['name']} 자료는 {primary['access']} 경로로 받을 수 있습니다. "
            f"{region_name} 영역 위도 {box['lat'][0]}–{box['lat'][1]}°N, "
            f"경도 {box['lon'][0]}–{box['lon'][1]}°E 조건으로 subset하면 대용량 원본 전체를 받지 않아도 됩니다. "
            "실제 dataset 경로는 운영 카탈로그에서 확인 후 확정해야 합니다."
        )
    elif intent == "catalog":
        trace.append({"step": "메타데이터 검색기", "detail": f"{len(products)}개 산출물 후보"})
        answer = "관련 산출물은 " + ", ".join(
            f"{p['name']}({p['code']}, {p['resolution']}, {p['cadence']})" for p in products
        ) + " 입니다."
    else:
        trace.append({"step": "위성산출물 분석기 (Python Sandbox)",
                      "detail": f"{primary['code']} 산출물별 데모 시계열·격자 생성 — 운영에서는 OPeNDAP subset 후 xarray 통계로 교체"})
        answer = (
            f"{region_name} 영역의 {primary['name']} 분석 요청으로 이해했습니다. "
            "현재 MVP 화면의 지도는 UI 검증용 데모 격자이며 실제 관측값이 아닙니다. "
            "운영 환경에서는 OPeNDAP/Open API로 해당 기간·영역만 subset한 뒤 "
            "격리된 Python 샌드박스에서 평균·최댓값·유효화소 비율을 계산하고, "
            "그 결과만 근거로 답변합니다."
        )

    if series_bundle["series_is_demo"]:
        answer += (
            f" 차트에는 '{series_bundle['series_title']}' 시계열을 표시했습니다. "
            f"데모 프로파일 기준 최고는 {series_high['month']}월 "
            f"{series_high['value']:.{decimals}f}{unit}, 최저는 {series_low['month']}월 "
            f"{series_low['value']:.{decimals}f}{unit}이며 실제 관측값이 아닙니다."
        )

    map_bundle = east_asia_demo_grid(primary["code"], region_name=region_name)
    trace.append({
        "step": "지도/차트 시각화 생성기",
        "detail": f"{series_bundle['series_title']} 차트 + {map_bundle['map_title']} 렌더링",
    })
    citations = ["국가해양위성센터 GOCI-II 산출물 안내"]
    if is_sst_query:
        citations.append("KHOA_NRTSST L4 (SST 활용산출물, 2026 남해 분석값)")
    else:
        citations.append("산출물별 월별 시계열: 로컬 UI 검증용 데모 합성 프로파일")
    return {
        "ok": True,
        "data_mode": data_mode(),
        "intent": intent,
        "region": {"name": region_name, **box},
        "products": products,
        "primary_product": primary,
        "answer": answer,
        **series_bundle,
        **map_bundle,
        "grid_is_demo": True,  # 동아시아 배경지도 격자는 항상 데모 합성값
        "opendap_template": opendap_subset_url(primary["code"], box),
        "trace": trace,
        "quota": quota_result,
        "citations": citations,
    }


ARCHITECTURE = {
    "tiers": [
        {"name": "L1 접속·엣지", "items": ["DNS/CDN", "WAF·DDoS 방어", "L7 로드밸런서(TLS)", "API Gateway(OIDC/JWT·전역 Rate Limit)"]},
        {"name": "L2 서비스·애플리케이션", "items": ["웹 UI(nonce CSP)", "Agent API(무상태·HPA)", "인증·테넌트·쿼터", "헬스·메트릭"]},
        {"name": "L3 Agent 오케스트레이션", "items": ["의도 라우팅", "카탈로그 검색 Tool", "분석 샌드박스(격리 Job)", "시각화 생성기", "LLM 문장화(숫자 검증 가드)"]},
        {"name": "L4 AI 추론", "items": ["vLLM(GPU 노드풀)", "모델 라우팅 14B/32B/70B", "월간 갱신·평가 게이트", "모델 레지스트리"]},
        {"name": "L5 데이터", "items": ["PostgreSQL(통계·쿼터·레지스트리)", "Qdrant(RAG)", "Object Storage(subset·캐시)", "NOSC OPeNDAP/Open API", "브이월드 WMTS"]},
        {"name": "L6 운영·보안(횡단)", "items": ["Secret Manager", "메트릭·로그·알림", "CI/CD·이미지 스캔", "백업·감사·로그 보관 정책"]},
    ],
    "sizing_note": (
        "동시접속 100명·10-15초 간격 질의는 약 7-10 RPS이며, Agent 다단계 호출을 감안하면 "
        "LLM 호출은 20-30 RPS 수준까지 커질 수 있다. 70B 단일 모델로 전부 처리하지 말고 "
        "소형 모델 라우팅·캐시·출력 토큰 제한을 병행해야 한다."
    ),
}

# --- East Asia display grid (Korea-centred) ---
# Matches the KHOA_NRTSST East Asia grid: 20-53N, 117-150E, 0.01 deg,
# 3301 x 3301, labelled 1 km. Note: 0.01 deg latitude is ~1.11 km and
# longitude spacing shrinks with latitude, so this is a ~1 km geographic
# grid, not an exact equal-area 1000 m x 1000 m projected grid. For exact
# 1 km cells, reproject to a projected CRS before analysis.
EAST_ASIA_GRID = {
    "lat": [20.0, 53.0],
    "lon": [117.0, 150.0],
    "spacing_deg": 0.01,
    "cell_m": [1000, 1000],
    "shape": [3301, 3301],
    "crs": "EPSG:4326 (WGS84)",
    "ocean_only": True,   # land cells masked out; only ocean cells rendered
    "centre": "대한민국",
}

# Simplified land polygons (lon, lat) for the East Asia DEMO background map.
# Production must use the product QC land-sea mask / official coastline.
_LAND_POLYGONS = [
    # Eurasian mainland: Russia / Mongolia / China / Korean Peninsula.
    # The boundary follows the coast around the East Sea, Korean Peninsula,
    # Yellow Sea/Bohai Bay and China's east coast.
    [(117.0, 53.0), (142.0, 53.0), (141.5, 50.0), (140.5, 48.0),
     (141.8, 46.5), (140.8, 44.0), (139.8, 42.5), (136.5, 42.8),
     (132.0, 43.1), (130.6, 42.3), (129.8, 40.5), (128.6, 38.3),
     (129.2, 36.8), (129.4, 35.1), (128.7, 34.6), (127.5, 34.6),
     (126.3, 34.5), (126.1, 35.8), (126.4, 37.2), (126.6, 37.8),
     (125.4, 38.2), (124.8, 39.2), (124.4, 40.0), (122.0, 40.8),
     (121.2, 38.9), (118.8, 38.3), (120.5, 37.8), (122.5, 37.4),
     (120.3, 34.8),
     (121.9, 31.2), (120.2, 27.0), (118.0, 24.5), (117.0, 23.2)],
    # Jeju Island
    [(126.1, 33.55), (126.9, 33.55), (126.8, 33.2), (126.2, 33.2)],
    # Sakhalin (capped at the 53N map edge)
    [(141.7, 53.0), (143.0, 53.0), (142.8, 49.0), (142.5, 46.0),
     (141.9, 46.2), (141.7, 49.0)],
    # Hokkaido
    [(140.4, 42.6), (141.9, 43.3), (143.7, 42.6), (145.8, 44.0),
     (144.4, 44.1), (142.0, 45.4), (140.8, 43.8)],
    # Honshu: a narrow NE-SW island, so both coasts follow the same axis.
    [(130.9, 33.9), (133.3, 35.5), (135.0, 35.5), (137.0, 37.4),
     (138.0, 37.8), (140.0, 39.9), (141.5, 41.3), (141.5, 39.0),
     (141.0, 37.0), (140.4, 35.6), (138.9, 34.7), (136.9, 35.0),
     (135.8, 34.6), (133.0, 34.2), (131.7, 34.0)],
    # Shikoku
    [(132.8, 33.4), (134.7, 34.2), (134.2, 33.4), (132.9, 32.9)],
    # Kyushu
    [(129.7, 32.6), (130.9, 33.9), (131.9, 33.5), (131.1, 31.4),
     (129.9, 31.0)],
    # Taiwan
    [(120.1, 25.2), (121.9, 25.3), (121.6, 23.5), (120.9, 22.0),
     (120.1, 22.6)],
]

EAST_ASIA_MAP_LABELS = [
    {"text": "러시아", "lon": 136.0, "lat": 49.5, "kind": "land"},
    {"text": "중국", "lon": 119.3, "lat": 31.5, "kind": "land"},
    {"text": "대한민국", "lon": 127.8, "lat": 36.6, "kind": "land"},
    {"text": "일본", "lon": 138.3, "lat": 37.8, "kind": "land"},
    {"text": "서해", "lon": 124.1, "lat": 36.0, "kind": "sea"},
    {"text": "동해", "lon": 132.7, "lat": 39.0, "kind": "sea"},
    {"text": "남해", "lon": 128.2, "lat": 32.7, "kind": "sea"},
    {"text": "동중국해", "lon": 125.5, "lat": 27.5, "kind": "sea"},
    {"text": "태평양", "lon": 144.0, "lat": 30.0, "kind": "sea"},
]


def _in_polygon(lon: float, lat: float, poly: list) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > lat) != (y2 > lat):
            x_at = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
            if lon < x_at:
                inside = not inside
    return inside


def is_ocean(lon: float, lat: float) -> bool:
    """Demo ocean mask: False on simplified East Asia land polygons."""
    return not any(_in_polygon(lon, lat, p) for p in _LAND_POLYGONS)


def _gaussian(lat: float, lon: float, centre_lat: float, centre_lon: float,
              spread: float) -> float:
    return math.exp(
        -(((lat - centre_lat) / spread) ** 2)
        - (((lon - centre_lon) / spread) ** 2)
    )


def _east_asia_demo_value(product_code: str, lat: float, lon: float) -> float:
    """Product-specific spatial pattern for the East Asia demo map.

    Values are normalised to 0..1 for colour rendering only and are not
    observations. Each product emphasises a different sea area so changing
    the product visibly changes the map as well as the time series.
    """
    korea_south = _gaussian(lat, lon, 34.5, 128.0, 3.2)
    korea_west = _gaussian(lat, lon, 36.5, 125.0, 3.0)
    yellow_sea = _gaussian(lat, lon, 36.0, 123.5, 3.6)
    east_sea = _gaussian(lat, lon, 38.5, 131.5, 4.0)
    east_china_sea = _gaussian(lat, lon, 28.5, 126.0, 4.5)
    china_coast = _gaussian(lat, lon, 31.0, 122.5, 4.0)
    pacific = _gaussian(lat, lon, 29.0, 143.0, 7.0)
    south = (53.0 - lat) / 33.0  # 0 in the north, 1 in the south

    patterns = {
        "SST_APP": 0.30 + 0.58 * south + 0.10 * east_china_sea + 0.06 * east_sea,
        "CHL": 0.24 + 0.42 * korea_south + 0.34 * yellow_sea + 0.28 * china_coast,
        "SPM": 0.16 + 0.52 * yellow_sea + 0.42 * china_coast + 0.30 * korea_west,
        "CDOM": 0.20 + 0.44 * china_coast + 0.36 * yellow_sea + 0.22 * korea_west,
        "RRS": 0.30 + 0.34 * east_sea + 0.24 * pacific + 0.14 * south,
        "RED_TIDE": 0.12 + 0.56 * korea_south + 0.34 * korea_west + 0.16 * east_china_sea,
        "SARGASSUM": 0.14 + 0.52 * east_china_sea + 0.34 * korea_south + 0.16 * pacific,
        "SEA_FOG": 0.14 + 0.52 * yellow_sea + 0.40 * korea_west + 0.22 * korea_south,
        "GOCI2_L1B": 0.42 + 0.38 * south + 0.12 * pacific,
    }
    value = patterns.get(product_code, patterns["CHL"])
    seed = int(hashlib.sha256(product_code.encode()).hexdigest()[:4], 16)
    value += 0.035 * math.sin(lat * 1.25 + lon * 0.72 + (seed % 9))
    return round(max(0.02, min(0.98, value)), 3)


def _east_asia_demo_grid_uncached(product_code: str = "CHL", rows: int = 66, cols: int = 66,
                                  region_name: str | None = None) -> dict:
    """East Asia background-map demo grid with land masked (None).

    Extent: 20-53N, 117-150E. The full product grid spec is 3301x3301 at
    0.01 deg (~1 km); this prototype renders a 0.5 deg downsample over a
    simplified coastline. Statistics cover ocean cells only.
    """
    product = next((p for p in CATALOG if p["code"] == product_code), CATALOG[1])
    profile = SERIES_PROFILES.get(product["code"], SERIES_PROFILES["CHL"])
    lat0, lat1 = EAST_ASIA_GRID["lat"]
    lon0, lon1 = EAST_ASIA_GRID["lon"]
    grid, ocean_values = [], []
    for i in range(rows):
        lat = lat1 - (i + 0.5) * (lat1 - lat0) / rows
        row = []
        for j in range(cols):
            lon = lon0 + (j + 0.5) * (lon1 - lon0) / cols
            if not is_ocean(lon, lat):
                row.append(None)  # land: coastline drawn separately
                continue
            v = _east_asia_demo_value(product["code"], lat, lon)
            row.append(v)
            ocean_values.append(v)
        grid.append(row)
    # Normalise each product's demo pattern to a readable colour range.
    if ocean_values:
        raw_min, raw_max = min(ocean_values), max(ocean_values)
        span = max(raw_max - raw_min, 0.001)
        grid = [
            [None if v is None else round(0.08 + 0.87 * ((v - raw_min) / span) ** 0.65, 3)
             for v in row]
            for row in grid
        ]
        ocean_values = [v for row in grid for v in row if v is not None]
    stats = {
        "ocean_cells": len(ocean_values),
        "total_cells": rows * cols,
        "ocean_ratio": round(len(ocean_values) / (rows * cols), 3),
        "mean_ocean_only": round(sum(ocean_values) / len(ocean_values), 3) if ocean_values else None,
        "max_ocean_only": max(ocean_values) if ocean_values else None,
    }
    region_box = None
    if region_name in REGIONS:
        region_box = {"name": region_name, **REGIONS[region_name]}
    title_region = f"{region_name} " if region_name else ""
    return {
        "grid": grid,
        "stats": stats,
        "spec": EAST_ASIA_GRID,
        "is_demo": True,
        "map_title": f"동아시아 배경지도 · {title_region}{profile['short_name']} 데모 격자",
        "map_product_code": product["code"],
        "map_product_name": profile["short_name"],
        "map_region": region_name,
        "map_region_box": region_box,
        "map_extent": {"lat": EAST_ASIA_GRID["lat"], "lon": EAST_ASIA_GRID["lon"]},
        "map_land_polygons": _LAND_POLYGONS,
        "map_labels": EAST_ASIA_MAP_LABELS,
        "map_note": (
            "동아시아 20–53°N, 117–150°E · 육지는 마스킹하고 해양 격자만 표시 · "
            "해안선은 단순화한 데모 배경지도이며 격자값은 실제 관측값이 아닙니다."
        ),
    }


# --- Result caches -----------------------------------------------------------
# The grid and the monthly series are deterministic functions of (product, region)
# - at most 9 x 6 combinations - yet cost ~35 ms of pure-Python CPU each, which capped
# one process at ~20 req/s. Cache them. Callers get a shallow copy so assigning a key
# (the guidance fallback does) can never corrupt the cached object; the nested lists
# are treated as read-only everywhere.
from functools import lru_cache  # noqa: E402


@lru_cache(maxsize=256)
def _grid_cached(product_code: str, rows: int, cols: int, region_name):
    return _east_asia_demo_grid_uncached(product_code, rows, cols, region_name)


def east_asia_demo_grid(product_code: str = "CHL", rows: int = 66, cols: int = 66,
                        region_name: str | None = None) -> dict:
    return dict(_grid_cached(product_code, rows, cols, region_name))


@lru_cache(maxsize=256)
def _series_cached(code: str, region_name: str):
    product = next(p for p in CATALOG if p["code"] == code)
    return _build_product_series_uncached(product, region_name)


def build_product_series(product: dict, region_name: str) -> dict:
    return dict(_series_cached(product["code"], region_name))
