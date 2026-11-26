"""Acquisition evidence is not a discovery or scientific tier promotion."""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime
from io import BytesIO
from pathlib import Path
from threading import Barrier, Event, Lock
from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def disable_external_cache(monkeypatch):
    monkeypatch.setenv("CYGNUS_CACHE_DISABLE", "1")


def scout():
    assert importlib.util.find_spec("cygnus.cloud_scout"), "cloud scouting/acquisition is missing"
    from cygnus import cloud_scout
    return cloud_scout


def config(**changes):
    return {"schema": "cygnus.scout/1", "bootstrap_top": 5, "field_limit": 1,
            "target_limit": 2, "rows_per_catalogue": 3, "products_per_source": 2,
            "sources": ["exoarchive", "gaia", "mast", "skyview", "koa"], **changes}


def toi(number=2, **changes):
    return {"toi": f"{number}.01", "tid": str(number), "tfopwg_disp": "PC", "ra": "10", "dec": "20",
            "pl_tranmid": "2459002", "pl_orbper": "20", "pl_trandep": "1000", "pl_trandurh": "2",
            "st_tmag": "11", "rowupdate": "2026-10-01", **changes}


EXOFOP_CSV = (
    "\ufeffTOI,TIC ID,TFOPWG Disposition,RA,Dec,TESS Mag,Depth (ppm),Duration (hours),Epoch (BJD),"
    "Period (days),Sectors,Date TOI Alerted (UTC),Date Modified\n"
    '2.01,2,PC,12:30:00.0,-00:30:00.0,9.8,1200,2.4,2459002,20,"1,2",2026-09-01,2026-10-01\n'
    "3.01,3,APC,10.5,+20.75,10.5,1000,2.1,2459003,21,1,2026-09-02,2026-10-02\n"
)
SPOC_FILENAME = "tess2018206045859-s0001-0000000000000002-0120-s_lc.fits"
SPOC_S3 = f"https://stpubdata.s3.amazonaws.com/tess/public/tid/s0001/0000/0000/0000/0002/{SPOC_FILENAME}"


def test_exofop_csv_normalizes_columns_and_coordinates():
    from cygnus import targets

    requested = []
    rows = targets.fetch_exofop_tois(fetch=lambda url: requested.append(url) or EXOFOP_CSV)
    assert requested == [targets.EXOFOP_TOI_URL]
    assert tuple(rows[0]) == targets.TOI_COLUMNS
    assert rows[0] == {"toi": "2.01", "tid": "2", "tfopwg_disp": "PC", "ra": 187.5, "dec": -0.5,
                       "st_tmag": "9.8", "pl_trandep": "1200", "pl_trandurh": "2.4", "pl_tranmid": "2459002",
                       "pl_orbper": "20", "sectors": "1,2", "toi_created": "2026-09-01", "rowupdate": "2026-10-01"}
    assert (rows[1]["ra"], rows[1]["dec"]) == (10.5, 20.75)
    assert targets.exofop_toi_row({"RA": "00:00:00.0", "Dec": "+90:00:00"})["dec"] == 90


@pytest.mark.parametrize(("ra", "dec"), [("24:00:00", "-90:00:01"), ("04:60:00", "+12:11:60"),
                                        ("360", "91"), ("-1", "-91"), ("nan", "inf"), ("inf", "-inf")])
def test_exofop_rejects_invalid_coordinate_pairs(ra, dec):
    from cygnus.targets import exofop_toi_row

    row = exofop_toi_row({"RA": ra, "Dec": dec})
    assert row["ra"] is None and row["dec"] is None


@pytest.mark.parametrize("value", [True, False])
def test_target_numbers_reject_booleans(value):
    from cygnus.targets import _f

    assert _f(value) is None


@pytest.mark.parametrize(("ra", "dec"), [(True, 20), (10, False)])
def test_scout_coordinates_reject_booleans(ra, dec):
    assert not scout().coordinates(ra, dec)


def test_exofop_http_stream_is_throttled_bounded_and_closed(monkeypatch):
    from cygnus import targets

    calls = []
    payload = EXOFOP_CSV.encode()

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            calls.append("closed")

        def raise_for_status(self):
            calls.append("status")

        def iter_content(self, chunk_size):
            assert 0 < chunk_size <= 64 * 1024
            yield payload[:20]
            yield payload[20:]

    def get(url, *, stream, timeout):
        assert stream and timeout > 0
        calls.append(url)
        return Response()

    monkeypatch.setattr("cygnus.ingest.netio.default_session", lambda: SimpleNamespace(get=get))
    monkeypatch.setattr(targets.throttle, "wait", lambda url: calls.append(("throttle", url)))
    assert len(targets.fetch_exofop_tois()) == 2
    monkeypatch.setattr(targets, "_EXOFOP_MAX_BYTES", len(payload) - 1)
    with pytest.raises(RuntimeError, match="byte cap"):
        targets.fetch_exofop_tois()
    assert calls == [("throttle", targets.EXOFOP_TOI_URL), targets.EXOFOP_TOI_URL, "status", "closed"] * 2


@pytest.mark.parametrize("bulk", [False, True])
def test_exact_toi_refresh_falls_back_on_tap_http_failure(bulk, monkeypatch):
    from requests import HTTPError, Response

    from cygnus import targets

    queue_row = {"name": "TOI-2.01", "tic": 2}
    calls = []

    def tap(query):
        calls.append(query)
        if query.endswith("WHERE tid IN (4)"):
            return [toi(4)]
        response = Response()
        response.status_code = 403
        raise HTTPError("Forbidden", response=response)

    def mirror():
        calls.append(targets.EXOFOP_TOI_URL)
        return parse_mirror(fetch=lambda url: EXOFOP_CSV)

    parse_mirror = targets.fetch_exofop_tois
    monkeypatch.setattr(targets, "_fetch", tap)
    monkeypatch.setattr(targets, "fetch_exofop_tois", mirror)
    if bulk:
        lookup = targets.bulk_refresh_rows([queue_row, {"tic": 3}, {"tic": 4}], chunk_size=1, fallback_exofop=True)
        refreshed = targets.refresh_queue_target(queue_row, fetch=lookup)
        other = targets.refresh_queue_target({"name": "TOI-3.01", "tic": 3}, fetch=lookup)
        primary = targets.refresh_queue_target({"name": "TOI-4.01", "tic": 4}, fetch=lookup)
        assert other["catalogue_retrieved_utc"] == refreshed["catalogue_retrieved_utc"]
        assert calls[2].endswith("WHERE tid IN (3)")
        assert primary["catalogue_endpoint"] == targets.EXO_TAP and primary["catalogue_query"] == calls[3]
    else:
        refreshed = targets.refresh_queue_target(queue_row, fetch=tap, exofop_fetch=mirror)
    assert calls[0].endswith("WHERE tid IN (2)" if bulk else "WHERE tid = 2")
    assert calls.count(targets.EXOFOP_TOI_URL) == 1
    assert refreshed["catalogue_endpoint"] == targets.EXOFOP_TOI_URL
    assert refreshed["catalogue_query"] == "static CSV"
    assert datetime.fromisoformat(refreshed["catalogue_retrieved_utc"]).utcoffset() is not None
    assert (refreshed["ra_deg"], refreshed["dec_deg"], refreshed["period_days"]) == (187.5, -0.5, 20)


