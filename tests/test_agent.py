import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "app"))
from agent_core import Quota, answer_query, search_catalog  # noqa: E402


def test_sst_answer_uses_real_monthly_values():
    r = answer_query("2026년 남해 SST 월평균 분석해줘", tenant="researcher")
    assert r["ok"] and r["series"][7]["mean"] == 27.93 and r["series"][1]["mean"] == 13.39
    assert "연평균이 아닙니다" in r["answer"]


def test_catalog_routing():
    assert search_catalog("클로로필-a 찾아줘")[0]["code"] == "CHL"
    assert search_catalog("괭생이모자반")[0]["code"] == "SARGASSUM"


def test_demo_grid_is_labelled():
    r = answer_query("남해 클로로필-a 분석", tenant="public")
    assert r["grid_is_demo"] is True and "실제 관측값이 아닙니다" in r["answer"]


def test_quota_blocks():
    q = Quota()
    for _ in range(20):
        assert q.check("public")["allowed"]
    assert not q.check("public")["allowed"]


def test_monthly_update_gate():
    from datetime import date
    from model_update import Registry, next_update_date, run_monthly_update
    assert next_update_date(date(2026, 12, 13)) == date(2027, 1, 1)
    good = {"query_conversion_accuracy": 0.95, "numeric_citation_accuracy": 0.99,
            "source_attribution_rate": 0.97}
    reg = Registry.load(Path("/nonexistent/model_registry.json"))
    r = run_monthly_update(date(2027, 1, 1), good, registry=reg)
    assert r["promoted"] and reg.active == "gk2b-agent-2027.01"
    bad = {"query_conversion_accuracy": 0.50, "numeric_citation_accuracy": 0.80,
           "source_attribution_rate": 0.50}
    r2 = run_monthly_update(date(2027, 2, 1), bad, registry=reg)
    assert not r2["promoted"] and reg.active == "gk2b-agent-2027.01"  # rollback: keep current


def test_east_asia_ocean_only_grid():
    from agent_core import east_asia_demo_grid, is_ocean
    assert not is_ocean(127.5, 37.5)   # Seoul area: land
    assert is_ocean(128.0, 34.0)       # South Sea: ocean
    out = east_asia_demo_grid("CHL")
    assert out["spec"]["cell_m"] == [1000, 1000] and out["spec"]["shape"] == [3301, 3301]
    assert 0 < out["stats"]["ocean_ratio"] < 1
    assert out["stats"]["mean_ocean_only"] is not None


def test_product_specific_series_titles_units_and_patterns():
    chl = answer_query("남해 엽록소-a 월별 시계열 분석해줘", tenant="researcher")
    spm = answer_query("서해 총부유물질 월별 시계열 분석해줘", tenant="researcher")
    fog = answer_query("동해 해무 월별 변화 분석해줘", tenant="researcher")

    assert chl["series_title"] == "2026년 남해 엽록소-a 농도 월별 변화 (mg/m³) · 데모"
    assert spm["series_title"] == "2026년 서해 총부유물질 농도 월별 변화 (g/m³) · 데모"
    assert fog["series_title"] == "2026년 동해 해무 발생 빈도 월별 변화 (%) · 데모"
    assert chl["series_is_demo"] and spm["series_is_demo"] and fog["series_is_demo"]
    assert [x["value"] for x in chl["series"]] != [x["value"] for x in spm["series"]]

    # Seasonal demo profiles peak in different months by product.
    assert max(chl["series"], key=lambda x: x["value"])["month"] in (4, 5)
    assert max(spm["series"], key=lambda x: x["value"])["month"] in (7, 8)
    assert max(fog["series"], key=lambda x: x["value"])["month"] in (6, 7)


def test_sst_series_title_stays_south_sea_and_is_not_demo():
    r = answer_query("동해 SST 월평균 분석해줘", tenant="researcher")
    assert r["series_title"] == "2026년 남해 해수면온도(SST) 월평균 (℃)"
    assert r["series_region"] == "남해"
    assert r["series_is_demo"] is False
    assert "현재 사전계산 시계열은 남해 기준" in r["answer"]


def test_red_tide_query_selects_red_tide_series():
    r = answer_query("남해 적조 지수 월별 변화 분석해줘", tenant="researcher")
    assert r["series_product_code"] == "RED_TIDE"
    assert r["series_title"] == "2026년 남해 적조 탐지 지수 월별 변화 (지수(0–1)) · 데모"


