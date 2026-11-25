"""Offline Gaia TAP and NSS screen contract tests."""

import csv
import io
import json
from datetime import datetime
from pathlib import Path

import pytest
import yaml

from cygnus import nss_cloud, skyrecord
from cygnus.analysis.nss import SpectroscopicOrbit, spectroscopic_mass_constraint
from cygnus.campaign.tiers import unmapped_checks

SOURCE_ID = "2345678901234567890"
RETRIEVED = "2026-11-25T10:00:00Z"
TAP_ROW = {
    "source_id": SOURCE_ID, "ra": "123.5", "dec": "-24.25", "nss_solution_type": "SB1",
    "period": "100", "period_error": "0.5", "semi_amplitude_primary": "40",
    "semi_amplitude_primary_error": "0.4", "eccentricity": "0.2", "eccentricity_error": "0.02",
    "mass_flame": "1.2", "mass_flame_lower": "1.1", "mass_flame_upper": "1.4",
    "phot_g_mean_mag": "12.1", "ruwe": "1.3", "ipd_frac_multi_peak": "9",
    "goodness_of_fit": "2.1", "significance": "38",
}


def tap_csv(*rows):
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=TAP_ROW)
    writer.writeheader()
    writer.writerows(rows)
    return list(csv.DictReader(io.StringIO(stream.getvalue())))


@pytest.fixture
def source_row(monkeypatch):
    monkeypatch.setattr(nss_cloud, "now_utc", lambda: RETRIEVED)
    return nss_cloud.refresh_nss_target({"gaia_dr3_id": SOURCE_ID}, fetch=lambda _: tap_csv(TAP_ROW))


@pytest.mark.parametrize("raw", [
    {"top": True}, {"top": 0}, {"top": 201}, {"top": 3.0},
    {"solution_types": "SB1"}, {"solution_types": []}, {"solution_types": ["SB1C"]},
    {"solution_types": ["SB1') OR 1=1 --"]},
    {"min_mass_function_msun": False}, {"max_goodness_of_fit": float("nan")},
    {"min_significance": float("inf")}, {"max_ruwe": "2"},
])
def test_invalid_config(raw):
    with pytest.raises(ValueError):
        nss_cloud.normalize_nss_config(raw)


def test_config_defaults_and_allowed_types():
    config = nss_cloud.normalize_nss_config(None)
    assert config == nss_cloud.DEFAULT_NSS_CONFIG
    config["solution_types"].append("SB2")
    assert nss_cloud.DEFAULT_NSS_CONFIG["solution_types"] == ["SB1", "AstroSpectroSB1"]
    assert nss_cloud.normalize_nss_config({"solution_types": ["SB2", "Orbital"], "top": 200})["top"] == 200


def test_bounded_tap_sample_filters_rows_and_keeps_provenance(monkeypatch):
    calls = []
    monkeypatch.setattr(nss_cloud, "now_utc", lambda: RETRIEVED)

    def fetch(adql):
        calls.append(adql)
        return tap_csv(TAP_ROW, dict(TAP_ROW, source_id="42", mass_flame="", mass_flame_lower="", mass_flame_upper=""),
                       dict(TAP_ROW, source_id="bad"), dict(TAP_ROW, ra="NaN"), dict(TAP_ROW, dec="Infinity"))

    rows = nss_cloud.fetch_nss_candidates({"top": 5}, fetch=fetch)
    assert len(calls) == 1
    query = calls[0]
    assert query.startswith("SELECT TOP 5 ")
    assert "gaiadr3.nss_two_body_orbit" in query and "JOIN gaiadr3.gaia_source" in query
    assert "LEFT OUTER JOIN gaiadr3.astrophysical_parameters" in query
    assert "IN ('SB1', 'AstroSpectroSB1')" in query
    assert query.endswith("ORDER BY n.significance DESC, n.source_id ASC")
    assert [row["gaia_dr3_id"] for row in rows] == [SOURCE_ID, "42"]
    first, missing = rows
    assert first["name"] == f"Gaia DR3 {SOURCE_ID}"
    assert (first["ra_deg"], first["dec_deg"]) == (123.5, -24.25)
    assert first["period_days"] == 100
    assert first["rv_amplitude_kms"] == 40
    assert first["primary_mass_msun"] == 1.2
    assert first["primary_mass_error_msun"] == pytest.approx(0.2)
    for row in rows:
        assert row["position_source"] == "Gaia DR3 ICRS J2016.0"
        assert row["epoch"] == "J2016.0"
        assert row["catalogue_endpoint"] == "https://gea.esac.esa.int/tap-server/tap/sync"
        assert row["catalogue_query"] == query
        assert row["catalogue_retrieved_utc"] == RETRIEVED
    assert missing["primary_mass_msun"] is None
    assert missing["primary_mass_error_msun"] is None