@pytest.mark.parametrize("bulk", [False, True])
@pytest.mark.parametrize("matches", [0, 1, 2])
def test_exact_toi_refresh_uses_healthy_tap_answer_without_mirror(bulk, matches):
    from cygnus import targets

    queue_row = {"name": "TOI-2.01", "tic": 2}
    calls = []

    def tap(query):
        calls.append(query)
        return [toi()] * matches

    def mirror():
        pytest.fail("a healthy TAP response must not use the mirror")

    def refresh():
        if bulk:
            lookup = targets.bulk_refresh_rows([queue_row], fetch=tap, fallback_exofop=True, exofop_fetch=mirror)
            return targets.refresh_queue_target(queue_row, fetch=lookup)
        return targets.refresh_queue_target(queue_row, fetch=tap, exofop_fetch=mirror)

    if matches == 1:
        row = refresh()
        assert row["catalogue_endpoint"] == targets.EXO_TAP
        assert row["catalogue_query"] == calls[0]
        assert datetime.fromisoformat(row["catalogue_retrieved_utc"]).utcoffset() is not None
    else:
        with pytest.raises(ValueError, match=f"got {matches}"):
            refresh()
    assert len(calls) == 1


def test_exact_toi_refresh_does_not_fallback_on_http_400_or_local_validation_error():
    from requests import HTTPError, Response

    from cygnus import targets

    queue_row = {"name": "TOI-2.01", "tic": 2}

    def bad_request(query):
        resp = Response()
        resp.status_code = 400
        raise HTTPError("Invalid ADQL", response=resp)

    def invalid_query(query):
        raise ValueError("invalid local TAP query")

    def mirror():
        pytest.fail("client errors and local validation errors must propagate")

    with pytest.raises(HTTPError):
        targets.refresh_queue_target(queue_row, fetch=bad_request, exofop_fetch=mirror)
    with pytest.raises(ValueError, match="invalid local TAP query"):
        targets.refresh_queue_target(queue_row, fetch=invalid_query, exofop_fetch=mirror)


@pytest.mark.parametrize("bulk", [False, True])
@pytest.mark.parametrize("disabled", [False, True])
def test_refresh_respects_mirror_opt_out_and_injected_tap_fetch(bulk, disabled, monkeypatch):
    from cygnus import targets

    queue_row = {"name": "TOI-2.01", "tic": 2}

    def tap(query):
        raise OSError("synthetic TAP outage")

    def mirror():
        pytest.fail("mirror fetch was disabled or absent for an injected TAP fetch")

    monkeypatch.setattr(targets, "fetch_exofop_tois", mirror)
    options = {"fetch": tap, "fallback_exofop": not disabled, "exofop_fetch": mirror if disabled else None}
    with pytest.raises(OSError, match="synthetic TAP outage"):
        if bulk:
            targets.bulk_refresh_rows([queue_row], **options)
        else:
            targets.refresh_queue_target(queue_row, **options)


def test_cloud_plan_tries_individual_tap_before_exofop_after_bulk_failure(tmp_path, monkeypatch):
    from cygnus import cloud, targets

    (tmp_path / "queue.csv").write_text("name,tic,rank\nTOI-2.01,2,1\nTOI-3.01,3,2\n")
    calls = []

    def tap(query):
        selection = query.split(" WHERE ")[1]
        calls.append(selection)
        if selection == "tid = 2":
            return [toi()]
        raise ConnectionError("synthetic TAP outage")

    def mirror():
        calls.append(targets.EXOFOP_TOI_URL)
        return [toi(3)]

    monkeypatch.setattr(targets, "_fetch", tap)
    monkeypatch.setattr(targets, "fetch_exofop_tois", mirror)
    cfg = {"schema": "cygnus.cloud/1", "queue": "queue.csv", "limit": 2, "max_source_queries": 2, "max_tier": "T0"}
    plan = cloud.make_plan(tmp_path, cfg)

    assert calls == ["tid IN (2, 3)", "tid = 2", "tid = 3", targets.EXOFOP_TOI_URL]
    assert [row["endpoint"] for row in plan["selection"]] == [targets.EXO_TAP, targets.EXOFOP_TOI_URL]
    assert plan["selection"][1]["query"] == "static CSV"
    assert list(plan["targets"]) == ["toi-2-01", "toi-3-01"]


def adapters(monkeypatch, calls, *, outage=False):
    from cygnus.multi.archives import base
    from cygnus.multi.archives.astronomy import MAST_DL, MastAdapter
    from cygnus.multi.archives.base import ArchiveAdapter, ProductRef

    class Adapter(ArchiveAdapter):
        def discover(self, target, *, limit=5, **kwargs):
            calls.append((self.name, target.name, kwargs))
            if self.name == "gaia":
                if outage:
                    raise RuntimeError("synthetic unavailable service")
                rows = self.tap_csv("https://example.invalid/tap", "SELECT synthetic_fixture")
                return [ProductRef("gaia", "cone.csv", format="csv", kind="table",
                                   extra={"inline": True, "rows": rows})]
            if self.name == "mast":
                return [ProductRef("mast", SPOC_FILENAME, f"{MAST_DL}?uri=mast:TESS/product/{SPOC_FILENAME}",
                                   format="spoc_lc", kind="lightcurve")]
            if self.name == "koa":
                return [ProductRef("koa", "metadata.csv", format="table", kind="table",
                                   extra={"inline": True, "rows": [{"koaid": "synthetic"}]})]
            return []

        def tap_csv(self, endpoint, adql, **kwargs):
            return [{"source_id": "1234567890123456789", "ra": "10", "dec": "20", "ref_epoch": "2016.0"}]

    class MastFixture(Adapter, MastAdapter):
        pass

    def get(name):
        obj = MastFixture() if name == "mast" else Adapter()
        obj.name = name
        return obj
    monkeypatch.setattr(base, "get", get)


def test_inventory_accounts_for_every_registered_source_without_fake_download_support():
    from cygnus.multi.archives.base import available
    module = scout()
    inventory = module.inventory()
    assert set(available()) <= set(inventory)
    assert inventory["mast"]["mode"] == "products"
    assert inventory["koa"]["mode"] == "metadata"
    assert inventory["earthdata"]["mode"] == "outside_scope"
    assert inventory["microobservatory"]["mode"] == "manual"
    assert inventory["esasky"]["mode"] == "manual"
    assert all(row["reason"] for row in inventory.values())


@pytest.mark.parametrize("change", [{"sources": ["typo"]}, {"sources": ["koa"]}, {"field_limit": 0},
                                   {"bootstrap_source": "unknown"}, {"bootstrap_source": "gaia", "sources": ["mast"]},
                                   {"bootstrap_top": 10001}, {"cone_arcsec": float("nan")},
                                   {"budget": {"product_mb": float("inf")}}])
def test_unbounded_or_unknown_scout_requests_are_rejected(change):
    with pytest.raises(ValueError):
        scout().normalize_config(config(**change))


def test_bootstrap_uses_fresh_bounded_catalogue_not_a_saved_queue(tmp_path):
    module = scout()
    seen = []
    result = module.bootstrap(module.normalize_config(config()), fetch=lambda query: (
        seen.append(query) or [toi(), toi(224), toi(3, ra="nan"), toi(5, pl_trandurh="-2")]))
    assert "TOP 5" in seen[0] and "FROM toi" in seen[0] and "ORDER BY" in seen[0]
    assert [t["name"] for t in result["targets"]] == ["TOI-2.01"]
    assert len(result["excluded"]) == 3
    assert result["queries"][0]["query"] == seen[0]
    assert result["targets"][0]["position_epoch"] == "J2015.5"


def test_exoarchive_bootstrap_preserves_mirror_provenance_on_tap_failure(monkeypatch):
    from cygnus import targets

    module = scout()
    parsed = targets.fetch_exofop_tois(fetch=lambda url: EXOFOP_CSV)
    monkeypatch.setattr(targets, "fetch_exofop_tois", lambda: parsed)

    def unavailable(query):
        raise ConnectionError("synthetic TAP error")

    result = module.bootstrap(module.normalize_config(config(bootstrap_top=1)), fetch=unavailable)
    assert result["state"] == "answered"
    assert [q["endpoint"] for q in result["queries"]] == [targets.EXO_TAP, targets.EXOFOP_TOI_URL]
    assert "synthetic TAP error" in result["queries"][0]["error"]
    target, = result["targets"]
    assert target["name"] == "TOI-2.01" and target["source"] == "exoarchive"
    assert target["catalogue_endpoint"] == targets.EXOFOP_TOI_URL
    assert target["catalogue_query"] == result["queries"][1]["query"]
    assert target["catalogue_retrieved_utc"] == result["queries"][1]["retrieved_utc"]
    assert "ExoFOP" in target["position_source"] and "ExoFOP" in result["note"]