def test_answer_uses_east_asia_background_map():
    r = answer_query("서해 총부유물질 월별 시계열 분석해줘", tenant="researcher")
    assert r["map_title"] == "동아시아 배경지도 · 서해 총부유물질 농도 데모 격자"
    assert r["map_extent"] == {"lat": [20.0, 53.0], "lon": [117.0, 150.0]}
    assert r["map_region_box"]["name"] == "서해"
    assert len(r["grid"]) == 66 and len(r["grid"][0]) == 66
    assert any(v is None for row in r["grid"] for v in row)  # land masked
    assert r["map_land_polygons"] and r["map_labels"]
    assert 0 < r["stats"]["ocean_ratio"] < 1


def test_east_asia_map_pattern_changes_by_product():
    from agent_core import east_asia_demo_grid
    chl = east_asia_demo_grid("CHL", region_name="남해")
    fog = east_asia_demo_grid("SEA_FOG", region_name="동해")
    assert chl["grid"] != fog["grid"]
    assert chl["map_title"] != fog["map_title"]


def test_guidance_fallback_for_unrelated_query():
    r = answer_query("오늘 날씨 어때?", tenant="researcher")
    assert r["ok"] and r["intent"] == "guidance" and r["needs_clarification"]
    assert r["primary_product"] is None and r["series"] == []
    assert "지원 산출물(9종)" in r["answer"] and "지원 지역(6곳)" in r["answer"]
    # Region alone is not enough to run an analysis either.
    r2 = answer_query("남해 분석해줘", tenant="researcher")
    assert r2["intent"] == "guidance"
    # Valid product queries still route normally.
    r3 = answer_query("남해 엽록소-a 월별 시계열 분석해줘", tenant="researcher")
    assert r3["intent"] == "analysis" and r3["series_product_code"] == "CHL"


def test_usage_stats_db_tables_and_summary():
    import tempfile
    from usage_stats import init_stats_db, record_usage_event, stats_summary
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "stats.sqlite3"
        init_stats_db(db)
        record_usage_event(tenant="researcher", user_id="anon-1", session_id="s1",
                           product_code="CHL", region_name="남해", intent="analysis",
                           success=True, response_ms=42, query="남해 엽록소-a", db_path=db)
        record_usage_event(tenant="public", user_id="anon-2", session_id="s2",
                           intent="guidance", success=True, response_ms=5,
                           query="오늘 날씨 어때?", db_path=db)
        summary = stats_summary(db_path=db)
        assert summary["total"]["request_count"] == 2
        assert summary["total"]["unique_users"] == 2
        assert summary["total"]["success_rate"] == 100.0
        for name in ("platform_users", "usage_events", "daily_user_stats",
                     "product_daily_stats", "v_daily_platform_stats"):
            assert name in summary["tables"]
        assert summary["products"][0]["product_code"] == "CHL"


def test_vworld_basemap_config_and_local_cache():
    import os
    import tempfile
    from basemap import BasemapError, basemap_config, fetch_vworld_tile
    old_key = os.environ.pop("VWORLD_API_KEY", None)
    old_cache = os.environ.get("VWORLD_TILE_CACHE_DIR")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["VWORLD_TILE_CACHE_DIR"] = tmp
            cfg = basemap_config()
            assert cfg["layer"] == "gray" and cfg["configured"] is False
            assert "브이월드" in cfg["attribution"]
            # No key + empty cache -> clear 503, UI falls back to coastline map.
            try:
                fetch_vworld_tile("gray", 6, 24, 54)
                raise AssertionError("expected BasemapError")
            except BasemapError as exc:
                assert exc.status == 503
            # A locally cached tile is served without any network/key.
            cache = Path(tmp) / "vworld" / "gray" / "6" / "24" / "54.png"
            cache.parent.mkdir(parents=True)
            cache.write_bytes(b"\x89PNG\r\n\x1a\nfake-tile")
            body, source = fetch_vworld_tile("gray", 6, 24, 54)
            assert source == "cache" and body.startswith(b"\x89PNG")
            # Invalid zoom is rejected before any fetch.
            try:
                fetch_vworld_tile("gray", 3, 1, 1)
                raise AssertionError("expected BasemapError")
            except BasemapError as exc:
                assert exc.status == 400
    finally:
        if old_key is not None:
            os.environ["VWORLD_API_KEY"] = old_key
        if old_cache is None:
            os.environ.pop("VWORLD_TILE_CACHE_DIR", None)
        else:
            os.environ["VWORLD_TILE_CACHE_DIR"] = old_cache