def test_refresh_uses_exact_source_and_replaces_stale_fields(monkeypatch):
    queried = []
    monkeypatch.setattr(nss_cloud, "now_utc", lambda: RETRIEVED)

    def tap(self, endpoint, adql):
        queried.append((endpoint, adql))
        return tap_csv(dict(TAP_ROW, mass_flame="NaN"))

    monkeypatch.setattr(nss_cloud.GaiaAdapter, "tap_csv", tap)
    row = nss_cloud.refresh_nss_target({"name": f"Gaia DR3 {SOURCE_ID}", "primary_mass_msun": 9,
                                        "catalogue_query": "old query"})
    assert queried == [(nss_cloud.GAIA_NSS_TAP, row["catalogue_query"])]
    assert row["catalogue_query"].startswith("SELECT TOP 2 ")
    assert row["catalogue_query"].endswith(f"WHERE n.source_id = {SOURCE_ID}")
    assert row["catalogue_retrieved_utc"] == RETRIEVED
    assert datetime.fromisoformat(RETRIEVED.replace("Z", "+00:00")).utcoffset().total_seconds() == 0
    assert row["primary_mass_msun"] is None
    assert row["primary_mass_error_msun"] is None


@pytest.mark.parametrize("rows", [[], [TAP_ROW, TAP_ROW], [dict(TAP_ROW, source_id="42")]])
def test_refresh_fails_closed_without_one_exact_match(rows):
    with pytest.raises(ValueError, match="exactly one"):
        nss_cloud.refresh_nss_target({"gaia_dr3_id": SOURCE_ID}, fetch=lambda _: tap_csv(*rows))


@pytest.mark.parametrize("value", [True, "1.0", 123.0, "42 OR 1=1", "+42", "٤٢"])
def test_invalid_id_stops_refresh_before_fetch(value):
    with pytest.raises(ValueError, match="source_id"):
        nss_cloud.refresh_nss_target({"gaia_dr3_id": value}, fetch=lambda _: pytest.fail("queried an invalid ID"))


@pytest.mark.parametrize("changes", [
    {"name": ""}, {"gaia_dr3_id": "2e10"}, {"ra_deg": 361}, {"ra_deg": True},
    {"dec_deg": float("nan")}, {"dec_deg": -91}, {"catalogue_query": " "},
    {"catalogue_retrieved_utc": "2026-11-25T10:00:00"}, {"catalogue_retrieved_utc": "invalid"},
])
def test_validate_rejects_bad_source_rows(source_row, changes):
    with pytest.raises(ValueError):
        nss_cloud.validate_nss_target_row(dict(source_row, **changes))