def gaia_row(**changes):
    return {"source_id": "1234567890123456789", "ra": "10", "dec": "20", "parallax": "5.3",
            "phot_g_mean_mag": "6.5", "ruwe": "1.02", **changes}


def test_auto_bootstrap_falls_through_tap_and_mirror_outages_to_gaia(tmp_path, monkeypatch):
    from requests import HTTPError, Response

    from cygnus import targets
    from cygnus.multi.archives.astronomy import GAIA_TAP, GaiaAdapter

    module = scout()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    calls = []
    response = Response()
    response.status_code = 403

    def tap(query):
        calls.append(targets.EXO_TAP)
        raise HTTPError("403 Forbidden", response=response)

    def mirror():
        calls.append(targets.EXOFOP_TOI_URL)
        raise OSError("synthetic ExoFOP outage")

    def gaia(self, endpoint, query):
        if "BETWEEN" in query:
            calls.append(endpoint)
            return [gaia_row(), gaia_row(source_id="2", parallax="nan")]
        return []

    monkeypatch.setattr(targets, "_fetch", tap)
    monkeypatch.setattr(targets, "fetch_exofop_tois", mirror)
    monkeypatch.setattr(GaiaAdapter, "tap_csv", gaia)
    receipt = module.scout(tmp_path, config(sources=["exoarchive", "gaia"]), executor=module.direct_executor)
    attempts = [a for a in receipt["attempts"] if a.get("kind") == "bootstrap"]
    assert [(a["source"], a["result"]["state"]) for a in attempts] == [("exoarchive", "unavailable"), ("gaia", "answered")]
    assert calls == [targets.EXO_TAP, targets.EXOFOP_TOI_URL, f"{GAIA_TAP}/sync"]
    assert receipt["sources"]["exoarchive"]["state"] == "unavailable"
    assert receipt["fields"] and receipt["retrieval_targets"] and len(receipt["targets"]) == 1
    assert receipt["fields"][0]["gaia_dr3_id"] == "1234567890123456789"
    assert any("invalid ID" in row["reason"] for row in receipt["excluded"])


@pytest.mark.parametrize("source", ["gaia", "gaia_nss"])
def test_explicit_gaia_bootstrap_routes_and_provenance(tmp_path, monkeypatch, source):
    from cygnus.multi.archives.astronomy import GAIA_TAP, GaiaAdapter

    module = scout()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    seen = []
    orbit = {"period": "85.7", "period_error": "2.1", "semi_amplitude_primary": "8.4",
             "semi_amplitude_primary_error": "0.41", "eccentricity": "0.3", "eccentricity_error": "0.09"}

    def tap(self, endpoint, query):
        if "POINT" in query:
            return []
        seen.append((endpoint, query))
        if source == "gaia_nss":
            return [gaia_row(nss_solution_type="AstroSpectroSB1", **orbit),
                    gaia_row(nss_solution_type="SB1", **{**orbit, "period": "inf"}, source_id="2")]
        return [gaia_row()]

    monkeypatch.setattr(GaiaAdapter, "tap_csv", tap)
    receipt = module.scout(tmp_path, config(sources=["gaia"], bootstrap_source=source), executor=module.direct_executor)
    assert [a["source"] for a in receipt["attempts"] if a.get("kind") == "bootstrap"] == [source]
    assert receipt["sources"]["exoarchive"]["state"] == "not_requested"
    target, = receipt["targets"]
    assert target["source"] == source
    assert target["source_id"] == target["name"] == "Gaia DR3 1234567890123456789"
    assert target["gaia_dr3_id"] == "1234567890123456789"
    assert (target["ra_deg"], target["dec_deg"], target["epoch"]) == (10, 20, "J2016.0")
    assert target["position_source"] == "Gaia DR3 ICRS J2016.0"
    assert seen == [(target["catalogue_endpoint"], target["catalogue_query"])]
    assert target["catalogue_endpoint"] == f"{GAIA_TAP}/sync"
    assert datetime.fromisoformat(target["catalogue_retrieved_utc"]).utcoffset() is not None
    query = target["catalogue_query"]
    assert "TOP 5" in query
    if source == "gaia":
        assert "gaiadr3.gaia_source" in query and "phot_g_mean_mag BETWEEN 6 AND 12" in query
        assert query.endswith("ORDER BY phot_g_mean_mag ASC, source_id ASC")
        assert target["route"] == "blind_transit" and target["gmag"] == 6.5 and target["ruwe"] == 1.02
    else:
        assert "gaiadr3.nss_two_body_orbit" in query and "JOIN gaiadr3.gaia_source" in query
        assert "('SB1', 'AstroSpectroSB1')" in query
        assert target["route"] == "nss_companion" and target["nss_solution_type"] == "AstroSpectroSB1"
        assert all(target[k] == float(v) and target["source_row"][k] == v for k, v in orbit.items())


def test_mast_only_bootstrap_bounds_timeseries_samples_and_preserves_queries():
    from cygnus.multi.archives.astronomy import MAST_API

    module = scout()
    c = module.normalize_config(config(sources=["mast"], bootstrap_top=3, mast_collections=["TESS", "Kepler", "K2", "HST"]))
    seen = []

    def mashup(service, params, *, pagesize):
        assert service == "Mast.Caom.Filtered"
        filters = {r["paramName"]: r["values"] for r in params["filters"]}
        collection, = filters["obs_collection"]
        assert filters["dataproduct_type"] == ["timeseries"]
        if collection == "TESS":
            assert filters["provenance_name"] == ["SPOC"]
        seen.append((collection, pagesize))
        names = {"TESS": "2", "Kepler": "kplr000000003", "K2": "ktwo000000004"}
        return {"data": [{"target_name": names[collection], "s_ra": 10., "s_dec": 20., "obsid": len(seen)}]}

    result = module.bootstrap(c, fetch=mashup)
    assert seen == [("TESS", 3), ("Kepler", 2), ("K2", 1)]
    assert [t["source_id"] for t in result["targets"]] == ["TESS:2", "Kepler:kplr000000003", "K2:ktwo000000004"]
    assert [result["targets"][i][key] for i, key in enumerate(("tic", "kic", "epic"))] == [2, 3, 4]
    for target, query in zip(result["targets"], result["queries"], strict=True):
        assert target["route"] == "blind_transit"
        assert target["catalogue_endpoint"] == query["endpoint"] == MAST_API
        assert target["catalogue_query"] == query["query"]
        assert target["catalogue_retrieved_utc"] == query["retrieved_utc"]


def test_gaia_scout_recipe_normalizes():
    import yaml

    path = Path(__file__).resolve().parents[1] / "cloud" / "scout_gaia.yaml"
    recipe = scout().normalize_config(yaml.safe_load(path.read_text(encoding="utf-8")))
    assert recipe["sources"] == ["gaia", "mast", "koa"]
    assert recipe["bootstrap_source"] == "gaia" and recipe["bootstrap_top"] == 25
    assert (recipe["field_limit"], recipe["target_limit"], recipe["rows_per_catalogue"], recipe["products_per_source"],
            recipe["cone_arcsec"], recipe["max_jobs"]) == (1, 2, 5, 1, 60, 25)
    assert recipe["mast_collections"] == ["TESS", "Kepler", "K2"]
    assert recipe["fields"] == recipe["solar_objects"] == []


def test_catalogue_candidates_keep_source_ids_and_do_not_merge_by_position():
    module = scout()
    a = module.catalogue_targets("gaia", [{"source_id": "1234567890123456789", "ra": "10", "dec": "20"}], "field")
    b = module.catalogue_targets("simbad", [{"main_id": "different", "ra": "10", "dec": "20"}], "field")
    merged = module.merge_targets(a + a + b)
    assert len(merged) == 2
    assert merged[0]["source_id"] == "1234567890123456789"
    assert all(t["route"] != "transit" for t in merged)
    assert module.catalogue_targets("gaia", [{"source_id": "x", "ra": "nan", "dec": "20"}], "f") == []


def test_native_discovery_records_query_rows_and_outage_separately(tmp_path, monkeypatch):
    module = scout()
    calls = []
    adapters(monkeypatch, calls)
    target = module.bootstrap(module.normalize_config(config()), fetch=lambda q: [toi()])["targets"][0]
    result = module.discover({"source": "gaia", "target": target, "options": {"radius_arcsec": 30}, "limit": 3})
    assert result["state"] == "answered"
    assert result["queries"][0]["query"] == "SELECT synthetic_fixture"
    assert result["targets"][0]["source_id"] == "1234567890123456789"
    assert result["products"][0]["ref"]["extra"]["rows"]
    adapters(monkeypatch, calls, outage=True)
    failed = module.discover({"source": "gaia", "target": target, "options": {}, "limit": 3})
    assert failed["state"] == "unavailable" and not failed["products"]


def test_scout_reports_all_sources_and_preserves_products_and_routed_targets(tmp_path, monkeypatch):
    module = scout()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    calls = []
    adapters(monkeypatch, calls)
    monkeypatch.setattr(module, "bootstrap", lambda c: module._bootstrap(c, lambda q: [toi()]))
    receipt = module.scout(tmp_path, config(), executor=module.direct_executor)
    assert receipt["schema"] == "cygnus.scout_result/1"
    assert {t["source"] for t in receipt["targets"]} >= {"exoarchive", "gaia"}
    assert "earthdata" in receipt["sources"]
    assert receipt["sources"]["earthdata"]["state"] == "not_requested"
    assert any(p["ref"]["archive"] == "mast" for p in receipt["products"])
    assert any(name == "mast" for name, _, _ in calls)
    from cygnus.skyrecord import validate
    capsule = module.capsule(tmp_path, receipt)
    assert not validate(json.loads((capsule / "sky_record.json").read_text()), tmp_path)
    original = len(calls)
    again = module.scout(tmp_path, module.state_path(tmp_path, receipt) / "PLAN.json", executor=module.direct_executor)
    assert again == receipt and len(calls) == original
    path = next((capsule / "jobs").glob("*.json"))
    path.write_text("{}")
    with pytest.raises(ValueError, match="checkpoint|changed|hash"):
        module.scout(tmp_path, module.state_path(tmp_path, receipt) / "PLAN.json", executor=module.direct_executor)


def test_mast_image_discovery_uses_image_filter_and_image_reader():
    from cygnus.multi.archives.astronomy import MastAdapter
    from cygnus.multi.archives.base import Target
    calls = []
    adapter = MastAdapter()
    def mashup(service, params, **kwargs):
        calls.append(params)
        return {"data": [{"obsid": 1}]} if len(calls) == 1 else {"data": [
            {"productFilename": "jwst_synthetic_i2d.fits", "productSubGroupDescription": "I2D", "obs_collection": "JWST"}]}
    adapter._mashup = mashup
    refs = adapter.discover(Target("field", 10., 20.), collection="JWST", provenance="", subgroup="I2D",
                            radius_arcsec=30, dataproduct_type="image")
    assert next(f["values"] for f in calls[0]["filters"] if f["paramName"] == "dataproduct_type") == ["image"]
    assert refs[0].format == "fits_image" and refs[0].kind == "image"


def test_download_cap_does_not_accept_a_truncated_product(tmp_path, monkeypatch):
    from cygnus.fileio import atomic_write_text
    module = scout()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    def fetch(url, dest, **kwargs):
        assert kwargs["max_bytes"] == 1024
        atomic_write_text(dest, "truncated fixture")
        atomic_write_text(dest.with_name(dest.name + ".part"), "partial fixture")
        return {"truncated": True, "bytes": 1024}
    monkeypatch.setattr("cygnus.ingest.netio.fetch_to_file", fetch)
    product = {"target": {"name": "field", "ra_deg": 10., "dec_deg": 20.},
               "ref": {"archive": "mast", "product_id": "x.fits", "url": "https://example.invalid/x.fits",
                       "format": "fits_image", "kind": "image", "extra": {}}}
    path = tmp_path / "scratch/x.fits"
    result = module.fetch_product(product, path, 1024)
    assert result["state"] == "budget_stopped" and not result["eligible"]
    assert not path.exists() and not path.with_name(path.name + ".part").exists()


def test_truncated_acquisition_releases_quota_for_the_next_product(tmp_path, monkeypatch):
    from requests import Response

    from cygnus import throttle
    from cygnus.ingest import netio

    module = scout()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    names = ["large.csv", "small.csv"]
    bodies = [b"x" * (2 * 1024**2), b"row\n" + b"1\n" * (256 * 1024 - 2)]
    requested = []

    def discover(job):
        return {"state": "answered", "products": [
            {"target": job["target"], "ref": {"archive": "mast", "product_id": name,
             "url": f"https://example.invalid/{name}", "format": "csv", "kind": "table"}} for name in names]}

    def request(method, url, **kwargs):
        name = url.rsplit("/", 1)[-1]
        requested.append(name)
        response = Response()
        response.status_code = 200
        response.raw = BytesIO(bodies[names.index(name)])
        return response

    monkeypatch.setattr(module, "discover", discover)
    monkeypatch.setattr(throttle, "wait", lambda _: None)
    monkeypatch.setattr(netio, "default_session", lambda: SimpleNamespace(request=request))
    field = {"name": "field", "ra_deg": 10., "dec_deg": 20., "position_source": "synthetic fixture"}
    c = config(sources=["mast"], fields=[field],
               mast_collections=["TESS"], budget={"product_mb": 1, "scratch_mb": 1, "min_free_mb": 1})
    found = module.scout(tmp_path, c, executor=module.direct_executor, max_workers=2)
    acquired = module.acquire(tmp_path, module.capsule(tmp_path, found) / "SCOUT.json",
                              executor=module.direct_executor, max_workers=2)

    first, second = acquired["products"]
    assert requested == names
    assert first["state"] == "budget_stopped" and "byte cap" in first["note"]
    managed = module.managed_scratch(found)
    assert not list(managed.rglob("large.csv*"))
    assert second["state"] == "downloaded" and second["bytes"] == 512 * 1024
    assert all(check["state"] == "passed" for check in second["checks"])
    assert module._verify_file(second).read_bytes() == bodies[1]
    assert module._scratch_size(managed) == second["bytes"]


def test_acquired_spoc_is_tic_bound_and_reused_by_cloud_plan(tmp_path, monkeypatch):
    from _multi_fixtures import write_spoc
    from astropy.io import fits
    from cygnus.fileio import sha256_file
    module = scout()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    target = module.bootstrap(module.normalize_config(config()), fetch=lambda q: [toi()])["targets"][0]
    product = {"target": target, "ref": {"archive": "mast", "product_id": "synthetic.fits",
        "url": "https://example.invalid/synthetic.fits", "format": "spoc_lc", "kind": "lightcurve", "extra": {}}}
    path = tmp_path / "scratch/data/synthetic.fits"
    def fetch(url, dest, **kwargs):
        write_spoc(dest, n=1728, cadence_s=600, bjdrefi=2459000, t_start=0, dips=[2.], sector=1)
        with fits.open(dest, mode="update") as hdus:
            hdus[0].header["TICID"] = 2
        return {"truncated": False, "bytes": dest.stat().st_size}
    monkeypatch.setattr("cygnus.ingest.netio.fetch_to_file", fetch)
    result = module.fetch_product(product, path, 1024**2)
    assert result["state"] == "downloaded" and result["eligible"]
    assert result["sha256"] == sha256_file(path)
    assert result["route"] == "transit"
    with fits.open(path, mode="update") as hdus:
        hdus[0].header["TICID"] = 3
    # A valid file is still not the requested target when its native identity differs.
    monkeypatch.setattr("cygnus.ingest.netio.fetch_to_file", lambda *a, **k: {"truncated": False})
    mismatch = module.fetch_product(product, path, 1024**2)
    assert not mismatch["eligible"] and mismatch["state"] == "identity_failed"