def test_nss_target_coordinates_wrap_at_360_degrees(source_row):
    candidate, = nss_cloud.fetch_nss_candidates({}, fetch=lambda _: tap_csv(dict(TAP_ROW, ra="360.0")))
    assert candidate["ra_deg"] == 0.0
    assert nss_cloud.validate_nss_target_row(dict(source_row, ra_deg=360.0))["ra_deg"] == 0.0


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_sb1_screen_writes_a_valid_unverified_lead(tmp_path, source_row):
    out = tmp_path / "screen"
    result = nss_cloud.run_nss_screen(tmp_path, out, source_row, {"min_mass_function_msun": 0.1})
    triage = read_json(out / "NSS_TRIAGE.json")
    assert result == {"complete": True, "executed": ["nss_screen"], "triage": triage}
    orbit = SpectroscopicOrbit(100, 0.5, 40, 0.4, 0.2, 0.02, 1.2, 0.2, primary_rv_is_measured=True)
    expected = spectroscopic_mass_constraint(orbit)
    assert triage["mass_constraint"]["mass_function_msun"] == pytest.approx(expected.mass_function_msun)
    assert triage["mass_constraint"]["minimum_companion_msun"] == pytest.approx(expected.minimum_companion_msun)
    assert triage["outcome"] == "lead"
    assert triage["evidence"] == "Unverified lead"
    assert triage["controls"] == {
        "known_object_literature": "unknown", "rv_systematics": "unknown",
        "scan_law_alias": "clear", "blend_or_triple": "clear", "solution_quality": "clear",
    }
    rec = read_json(out / "sky_record.json")
    assert rec["id"] == f"gaia-dr3-{SOURCE_ID}"
    assert skyrecord.validate(rec, tmp_path) == []
    assert unmapped_checks([rec]) == set()
    assert rec["outcome"] == "lead"
    assert rec["evidence"] == "Unverified lead"
    assert {c["name"] for c in rec["checks"] if c["state"] == "not_tested"} == {
        "Gaia NSS known-object and literature review", "Gaia NSS radial-velocity systematics",
    }
    assert read_json(out / "SOURCE_ROW.json") == source_row
    assert read_json(out / "runner/RUN_SUMMARY.json") == {"complete": True}
    assert source_row["catalogue_query"] in (out / "SEARCH_LOG.md").read_text()
    assert all(caveat in (out / "REPORT.md").read_text() for caveat in triage["caveats"])


def test_screen_writes_custom_campaign_id(tmp_path, source_row):
    out = tmp_path / "screen"
    cid = "companion-survey-target"
    nss_cloud.run_nss_screen(tmp_path, out, source_row, None, cid=cid)
    assert read_json(out / "sky_record.json")["id"] == cid
    assert yaml.safe_load((out / "SPEC.yaml").read_text())["campaign_id"] == cid


@pytest.mark.parametrize("changes", [
    {"nss_solution_type": "Orbital"}, {"nss_solution_type": "SB2"},
    {"primary_mass_msun": None}, {"primary_mass_error_msun": None},
    {"eccentricity_error": float("inf")}, {"eccentricity_error": 0.4},
])
def test_screen_leaves_mass_unavailable_for_ineligible_orbits(tmp_path, source_row, changes):
    out = tmp_path / "screen"
    triage = nss_cloud.run_nss_screen(tmp_path, out, dict(source_row, **changes), None)["triage"]
    assert triage["mass_constraint"] is None
    assert (triage["outcome"], triage["evidence"]) == ("null", None)
    rec = read_json(out / "sky_record.json")
    assert rec["outcome"] == "bounded_null"
    assert skyrecord.validate(rec, tmp_path) == []


@pytest.mark.parametrize(("changes", "veto"), [
    ({"period_days": 63.0}, "scan_law_alias"),
    ({"period_days": 182.6}, "scan_law_alias"),
    ({"ruwe": 2.01, "ipd_frac_multi_peak": None}, "blend_or_triple"),
    ({"ipd_frac_multi_peak": 11, "ruwe": None}, "blend_or_triple"),
    ({"goodness_of_fit": 10.01, "significance": None}, "solution_quality"),
    ({"significance": 4.99}, "solution_quality"),
])
def test_triggered_controls_reject_even_when_mass_is_available(tmp_path, source_row, changes, veto):
    out = tmp_path / "screen"
    triage = nss_cloud.run_nss_screen(tmp_path, out, dict(source_row, **changes), None)["triage"]
    assert triage["controls"][veto] == "triggered"
    assert triage["mass_constraint"] is not None
    assert (triage["outcome"], triage["evidence"]) == ("artifact", None)
    rec = read_json(out / "sky_record.json")
    assert rec["outcome"] == "pipeline_check"
    assert rec["evidence"] is None
    assert skyrecord.validate(rec, tmp_path) == []
    assert unmapped_checks([rec]) == set()


def test_missing_metrics_and_explicit_external_controls(tmp_path, source_row):
    out = tmp_path / "screen"
    row = dict(source_row, ra_deg=360, goodness_of_fit=None, ipd_frac_multi_peak=None)
    triage = nss_cloud.run_nss_screen(tmp_path, out, row, None, external_controls={
        "known_object_literature": "clear", "rv_systematics": "triggered",
    })["triage"]
    assert triage["controls"]["solution_quality"] == triage["controls"]["blend_or_triple"] == "unknown"
    assert triage["controls"]["known_object_literature"] == "clear"
    assert triage["controls"]["rv_systematics"] == "triggered"
    assert triage["outcome"] == "artifact"
    rec = read_json(out / "sky_record.json")
    assert rec["targets"][0]["ra_deg"] == 0
    assert skyrecord.validate(rec, tmp_path) == []