@pytest.mark.parametrize(("fmt", "identity", "header", "timesys", "eligible"), [
    ("spoc_lc", {"tic": 2}, {"TICID": "2.0"}, "TDB", True),
    ("spoc_lc", {"tic": 1}, {"TICID": True}, "TDB", False),
    ("spoc_lc", {"tic": 2}, {"TICID": 3, "RA_OBJ": 10., "DEC_OBJ": 20.}, "TDB", False),
    ("spoc_lc", {"tic": 2}, {"TICID": 2}, "UTC", False),
    ("spoc_lc", {}, {"RA_OBJ": 10.001, "DEC_OBJ": 20.}, "TDB", True),
    ("kepler_lc", {"kic": 3}, {"KEPLERID": "3"}, "TDB", True),
    ("kepler_lc", {"kic": 3}, {"KEPLERID": 2, "RA_OBJ": 10., "DEC_OBJ": 20.}, "TDB", False),
    ("kepler_lc", {"epic": 201000001, "tic": 2}, {"KEPLERID": "201000001"}, "TDB", True),
    ("k2_lc", {"epic": 201000001, "tic": 2}, {"KEPLERID": 201000001.0}, "TDB", True),
    ("k2_lc", {"epic": 201000001}, {"KEPLERID": "201000002", "RA_OBJ": 10., "DEC_OBJ": 20.}, "TDB", False),
    ("k2_lc", {}, {"RA_OBJ": 10.001, "DEC_OBJ": 20.}, "TDB", True),
    ("k2_lc", {}, {"RA_OBJ": 10.01, "DEC_OBJ": 20.}, "TDB", False),
    ("k2_lc", {}, {"RA_OBJ": 10., "DEC_OBJ": 91.}, "TDB", False),
])
def test_blind_mast_fits_uses_mission_identity_or_configured_cone(
        tmp_path, monkeypatch, fmt, identity, header, timesys, eligible):
    from _multi_fixtures import write_spoc
    from astropy.io import fits

    module = scout()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    target = {"name": "Gaia DR3 1234567890123456789", "source": "gaia", "ra_deg": 10., "dec_deg": 20., **identity}
    product = {"target": target, "selection": {"radius_arcsec": 5.}, "ref": {"archive": "mast",
        "product_id": "synthetic.fits", "url": "https://example.invalid/synthetic.fits", "format": fmt, "kind": "lightcurve"}}
    path = tmp_path / "scratch/data/synthetic.fits"

    def fetch(url, dest, **kwargs):
        write_spoc(dest, n=1728, cadence_s=600, bjdrefi=2459000, t_start=0, dips=[2.], sector=1)
        with fits.open(dest, mode="update") as hdus:
            hdus[0].header.update(header)
            hdus[1].header["TIMESYS"] = timesys
        return {"truncated": False}

    monkeypatch.setattr("cygnus.ingest.netio.fetch_to_file", fetch)
    result = module.fetch_product(product, path, 1024**2)
    assert result["eligible"] is eligible
    assert result["route"] == ("blind_transit" if eligible else "time_series_review")
    checks = {c["name"]: c["state"] for c in result["checks"]}
    assert checks["MAST FITS target identity"] == ("passed" if eligible or timesys != "TDB" else "failed")
    assert checks["Declared TDB time system"] == ("passed" if timesys == "TDB" else "inconclusive")
    assert result["state"] == ("identity_failed" if timesys == "TDB" and not eligible else "downloaded")


@pytest.mark.parametrize(("header", "time_check"), [({"TIMESYS": "TDB"}, "passed"), ({}, "inconclusive")])
def test_acquire_single_hdu_mast_fits_checks_primary_header(tmp_path, monkeypatch, header, time_check):
    from astropy.io import fits

    module = scout()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path))

    def fetch(url, dest, **kwargs):
        fits.PrimaryHDU(header=fits.Header({"TICID": 2, **header})).writeto(dest)
        return {"truncated": False}

    monkeypatch.setattr("cygnus.ingest.netio.fetch_to_file", fetch)
    product = {"target": {"name": "TIC 2", "tic": 2, "ra_deg": 10., "dec_deg": 20.}, "ref": {
        "archive": "mast", "product_id": "primary.fits", "url": "https://example.invalid/primary.fits",
        "format": "spoc_lc", "kind": "lightcurve"}}
    result = module.fetch_product(product, tmp_path / "primary.fits", 1024**2)

    assert result["state"] == "downloaded" and not result["eligible"]
    checks = {row["name"]: row["state"] for row in result["checks"]}
    assert checks["MAST FITS target identity"] == "passed"
    assert checks["Declared TDB time system"] == time_check
    assert checks["mast readable"] == "failed"


def test_scout_bridge_rejects_transit_acquisition_in_nss_mode(tmp_path):
    with pytest.raises(ValueError, match="^nss_companion mode does not accept a transit scout acquisition$"):
        scout().bridge_config(tmp_path, {"mode": "nss_companion"}, tmp_path / "ACQUISITION.json")


def test_blind_acquisition_verifies_files_and_preserves_mission_format_in_pins(tmp_path, monkeypatch):
    from _multi_fixtures import write_spoc
    from astropy.io import fits

    module = scout()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    field = {"name": "Synthetic field", "ra_deg": 10., "dec_deg": 20., "position_source": "synthetic"}

    def discover(job):
        product = {"target": job["target"], "selection": job["options"],
                   "ref": {"archive": "mast", "product_id": "synthetic.fits", "format": "kepler_lc",
                           "url": "https://example.invalid/synthetic.fits"}}
        return {"state": "answered", "products": [product], "targets": [], "queries": []}

    def fetch(url, dest, **kwargs):
        write_spoc(dest, n=1728, cadence_s=600, bjdrefi=2459000, t_start=0, dips=[2.], sector=1)
        with fits.open(dest, mode="update") as hdus:
            hdus[0].header.update({"RA_OBJ": 10., "DEC_OBJ": 20.})
        return {"truncated": False}

    monkeypatch.setattr(module, "discover", discover)
    monkeypatch.setattr("cygnus.ingest.netio.fetch_to_file", fetch)
    c = config(sources=["mast"], fields=[field], mast_collections=["Kepler"])
    found = module.scout(tmp_path, c, executor=module.direct_executor)
    out = module.capsule(tmp_path, found)
    acquired = module.acquire(tmp_path, out / "SCOUT.json", executor=module.direct_executor)
    path = out / "ACQUISITION.json"
    verified = module.verified_acquisition(tmp_path, path)
    assert verified == acquired
    row, = module.eligible_transit_products(verified)
    assert row["route"] == "blind_transit"
    assert module.eligible_transit_products({"products": [row, {"eligible": True, "route": "transit"},
                                                          {**row, "eligible": False}]})[-1]["route"] == "transit"
    cfg = module.bridge_config(tmp_path, {"mode": "blind_transit"}, path)
    pin_plan = {"config": cfg, "targets": {"synthetic-field": field}}
    pin, = module.pinned_inputs(tmp_path, pin_plan, "synthetic-field")
    assert pin["format"] == "kepler_lc" and "tic" not in pin and pin["expected_sha256"] == row["sha256"]
    module._verify_file(row).write_bytes(b"changed FITS")
    with pytest.raises(ValueError, match="checksum"):
        module.verified_acquisition(tmp_path, path)


def test_acquisition_resume_and_transit_bridge_are_bound_to_downloaded_bytes(tmp_path, monkeypatch):
    from _multi_fixtures import write_spoc
    from astropy.io import fits
    from cygnus import cloud
    from cygnus.fileio import sha256_file
    module = scout()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    calls, downloads = [], []
    adapters(monkeypatch, calls)
    monkeypatch.setattr(module, "bootstrap", lambda c: module._bootstrap(c, lambda q: [toi()]))
    def fetch(url, dest, **kwargs):
        downloads.append(url)
        write_spoc(dest, n=1728, cadence_s=600, bjdrefi=2459000, t_start=0, dips=[2.], sector=1)
        with fits.open(dest, mode="update") as hdus:
            hdus[0].header["TICID"] = 2
        return {"truncated": False, "bytes": dest.stat().st_size}
    monkeypatch.setattr("cygnus.ingest.netio.fetch_to_file", fetch)
    found = module.scout(tmp_path, config(sources=["exoarchive", "mast"], mast_collections=["TESS"]),
                         executor=module.direct_executor)
    out = module.capsule(tmp_path, found)
    acquired = module.acquire(tmp_path, (out / "SCOUT.json").relative_to(tmp_path).as_posix(), executor=module.direct_executor)
    assert downloads == [SPOC_S3] and acquired["products"][0]["eligible"]
    assert acquired["products"][0]["download_endpoint"] == SPOC_S3
    assert module.acquire(tmp_path, out / "SCOUT.json", executor=module.direct_executor) == acquired
    assert len(downloads) == 1
    cfg = module.bridge_config(tmp_path, {"schema": "cygnus.cloud/1", "queue": "unused.csv", "limit": 1,
                                         "max_tier": "T2"}, out / "ACQUISITION.json")
    plan = cloud.make_plan(tmp_path, cfg, refresh=lambda row: {**row,
        "catalogue_query": "synthetic exact-source recheck", "catalogue_retrieved_utc": found["targets"][0]["catalogue_retrieved_utc"]})
    worker_scratch = tmp_path / "scratch/worker"
    pins = module.seed_products(tmp_path, plan, "toi-2-01", worker_scratch)
    path = worker_scratch / "campaign_toi-2-01" / SPOC_FILENAME
    assert len(pins) == 1 and pins[0]["expected_sha256"] == sha256_file(path)
    assert pins[0]["url"] == SPOC_S3
    from cygnus.multi import runner, scaffold, steps
    from cygnus.fileio import atomic_write_json
    def native_run(spec_path, *, ledger, root):
        spec = runner.load_spec(spec_path)
        params = next(s["fetch_products"] for s in spec["steps"] if "fetch_products" in s)
        assert "from_targets" not in params and spec["input"]["products"] == pins
        ctx = runner.Context(spec, ledger, root)
        ctx.step = "fetch_products"
        got = steps.step_fetch_products(ctx, params)
        assert got["products"][SPOC_FILENAME]["pinned"]
        assert not got["products"][SPOC_FILENAME]["fetched_now"]
        runner.write_record(ctx, True)
        (ctx.outdir / "runner").mkdir()
        atomic_write_json(ctx.outdir / "runner/RUN_SUMMARY.json", {"complete": True})
    monkeypatch.setattr(runner, "run", native_run)
    monkeypatch.setattr(scaffold, "draft_report", lambda *a, **k: [])
    monkeypatch.setenv("CYGNUS_SCRATCH", str(worker_scratch))
    assert cloud.run_stage(tmp_path, plan, "toi-2-01", "screen")["status"] == "completed"
    assert len(downloads) == 1
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    source = module._verify_file(acquired["products"][0])
    source.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="changed|checksum|hash"):
        module.bridge_config(tmp_path, cfg, out / "ACQUISITION.json")


def test_modified_scout_summary_cannot_inject_unqueried_products(tmp_path, monkeypatch):
    module = scout()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    adapters(monkeypatch, [])
    monkeypatch.setattr(module, "bootstrap", lambda c: module._bootstrap(c, lambda q: [toi()]))
    found = module.scout(tmp_path, config(), executor=module.direct_executor)
    path = module.capsule(tmp_path, found) / "SCOUT.json"
    changed = json.loads(path.read_text())
    changed["products"] = []
    path.write_text(json.dumps(changed))
    with pytest.raises(ValueError, match="lineage|receipt|changed"):
        module.acquire(tmp_path, path, executor=module.direct_executor)


def test_named_solar_context_does_not_fabricate_a_sky_position(tmp_path, monkeypatch):
    from cygnus.multi.archives import base
    from cygnus.multi.archives.base import ArchiveAdapter
    module = scout()
    seen = []
    class Adapter(ArchiveAdapter):
        def discover(self, target, **kwargs):
            seen.append(target)
            return []
    monkeypatch.setattr(base, "get", lambda name: Adapter())
    result = module.discover({"source": "mpc", "target": {"name": "1 Ceres"}, "limit": 1, "options": {}})
    assert result["state"] == "answered_empty"
    assert seen[0].ra_deg is None and seen[0].dec_deg is None


def test_generated_cutout_is_a_plan_until_an_archive_request_answers():
    module = scout()
    result = module.discover({"source": "skyview", "target": {"name": "field", "ra_deg": 10., "dec_deg": 20.},
                              "limit": 1, "options": {"size_deg": .01, "pixels": 32}})
    assert result["state"] == "planned" and result["products"] and not result["queries"]


def test_skyview_resolves_a_download_url_instead_of_using_legacy_get(tmp_path, monkeypatch):
    from astroquery.skyview import SkyView
    from astropy.io import fits
    import numpy as np
    module = scout()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    queries, urls = [], []
    def resolve(position, survey, **kwargs):
        queries.append((position, survey, kwargs))
        return ["https://example.invalid/skyview-result.fits"]
    monkeypatch.setattr(SkyView, "get_image_list", resolve)
    def fetch(url, dest, **kwargs):
        urls.append(url)
        dest.parent.mkdir(parents=True, exist_ok=True)
        fits.PrimaryHDU(np.ones((32, 32))).writeto(dest)
        return {"truncated": False}
    monkeypatch.setattr("cygnus.ingest.netio.fetch_to_file", fetch)
    found = module.discover({"source": "skyview", "target": {"name": "field", "ra_deg": 10., "dec_deg": 20.},
                            "limit": 1, "options": {"size_deg": .01, "pixels": 32}})
    result = module.fetch_product(found["products"][0], tmp_path / "scratch/image.fits", 1024**2)
    assert result["state"] == "downloaded" and result["route"] == "image_review"
    assert urls == ["https://example.invalid/skyview-result.fits"]
    assert queries and any(r["operation"] == "skyview_image_list" for r in result["queries"])