def test_mass_function_below_threshold_is_a_null(tmp_path, source_row):
    result = nss_cloud.run_nss_screen(tmp_path, tmp_path / "screen", source_row, {"min_mass_function_msun": 1})
    triage = result["triage"]
    assert triage["mass_constraint"]["mass_function_msun"] < 1
    assert (triage["outcome"], triage["evidence"]) == ("null", None)


def test_recipe_fields():
    recipe_path = Path(__file__).resolve().parents[1] / "cloud/gaia_nss.yaml"
    recipe = yaml.safe_load(recipe_path.read_text())
    assert recipe["schema"] == "cygnus.cloud/1"
    assert recipe["mode"] == "nss_companion"
    assert recipe["limit"] == 3 and recipe["max_tier"] == "T0"
    assert recipe["source_max_age_hours"] == 24 and recipe["max_source_queries"] == 5
    assert recipe["retries"] == 1
    assert recipe["budget"] == {"scratch_mb": 512, "min_free_mb": 1024, "stage_seconds": 600, "run_seconds": 1800}
    assert recipe["discriminating_question"].endswith("?")
    assert nss_cloud.normalize_nss_config(recipe["nss"]) == {
        **nss_cloud.DEFAULT_NSS_CONFIG, "min_mass_function_msun": 0.1,
    }


def test_offline_cli_uses_saved_source(tmp_path, source_row, monkeypatch, capsys):
    saved = tmp_path / "saved.json"
    saved.write_text(json.dumps(source_row))
    monkeypatch.setattr(nss_cloud, "refresh_nss_target", lambda _: pytest.fail("offline CLI queried Gaia"))
    assert nss_cloud.main(["screen", "--row", str(saved), "--root", str(tmp_path), "--out", "screen"]) == 0
    assert json.loads(capsys.readouterr().out)["complete"] is True
    assert read_json(tmp_path / "screen/SOURCE_ROW.json") == source_row


def test_cli_rejects_root_output_directory(tmp_path, source_row, capsys):
    saved = tmp_path / "saved.json"
    saved.write_text(json.dumps(source_row))
    with pytest.raises(SystemExit) as exc:
        nss_cloud.main(["screen", "--row", str(saved), "--root", str(tmp_path), "--out", "."])
    assert exc.value.code == 2
    assert "subdirectory of the run root" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == [saved]


def test_cli_uses_nss_defaults_for_cloud_recipe_without_nss(tmp_path, source_row, capsys):
    saved = tmp_path / "saved.json"
    saved.write_text(json.dumps(source_row))
    recipe = tmp_path / "recipe.yaml"
    recipe.write_text("schema: cygnus.cloud/1\nmode: nss_companion\nmax_tier: T0\n")
    assert nss_cloud.main([
        "screen", "--row", str(saved), "--root", str(tmp_path), "--out", "screen", "--config", str(recipe),
    ]) == 0
    assert json.loads(capsys.readouterr().out)["complete"] is True
    spec = yaml.safe_load((tmp_path / "screen/SPEC.yaml").read_text())
    assert spec["nss"] == nss_cloud.DEFAULT_NSS_CONFIG


def test_live_cli_refreshes_selected_source(tmp_path, monkeypatch, capsys):
    queries = []

    def tap(self, endpoint, adql):
        queries.append(adql)
        return tap_csv(TAP_ROW)

    monkeypatch.setattr(nss_cloud.GaiaAdapter, "tap_csv", tap)
    assert nss_cloud.main(["screen", "--live", "--root", str(tmp_path), "--out", "screen"]) == 0
    assert len(queries) == 2
    assert queries[0].startswith("SELECT TOP 25 ")
    assert queries[1].endswith(f"WHERE n.source_id = {SOURCE_ID}")
    assert read_json(tmp_path / "screen/SOURCE_ROW.json")["catalogue_query"] == queries[1]
    assert json.loads(capsys.readouterr().out)["triage"]["evidence"] == "Unverified lead"