def test_eso_download_selects_science_link_and_preserves_access_failure(tmp_path, monkeypatch):
    from astropy.table import Table
    from astropy.io import fits
    import numpy as np
    from cygnus.multi.archives import base
    module = scout()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    adapter = base.get("eso")
    class Response:
        content = b"synthetic VOTable seam"
        def raise_for_status(self):
            pass
    monkeypatch.setattr(adapter, "http_get", lambda *a, **k: Response())
    monkeypatch.setattr("cygnus.ingest.tap.parse_votable_bytes", lambda content: Table(
        rows=[("#auxiliary", "https://example.invalid/aux.fits"), ("#this", "https://example.invalid/science.fits")],
        names=["semantics", "access_url"]))
    selected = []
    def fetch(url, dest, **kwargs):
        selected.append(url)
        dest.parent.mkdir(parents=True, exist_ok=True)
        fits.PrimaryHDU(np.ones((10, 10))).writeto(dest)
        return {"truncated": False}
    monkeypatch.setattr("cygnus.ingest.netio.fetch_to_file", fetch)
    product = {"target": {"name": "field", "ra_deg": 10., "dec_deg": 20.}, "ref": {
        "archive": "eso", "product_id": "synthetic", "format": "fits_image", "kind": "image",
        "url": "https://example.invalid/datalink", "extra": {}}}
    result = module.fetch_product(product, tmp_path / "scratch/eso.fits", 1024**2)
    assert selected == ["https://example.invalid/science.fits"]
    assert result["state"] == "downloaded" and not result["eligible"]
    def forbidden(*a, **k):
        raise PermissionError("synthetic HTTP 401")
    monkeypatch.setattr("cygnus.ingest.netio.fetch_to_file", forbidden)
    assert module.fetch_product(product, tmp_path / "scratch/forbidden.fits", 1024**2)["state"] == "unavailable"


def test_real_supervised_worker_records_unavailable_without_a_completion_checkpoint(tmp_path, monkeypatch):
    module = scout()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    plan = module._plan(tmp_path, config())
    jobs = module.Jobs(tmp_path, plan)
    result = jobs.run({"kind": "discover", "source": "worldview", "target": {
        "name": "field", "ra_deg": 10., "dec_deg": 20.}, "limit": 1, "options": {}})
    assert result["state"] == "unavailable" and result["resource"]["state"] == "ok"
    assert not list((module.state_path(tmp_path, plan) / "checkpoints").glob("*.json"))


def test_download_size_mismatch_is_not_an_eligible_file(tmp_path, monkeypatch):
    from cygnus.fileio import atomic_write_text
    module = scout()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    def fetch(url, dest, **kwargs):
        atomic_write_text(dest, "short")
        return {"truncated": False}
    monkeypatch.setattr("cygnus.ingest.netio.fetch_to_file", fetch)
    product = {"target": {"name": "field", "ra_deg": 10., "dec_deg": 20.}, "ref": {
        "archive": "mast", "product_id": "x.fits", "url": "https://example.invalid/x.fits",
        "format": "fits_image", "kind": "image", "size_bytes": 100, "extra": {}}}
    result = module.fetch_product(product, tmp_path / "scratch/x.fits", 1024)
    assert result["state"] == "integrity_failed" and not result["eligible"]


def test_scout_summary_change_is_rejected_on_resume(tmp_path, monkeypatch):
    module = scout()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    adapters(monkeypatch, [])
    monkeypatch.setattr(module, "bootstrap", lambda c: module._bootstrap(c, lambda q: [toi()]))
    found = module.scout(tmp_path, config(), executor=module.direct_executor)
    (module.capsule(tmp_path, found) / "SCOUT.json").write_text("{}")
    with pytest.raises(ValueError, match="receipt|changed|hash"):
        module.scout(tmp_path, module.state_path(tmp_path, found) / "PLAN.json", executor=module.direct_executor)


def test_inline_koa_metadata_is_retained_as_a_table_without_raw_spectrum_claim(tmp_path, monkeypatch):
    module = scout()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    product = {"target": {"name": "field", "ra_deg": 10., "dec_deg": 20.}, "ref": {
        "archive": "koa", "product_id": "metadata.csv", "format": "table", "kind": "table", "url": None,
        "extra": {"inline": True, "rows": [{"koaid": "synthetic", "ra": 10., "dec": 20.}]}}}
    result = module.fetch_product(product, tmp_path / "scratch/metadata.csv", 1024**2)
    assert result["state"] == "downloaded" and result["route"] == "catalogue_review"
    assert not result["eligible"] and "synthetic" in (tmp_path / "scratch/metadata.csv").read_text()


def test_request_trace_restores_class_method_lookup_after_use(monkeypatch):
    from cygnus.multi.archives.spectroscopy import KoaAdapter
    from cygnus.multi.archives.base import ArchiveAdapter, Target
    module = scout()
    adapter = KoaAdapter()
    with module.trace(adapter, []):
        pass
    assert "tap_csv" not in adapter.__dict__
    seen = []
    def changed(self, endpoint, query, **kwargs):
        seen.append(query)
        return []
    monkeypatch.setattr(ArchiveAdapter, "tap_csv", changed)
    adapter.discover(Target("field", 10., 20.))
    assert seen and "koa_hires" in seen[0]


def test_parallel_scout_and_acquire_keep_receipt_order_and_reserve_scratch(tmp_path, monkeypatch):
    from cygnus.fileio import sha256_file

    module = scout()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    catalogues = ["gaia", "vizier", "simbad"]
    collections = ["TESS", "Kepler", "K2", "HST", "JWST"]
    position = {"name": "field", "ra_deg": 10., "dec_deg": 20., "position_source": "synthetic"}
    c = config(sources=[*catalogues, "mast", "horizons", "skybot"], fields=[position], solar_objects=["Ceres"],
               epoch_utc="2026-10-01T00:00:00Z", mast_collections=collections, budget={
                   "scratch_mb": 15 / 1024**2, "product_mb": 5 / 1024**2, "min_free_mb": 1})
    catalogue_overlap, discovery_overlap, download_overlap = Barrier(3), Barrier(3), Barrier(3)
    third_found = Event()
    completion, caps = [], []
    guard = Lock()

    def product_discovery(job):
        source = job["source"]
        products = []
        if source in catalogues:
            catalogue_overlap.wait(timeout=5)
        if source == "mast":
            name = job["options"]["collection"]
            if name in collections[:3]:
                discovery_overlap.wait(timeout=5)
                if name == collections[0]:
                    assert third_found.wait(timeout=5)
                with guard:
                    completion.append(name)
                if name == collections[2]:
                    third_found.set()
            products.append({"target": job["target"], "ref": {"archive": "mast", "product_id": name,
                             "url": f"https://example.invalid/{name}", "format": "csv", "kind": "table"}})
        return {"state": "answered" if products else "answered_empty", "targets": [], "products": products,
                "queries": []}

    def download(url, dest, *, max_bytes, **kwargs):
        name = url.rsplit("/", 1)[1]
        with guard:
            caps.append((name, max_bytes))
        if name in collections[:3]:
            download_overlap.wait(timeout=5)
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = b"a\n1\n"[:max_bytes]
        dest.write_bytes(data)
        return {"truncated": len(data) < 4}

    monkeypatch.setattr(module, "discover", product_discovery)
    monkeypatch.setattr("cygnus.ingest.netio.fetch_to_file", download)
    found = module.scout(tmp_path, c, executor=module.direct_executor, max_workers=3)
    assert completion.index("K2") < completion.index("TESS")
    assert [r["source"] for r in found["attempts"]] == ["exoarchive", *catalogues, *(["mast"] * 5), "horizons", "skybot"]
    assert [p["ref"]["product_id"] for p in found["products"]] == collections
    state = module.state_path(tmp_path, found)
    out = module.capsule(tmp_path, found)

    def no_new_job(*args):
        pytest.fail("checkpointed job was restarted")

    assert module.scout(tmp_path, state / "PLAN.json", executor=no_new_job, max_workers=3) == found
    acquired = module.acquire(tmp_path, out / "SCOUT.json", executor=module.direct_executor, max_workers=3)
    assert [p["product"]["ref"]["product_id"] for p in acquired["products"]] == collections
    assert [p["state"] for p in acquired["products"]] == ["downloaded"] * 3 + ["budget_stopped"] * 2
    assert dict(caps) == {"TESS": 5, "Kepler": 5, "K2": 5, "HST": 3, "JWST": 3}
    assert module._scratch_size(module.managed_scratch(found)) == 12
    assert len(acquired["checkpoints"]) == 3
    for key, saved in (found["checkpoints"] | acquired["checkpoints"]).items():
        assert json.loads((state / "checkpoints" / f"{key}.json").read_text()) == saved
        assert sha256_file(out / "jobs" / f"{key}.json") == saved["sha256"]
        assert "reserved_cap" not in saved["job"]
    caps.clear()
    resumed = module.acquire(tmp_path, out / "SCOUT.json", executor=module.direct_executor, max_workers=3)
    assert resumed["products"][:3] == acquired["products"][:3]
    assert caps == [("HST", 3), ("JWST", 3)]


def test_parallel_jobs_apply_limits_in_input_order_and_reuse_verified_results(tmp_path):
    module = scout()
    plan = module._plan(tmp_path, config(max_jobs=2))
    overlap = Barrier(2)

    def executor(root, plan, job, job_path, output, remaining):
        assert remaining > 0
        overlap.wait(timeout=5)
        return {"state": "answered", "id": job["id"]}

    jobs = module.Jobs(tmp_path, plan, executor)
    descs = [{"kind": "discover", "id": k} for k in range(4)]
    found = jobs.run_many(descs, max_workers=3)
    assert [row.get("id") for row in found] == [0, 1, None, None]
    assert [row["state"] for row in found] == ["answered", "answered", "budget_stopped", "budget_stopped"]
    assert jobs.count == len(jobs.receipts) == 2
    resumed = module.Jobs(tmp_path, plan, executor)
    resumed.started -= plan["config"]["budget"]["run_seconds"]
    assert resumed.run_many(descs, max_workers=3) == found
    assert resumed.count == 0


@pytest.mark.parametrize("workers", [1, 2])
def test_duplicate_unavailable_job_runs_once_per_batch(tmp_path, workers):
    module = scout()
    plan = module._plan(tmp_path, config())
    calls = []

    def executor(root, plan, job, job_path, output, remaining):
        calls.append(job["key"])
        return {"state": "unavailable", "details": []}

    desc = {"kind": "discover", "id": "unavailable"}
    jobs = module.Jobs(tmp_path, plan, executor)
    results = jobs.run_many([desc, dict(desc)], max_workers=workers)
    assert len(calls) == 1
    assert [row["state"] for row in results] == ["unavailable", "unavailable"]
    results[0]["details"].append("changed")
    assert results[1]["details"] == []


def test_parallel_job_error_awaits_running_job_and_stops_scheduling(tmp_path):
    module = scout()
    plan = module._plan(tmp_path, config())
    overlap, finished = Barrier(2), Event()

    def executor(root, plan, job, job_path, output, remaining):
        assert job["id"] in {"broken", "running"}
        overlap.wait(timeout=5)
        if job["id"] == "broken":
            raise ValueError("synthetic executor error")
        finished.set()
        return {"state": "answered"}

    jobs = module.Jobs(tmp_path, plan, executor)
    descs = [{"kind": "discover", "id": key} for key in ("broken", "running", "broken", "unscheduled")]
    with pytest.raises(ValueError, match="synthetic executor error"):
        jobs.run_many(descs, max_workers=2)

    assert finished.is_set()
    assert jobs.count == 2
    assert jobs._descriptor(descs[1])["key"] in jobs.receipts


def test_direct_product_cache_hit_miss_and_disable(tmp_path, monkeypatch):
    import cygnus
    from cygnus.fileio import sha256_file

    module = scout()
    monkeypatch.delenv("CYGNUS_CACHE_DISABLE")
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path))
    calls, payload = [], b"a\n1\n"
    source = tmp_path / "source"
    source.write_bytes(payload)
    checksum = sha256_file(source)
    product = {"target": {"name": "field", "ra_deg": 10., "dec_deg": 20.}, "ref": {
        "archive": "mast", "product_id": "table", "url": "https://example.invalid/table", "format": "csv",
        "kind": "table", "size_bytes": len(payload), "expected_sha256": checksum}}

    def materialize(path, archive, pid, **kwargs):
        calls.append("materialize")
        assert (archive, pid) == ("mast", "table")
        assert kwargs == {"url": product["ref"]["url"], "expected_sha256": checksum,
                          "expected_bytes": len(payload), "max_bytes": 8}
        if "store" in calls:
            path.write_bytes(payload)
            return {"sha256": checksum}
        return None

    def store(path, archive, pid, **kwargs):
        assert sha256_file(path) == checksum
        assert (archive, pid) == ("mast", "table")
        assert kwargs == {"url": product["ref"]["url"], "expected_sha256": checksum}
        calls.append("store")
        return {"sha256": checksum}

    def fetch(url, path, **kwargs):
        calls.append("download")
        path.write_bytes(payload)
        return {"truncated": False}

    monkeypatch.setattr(cygnus, "cache", SimpleNamespace(materialize=materialize, store=store), raising=False)
    monkeypatch.setattr("cygnus.ingest.netio.fetch_to_file", fetch)
    miss = module.fetch_product(product, tmp_path / "miss", 8)
    hit = module.fetch_product(product, tmp_path / "hit", 8)
    monkeypatch.setenv("CYGNUS_CACHE_DISABLE", "1")
    disabled = module.fetch_product(product, tmp_path / "disabled", 8)
    assert [r["state"] for r in (miss, hit, disabled)] == ["downloaded"] * 3
    assert [r["cache_hit"] for r in (miss, hit, disabled)] == [False, True, False]
    assert [r["sha256"] for r in (miss, hit, disabled)] == [checksum] * 3
    assert hit["queries"][0]["operation"] == "cache_materialize"
    assert calls == ["materialize", "download", "store", "materialize", "download"]


@pytest.mark.parametrize("runner", ["multi", "campaign"])
def test_native_fetch_cache_rechecks_pins_and_tolerates_store_failure(tmp_path, monkeypatch, runner):
    import hashlib
    from importlib import import_module

    import cygnus

    module = import_module(f"cygnus.{runner}.steps")
    monkeypatch.delenv("CYGNUS_CACHE_DISABLE")
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path))
    payload = b"input bytes"
    checksum = hashlib.sha256(payload).hexdigest()
    calls = []
    content = None

    def materialize(path, archive, pid, **kwargs):
        calls.append("materialize")
        assert (archive, pid) == ("MAST", path.name)
        assert kwargs["expected_bytes"] == len(payload) and kwargs["max_bytes"] == 24
        if content is not None:
            path.write_bytes(content)
            return {"sha256": checksum}
        return None

    def store(path, archive, pid, **kwargs):
        calls.append("store")
        assert kwargs["expected_sha256"] == checksum
        raise OSError("synthetic cache write failure")

    def download(url, path, **kwargs):
        calls.append("download")
        path.write_bytes(payload)

    def fetch(pid, **pins):
        product = {"product_id": pid, "expected_sha256": checksum, "expected_bytes": len(payload), **pins}
        ctx = SimpleNamespace(scratch=tmp_path, spec={"input": {"products": [product]}},
                              ledger_has_product=lambda *a: True, check=lambda *a: None)
        if runner == "multi":
            return module._fetch_product(ctx, product, [tmp_path], max_bytes=24)[1]
        return module.step_fetch_products(ctx, {"max_product_bytes": 24})["products"][pid]

    monkeypatch.setattr(cygnus, "cache", SimpleNamespace(materialize=materialize, store=store), raising=False)
    monkeypatch.setattr("cygnus.ingest.netio.fetch_to_file", download)
    assert fetch("miss.fits")["fetched_now"]
    content = payload
    assert not fetch("hit.fits")["fetched_now"]
    content = b"short"
    with pytest.raises(RuntimeError, match="checksum/size mismatch"):
        fetch("bad-size.fits", expected_sha256=None)
    content = b"x" * len(payload)
    with pytest.raises(RuntimeError, match="checksum/size mismatch"):
        fetch("bad-hash.fits")
    assert calls == ["materialize", "download", "store", "materialize", "materialize", "materialize"]
