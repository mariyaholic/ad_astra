"""Offline tests for T2 handback triage and its batch command."""
from __future__ import annotations

import io
import json
import signal
import sys
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from cygnus import live_stream
from cygnus import t2_triage as triage
from cygnus.ingest import netio
from tools import run_t2_triage

MID = 2459000.0
PERIOD = 7.0
CSV = (
    '\ufeffTIC ID,TOI,TFOPWG Disposition,Epoch (BJD),Period (days),Duration (hours),'
    'Depth (ppm),Epoch (BJD) err,Period (days) err,Comments\n'
    f'104,104.01, pc ,{MID + 2},7,2,500,0.001,0.0001,"published, primary"\n'
    f'TIC 104,104.02, eb ,{MID - 7},7,2,900,,,sibling\n'
    f'105,105.01,CP,{MID - 3.5},7,2,NaN,Infinity,,half-phase match\n'
    'invalid,222.01,PC,2459000,4,,,,,ignored\n'
    '106,,PC,2459000,4,,,,,ignored\n'
)


def _json(path, document):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _product(tic, sector):
    return f"tess2020000000000-s{sector:04d}-{tic:016d}-0001-s_lc.fits"


def _stage(capsule, tic, *, slug=None, loc="passed", displacement=None, checks=None, k=0, n=40, **fit):
    slug = slug or f"toi-{tic}-01"
    path = capsule / "targets" / slug / "T2"
    product = _product(tic or 0, 1)
    name = slug.replace("toi-", "TOI-").rsplit("-", 1)
    position = {"name": ".".join(name), "ra_deg": 15.0, "dec_deg": -2.0, "frame": "ICRS", "epoch": "J2015.5"}
    _json(path / "sky_record.json", {
        "status": "completed", "targets": [position], "products": [{"id": product}],
        "checks": [{"name": "Event-time prior art", "state": "passed"}],
    })
    event_checks = {key: ["passed", "Fixture check"] for key in triage.CHECKS.values()}
    event_checks.update(checks or {})
    event_checks["Difference-image centroid"] = [loc, "Fixture localization"]
    _json(path / "vetting/vetting.json", {"events": [{
        "label": "E1", "product": product, "sector": 1, "checks": event_checks,
        "fit": {"mid_bjd": MID, "duration_h": 2.0, "depth_ppm": 800.0, "depth_err_ppm": 100.0, "n_in": 14} | fit,
        "quality": {"flags_within_pad": {}}, "difference_image": {"oot_offset_over_sigma": displacement},
    }]})
    _json(path / "event_null.json", {"events": [{
        "product": product, "event_bjd": MID, "observed": {"state": "measured"},
        "null": {"n_exceed": k, "n_covered": n}, "injection": {"state": "passed"},
    }]})
    _json(path / "period_aliases.json", {"candidates": [
        {"product": product, "event_bjd": MID, "allowed_periods_days": [PERIOD]},
    ]})
    if tic is not None:
        _json(path / "SOURCE_ROW.json", {"tic": f"TIC {tic}", "tmag": 11.5})
    return slug, path


def _handback(capsule, rows, *, packed="2026-11-28T12:00:00Z"):
    _json(capsule / "HANDBACK.json", {"id": capsule.name, "packed_utc": packed, "targets": {
        slug: {"status": status, "earned": tier} for slug, status, tier in rows
    }})


def test_discover_completed_t2_handbacks_and_deduplicate_tics(tmp_path):
    sweep = tmp_path / "handbacks" / "cloud-a"
    recovery = tmp_path / "mirror" / "t1-recovery-v7-b01" / "cloud-b"
    first, _ = _stage(sweep, 101)
    second, newest = _stage(recovery, 101, slug="toi-201-01")
    recovered, recover_stage = _stage(recovery, None, slug="toi-102-01")
    latest = tmp_path / "handbacks" / "cloud-c"
    _, inferred = _stage(latest, None, slug=first)
    missing, missing_stage = _stage(sweep, 303)
    (missing_stage / "event_null.json").unlink()
    unfinished_record, unfinished_stage = _stage(sweep, 304)
    _json(unfinished_stage / "sky_record.json", {"status": "running"})
    _handback(sweep, [(first, "completed", "T2"), (missing, "completed", "T2"),
                      (unfinished_record, "completed", "T2"), ("toi-305-01", "failed", "T2"),
                      ("toi-306-01", "completed", "T1")])
    _handback(recovery, [(second, "completed", "T2"), (recovered, "completed", "T2")],
              packed="2026-11-28T20:00:00+02:00")
    _handback(latest, [(first, "completed", "T2")], packed="2026-11-28T21:00:00+04:00")
    _json(recovery / "LINEAGE.json", {"targets": {second: {"tic": 802}, recovered: {"tmag": 13.0}}})
    peers = tmp_path / "plans"
    _json(peers / "cloud-b" / "PLAN.json", {"targets": {recovered: {"tic": 102, "tmag": 14.0}}})
    _json(peers / "cloud-only" / "PLAN.json", {"targets": {"toi-900-01": {"tic": 900}}})

    rows = triage.discover_targets([tmp_path, sweep], peer_plans_dir=peers)
    assert {row["tic"] for row in rows} == {101, 102}
    by_tic = {row["tic"]: row for row in rows}
    assert by_tic[101]["stage"] == str(newest)
    assert by_tic[101]["handback"] == "cloud-b"
    assert by_tic[101]["handback_sha256"] == triage.sha256_file(recovery / "HANDBACK.json")
    assert by_tic[101]["identity_slugs"] == [second, first]
    assert by_tic[102]["stage"] == str(recover_stage)
    assert by_tic[102]["source_row"] == {"tic": 102, "tmag": 13.0}

    (newest / "SOURCE_ROW.json").unlink()
    _handback(latest, [(first, "completed", "T2")], packed="2026-11-29T00:00:00Z")
    by_tic = {row["tic"]: row for row in triage.discover_targets([tmp_path], peer_plans_dir=peers)}
    assert by_tic[101]["stage"] == str(inferred)
    assert by_tic[802]["stage"] == str(newest)


def test_exofop_csv_parses_siblings_and_reuses_verified_cache(tmp_path, monkeypatch):
    throttle = Mock()
    download = Mock(side_effect=lambda *args, **kwargs: io.BytesIO(CSV.encode()))
    monkeypatch.setattr("cygnus.throttle.wait", throttle)
    monkeypatch.setattr(triage, "urlopen", download)
    cache = tmp_path / "exofop_tois.csv"
    catalog, receipt = triage.fetch_exofop_tois(cache)
    assert set(catalog) == {104, 105}
    first, sibling = catalog[104]
    assert (first["toi"], sibling["toi"], first["disp"], sibling["disp"]) == ("104.01", "104.02", "PC", "EB")
    assert first["comments"] == "published, primary"
    assert (first["period_days"], first["t0_bjd"], first["duration_h"], first["depth_ppm"]) == (7, MID + 2, 2, 500)
    assert (first["epoch_err_days"], first["period_err_days"]) == (0.001, 0.0001)
    assert catalog[105][0]["depth_ppm"] is None and catalog[105][0]["epoch_err_days"] is None
    assert receipt["n_rows"] == 3
    assert receipt["sha256"] == triage.sha256_file(cache)
    assert triage.fetch_exofop_tois(cache) == (catalog, receipt)
    download.assert_called_once_with(triage.EXOFOP_TOI_CSV, timeout=30)
    throttle.assert_called_once_with(triage.EXOFOP_TOI_CSV)
    cache.write_text("invalid cache", encoding="utf-8")
    assert triage.fetch_exofop_tois(cache)[0] == catalog
    assert download.call_count == 2


@pytest.mark.parametrize(("contents", "error"), [
    ("TIC ID,TOI\n123,123.01\n", "Unexpected ExoFOP TOI CSV header"),
    (CSV.splitlines()[0] + "\ninvalid,123.01,PC,2459000,4,,,,,ignored\n", "no usable rows"),
])
def test_exofop_csv_rejects_invalid_snapshot(contents, error):
    with pytest.raises(ValueError, match=error):
        triage._parse_exofop(contents)


def test_stage_a_ranks_and_matches_events_deterministically(tmp_path, monkeypatch):
    capsule = tmp_path / "cloud-a"
    fixtures = {
        101: {}, 102: {"loc": "inconclusive"}, 103: {"depth_err_ppm": 250}, 104: {}, 105: {},
        106: {"checks": {triage.CHECKS["gap"]: ["failed", "Gap edge"]}},
        107: {"k": 1}, 108: {"displacement": 4.0}, 109: {"n_in": 3}, 110: {"n": 19},
    }
    _handback(capsule, [(_stage(capsule, tic, **opts)[0], "completed", "T2") for tic, opts in fixtures.items()])

    def lookup(tic, *, max_products, db_path):
        assert max_products == 4096 and db_path == tmp_path / "spoc.sqlite"
        return [{"product_id": _product(tic, 1), "sector": 1},
                {"product_id": _product(tic + 1, 2), "sector": 2},
                {"product_id": _product(tic, 3), "sector": 2},
                {"product_id": _product(tic, 3), "sector": 3}] * 2

    monkeypatch.setattr(triage.spoc_index, "lookup_spoc_lcs", lookup)
    targets = triage.discover_targets([tmp_path])
    catalog = triage._parse_exofop(CSV)
    kwargs = {"spoc_db": tmp_path / "spoc.sqlite"}
    inventory = triage.build_inventory(targets, catalog, **kwargs)
    assert triage.build_inventory(reversed(targets), catalog, **kwargs) == inventory
    assert [(row["tic"], row["bucket"]) for row in inventory] == [
        (101, "T3_PRIORITY_1"), (107, "T3_PRIORITY_1"), (102, "TOP_INCONCLUSIVE"),
        (108, "TOP_INCONCLUSIVE"), (104, "KNOWN_OR_SECONDARY"), (105, "KNOWN_OR_SECONDARY"),
        (106, "ARTIFACT_OR_WEAK"), (103, "ARTIFACT_OR_WEAK"), (110, "ARTIFACT_OR_WEAK"),
        (109, "ARTIFACT_OR_WEAK"),
    ]
    rows = {row["tic"]: row for row in inventory}
    assert rows[101]["used_sectors"] == [1]
    assert rows[101]["held_out_products"] == [{"sector": 3, "product_id": _product(101, 3)}]
    assert rows[104]["best_event"]["phase_collisions"]["primary"] == [
        {"toi": "104.02", "offset_days": 0.0, "disp": "EB"},
    ]
    assert rows[104]["best_event"]["closure"] == "closed_known_toi"
    assert rows[105]["best_event"]["phase_collisions"]["secondary"][0]["toi"] == "105.01"
    assert rows[105]["best_event"]["closure"] is None
    assert rows[106]["best_event"]["closure"] == "closed_gap_artifact"
    assert rows[107]["best_event"]["clean_null"] is False
    assert rows[108]["best_event"]["displacement_sigma"] == 4.0
    assert rows[109]["best_event"] is None


def _guards():
    return {"gap_sap": {"state": "passed"}, "scattered_light": {"state": "passed"}}


def test_analyze_sector_passes_held_out_photometry_to_independent_checker(tmp_path, monkeypatch):
    discovery, held_out = _product(101, 1), _product(101, 3)
    times = [MID + PERIOD - 1, MID + PERIOD + 1]
    light_curve = SimpleNamespace(t=times, q=[0, 0], ok=SimpleNamespace(sum=lambda: 2), col={"PDCSAP_FLUX": [1., 1.]})
    vet = SimpleNamespace(sinusoidal_variability_guard=lambda lc, siblings: {"state": "passed"})
    monkeypatch.setitem(sys.modules, "cygnus.campaign.vet", vet)
    monkeypatch.setattr(triage, "_load_spoc", lambda *args: (light_curve, {"DATA_REL": 1}))
    monkeypatch.setattr(triage, "_sliding_boxes", lambda *args: [{"mid_bjd": MID + PERIOD, **_guards()}])
    monkeypatch.setattr(triage, "_event_guards", lambda *args: _guards())
    monkeypatch.setattr(triage, "_catalog_recovery", lambda *args: [])
    photometry = Mock(side_effect=lambda item: (item["time_bjd_tdb"],))
    monkeypatch.setattr(triage.t3_packets, "_photometry", photometry)
    monkeypatch.setattr(triage.t3_packets, "_measure_window", lambda *args: {"state": "detected"})
    event = {"label": "E1", "product": discovery, "mid_bjd": MID, "duration_h": 2, "depth_ppm": 800}
    target = {"name": "TOI-101.01", "tic": 101, "best_event": event, "catalog_tois": [],
              "products": [discovery], "used_sectors": [1]}
    aliases = {"candidates": [{"event_bjd": MID, "product": discovery, "allowed_periods_days": [PERIOD]}]}
    result = triage.analyze_sector(tmp_path / held_out, {"sector": 3, "product_id": held_out, "archive": "MAST"},
                                   target, aliases, Event())
    assert result["independent"]["state"] == "passed"
    assert "archive_errors" not in result["independent"]
    assert result["independent"]["products"][0]["product_id"] == held_out
    trial, = result["independent"]["tested_epochs"]
    assert trial["predicted_bjd_tdb"] == MID + PERIOD and trial["guards"] == _guards()
    assert photometry.call_args.args[0]["flux"] is light_curve.col["PDCSAP_FLUX"]
    assert triage._held_out_decision([result], event) == (None, True)


@pytest.fixture
def archive(tmp_path, monkeypatch):
    state = tmp_path / "state"
    paths = {"root": tmp_path, "handbacks_dirs": [tmp_path / "handbacks"], "peer_plans_dir": None,
             "spoc_db": tmp_path / "spoc.sqlite", "state_dir": state,
             "progress_file": state / "t2_triage_progress.json", "workers_file": state / "live_workers_t2_triage.json",
             "output_dir": state / "reports"}
    paths["spoc_db"].touch()
    capsule = paths["handbacks_dirs"][0] / "cloud-a"
    rows = [(_stage(capsule, tic, loc="inconclusive" if tic in {102, 103} else "passed")[0], "completed", "T2")
            for tic in (101, 102, 103, 104)]
    _handback(capsule, rows)
    catalog = triage._parse_exofop(CSV)
    monkeypatch.setattr(triage, "fetch_exofop_tois", lambda *args, **kwargs: (catalog, {"n_rows": 3}))
    monkeypatch.setattr(triage.spoc_index, "lookup_spoc_lcs", lambda tic, **kwargs: [
        {"sector": 3, "product_id": _product(tic, 3)},
    ])
    paths["state_dir"].mkdir()
    return paths


def _held_out_result(provenance, *, detected=False):
    trial = {"period_days": PERIOD, "state": "inconclusive"}
    if detected:
        trial.update(state="detected", predicted_bjd_tdb=MID + PERIOD, catalog_matches=[], guards=_guards())
    return {**provenance, "independent": {"tested_epochs": [trial], "state": "passed" if detected else "inconclusive"},
            "catalog_recovery": [], "variability": {"state": "passed"},
            "sliding_dips": [{"mid_bjd": MID + PERIOD, **_guards()}] if detected else []}


def _prf_result(name, winner):
    scores = {name: 30, "Gaia DR3 11": 30}
    scores[winner] = 0
    fit = {"best": winner, "chi2": scores}
    return {"state": "passed", "result": {"per_floor": {"0.01": fit, "0.05": fit}},
            "planar_background": {floor: dict(fit, background_only_chi2=40) for floor in ("0.01", "0.05")}}


def test_run_batches_keeps_tic_and_lookalike_slug_receipts_distinct(archive):
    capsule = archive["handbacks_dirs"][0] / "cloud-slug"
    slug, _ = _stage(capsule, None, slug="tic-101")
    _handback(capsule, [(slug, "completed", "T2")])
    options = triage.Options(max_held_out_sectors=0, run_prf=False)

    assert triage.run_batches(**archive, workers=1, options=options) == 1
    batch, = _read(archive["progress_file"])["batches"]
    rows = {row["tic"]: row for row in batch["targets"]}
    dossier = archive["output_dir"] / batch["cycle"]
    assert rows[101]["slug"] != rows[None]["slug"] == slug
    assert _read(dossier / "tic-101/TRIAGE.json")["target"] == rows[101]
    assert _read(dossier / "slug-tic-101/TRIAGE.json")["target"] == rows[None]
    ledger = _read(archive["state_dir"] / "t2_triage_ledger.json")
    assert ledger["targets"]["tic:101"]["target"] == rows[101]
    assert ledger["targets"]["slug:tic-101"]["target"] == rows[None]


def test_run_batches_triages_held_out_sectors_and_prf_then_skips_completed_tics(archive, monkeypatch):
    downloads = []
    prf_tics = []

    def fetch(pid, path, cap):
        path.write_bytes(b"Mock FITS")
        downloads.append(path)
        assert cap == triage.MAX_LC_BYTES
        return {"product_id": pid, "archive": "MAST", "sha256": triage.sha256_file(path)}

    def analyze(path, provenance, target, aliases, stop):
        assert path.is_file() and path.parent.name == f"tic-{target['tic']}"
        assert provenance["sector"] == 3
        assert aliases["candidates"][0]["allowed_periods_days"] == [PERIOD]
        return _held_out_result(provenance, detected=target["tic"] == 101)

    def fit(root, target, event, out, scratch, options, stop):
        prf_tics.append(target["tic"])
        assert not list(scratch.glob("*.fits"))
        winner = "Gaia DR3 11" if target["tic"] == 102 else target["name"]
        return _prf_result(target["name"], winner)

    monkeypatch.setattr(triage, "_fetch_product", fetch)
    monkeypatch.setattr(triage, "analyze_sector", analyze)
    monkeypatch.setattr(triage, "_prf_fit", fit)
    snapshots = []
    write_status = triage.WorkerStatus._write

    def record_status(status):
        write_status(status)
        snapshots.append(_read(status.path))

    monkeypatch.setattr(triage.WorkerStatus, "_write", record_status)
    assert triage.run_batches(**archive, run="regression", workers=2, batch_size=3, max_batches=1) == 1
    assert sorted(prf_tics) == [101, 102, 103]
    assert {path.name for path in downloads} == {_product(tic, 3) for tic in (101, 102, 103)}
    assert len(downloads) == 3 and all(not path.exists() for path in downloads)

    progress = _read(archive["progress_file"])
    assert progress["schema"] == "cygnus.t2_triage_progress/1"
    batch, = progress["batches"]
    cycle = "t2-triage-regression-b01"
    assert batch["cycle"] == cycle and batch["exit_code"] == 0 and batch["elapsed_s"] >= 0
    live_stream._utc(batch["finished_utc"])
    outcomes = {101: ("T3", "promoted_t3"), 102: ("closed", "closed_prf_blend"), 103: ("T2", "t2_held_inconclusive")}
    dispositions = {disposition: 1 for _, disposition in outcomes.values()}
    assert batch["counts"] == {"T3": 1, "closed": 1, "T2": 1, "incomplete": 0}
    assert batch["transitions"] == {"t2_to_t3": 1, "t2_to_closed": 1, "t2_held": 1, "dispositions": dispositions}
    assert batch["inventory_buckets"] == {"T3_PRIORITY_1": 1, "TOP_INCONCLUSIVE": 2, "KNOWN_OR_SECONDARY": 1}
    ledger_file = archive["state_dir"] / "t2_triage_ledger.json"
    ledger = _read(ledger_file)
    assert ledger["schema"] == "cygnus.t2_triage_ledger/1" and ledger["active"] is None
    assert set(ledger["targets"]) == {"tic:101", "tic:102", "tic:103"}
    assert _read(archive["output_dir"] / cycle / "BATCH.json") == batch
    assert [target["tic"] for target in batch["targets"]] == list(outcomes)
    for target in batch["targets"]:
        tier, disposition = outcomes[target["tic"]]
        assert (target["tier"], target["disposition"], target["prior_tier"], target["batch"]) == (tier, disposition, "T2", cycle)
        transition, = target["transitions"]
        live_stream._utc(transition["utc"])
        assert transition == {"batch": cycle, "from_tier": "T2", "to_tier": tier,
                              "disposition": disposition, "utc": transition["utc"]}
        assert live_stream._progress_target(target) == target
        entry = ledger["targets"][f"tic:{target['tic']}"]
        dossier = archive["output_dir"] / cycle / f"tic-{target['tic']}"
        assert entry["target"] == target and entry["result_sha256"] == triage.sha256_file(dossier / "TRIAGE.json")
        assert _read(dossier / "TRIAGE.json")["transitions"] == [transition]
        assert _read(dossier / "sky_record.json")["status"] == "completed"

    events = [snapshot["recent_events"][-1] for snapshot in snapshots[1:-1]]
    stages = ["triage_gate", "held_out", "prf_fit", "dispose", "deliver"]
    for tic in (101, 102, 103):
        assert [row["stage"] for row in events if row["tic"] == tic] == stages
    assert {row["stage"] for row in events} == {*stages, "idle"}
    for row in events:
        live_stream._validate_worker_event(row)
    assert all(row["stage"] == "idle" and row["tic"] is None for row in snapshots[-1]["workers"])

    recovery = archive["handbacks_dirs"][0] / "t1-recovery-v7-b01" / "cloud-b"
    alias, _ = _stage(recovery, 101, slug="toi-890-01")
    _handback(recovery, [(alias, "completed", "T2")], packed="2026-11-28T15:00:00Z")
    assert triage.run_batches(**archive, run="regression", workers=1) == 1
    batches = _read(archive["progress_file"])["batches"]
    assert batches[0] == batch and batches[1]["cycle"] == "t2-triage-regression-b02"
    assert [row["disposition"] for row in batches[1]["targets"]] == ["closed_known_toi"]
    assert set(_read(ledger_file)["targets"]) == {"tic:101", "tic:102", "tic:103", "tic:104"}
    assert len(downloads) == 3
    assert triage.run_batches(**archive, run="regression", workers=1) == 0
    assert _read(archive["progress_file"])["batches"] == batches


@pytest.mark.parametrize("veto", ["ruled_out", "inconsistent_dip", "truncated"])
def test_held_out_repeat_requires_alias_to_survive_other_sectors(veto):
    detection = _held_out_result({"sector": 3}, detected=True)
    other = _held_out_result({"sector": 4})
    if veto == "truncated":
        other["independent"]["truncated_aliases"] = [{"period_days": PERIOD}]
    else:
        other["independent"]["tested_epochs"][0]["state"] = veto
    assert triage._held_out_decision([detection, other], {"duration_h": 2.0}) == (None, False)
    other["catalog_recovery"] = [{"state": "failed"}]
    assert triage._held_out_decision([detection, other], {"duration_h": 2.0}) == ("closed_ephemeris_drift", False)


@pytest.mark.parametrize(("download_fails", "purge"), [(False, True), (True, True), (False, False)])
def test_prf_loader_cleans_its_target_pixel_file(tmp_path, monkeypatch, download_fails, purge):
    monkeypatch.setitem(sys.modules, "numpy", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "cygnus.analysis.prf", SimpleNamespace(fit_deficit=Mock(), source_model=Mock()))
    monkeypatch.setitem(sys.modules, "cygnus.cloud_diagnostics", SimpleNamespace(_prf=Mock()))
    scratch = tmp_path / "scratch" / "tic-101"
    scratch.mkdir(parents=True)
    census = tmp_path / "gaia.csv"
    census.touch()
    product = _product(101, 1)
    pixels_path = scratch / product.replace("_lc.fits", "_tp.fits")
    pixels = {"provenance": {}}

    def fetch(pid, path, cap):
        assert path == pixels_path and path.name == pid and cap == triage.MAX_PRF_BYTES
        path.write_bytes(b"Mock pixel FITS")
        if download_fails:
            raise OSError("interrupted download")
        return {"url": "https://example.test/pixels"}

    def read_pixels(root, path, target, event, provenance):
        assert path.is_file() and root == tmp_path
        assert provenance["id"] == pixels_path.name
        return pixels

    def build(root, stage, out, *, target, tpf_loader, prf_loader):
        assert target["defining_events"] == {"E1": MID}
        value = tpf_loader(target, {"gaia_neighbours": {"source_file": census.name}})
        if download_fails:
            assert value is None
        else:
            assert value == {"provenance": {"url": "https://example.test/pixels"}}
        assert pixels_path.exists() is (not purge)
        return {"built": False, "reason": "No reusable calibration in this fixture"}

    monkeypatch.setattr(triage, "_fetch_product", fetch)
    monkeypatch.setattr(triage.t3_packets, "_tpf_inputs", read_pixels)
    monkeypatch.setattr(triage.t3_packets, "build_prf_packet_from_stage", build)
    report = triage._prf_fit(tmp_path, {"tic": 101, "stage": str(tmp_path)},
                             {"product": product, "label": "E1", "mid_bjd": MID},
                             tmp_path / "report", scratch, triage.Options(purge_scratch=purge), Event())
    assert report["state"] == "not_tested" and report["retryable"] == download_fails
    assert pixels_path.exists() is (not purge)


def test_retryable_held_out_error_is_cleaned_and_retried_on_restart(archive, monkeypatch):
    downloads = []

    def fetch(pid, path, cap):
        path.write_bytes(b"Partial mock FITS")
        downloads.append(path)
        if len(downloads) == 1:
            raise OSError("interrupted download")
        return {"product_id": pid, "archive": "MAST", "sha256": triage.sha256_file(path)}

    monkeypatch.setattr(triage, "_fetch_product", fetch)
    monkeypatch.setattr(triage, "analyze_sector", lambda path, provenance, *args: _held_out_result(provenance, detected=True))
    options = triage.Options(run_prf=False)
    for _ in range(2):
        assert triage.run_batches(**archive, batch_size=1, max_batches=1, workers=1, options=options) == 1
        assert all(not path.exists() for path in downloads)
    first, second = _read(archive["progress_file"])["batches"]
    failed, = first["targets"]
    retried, = second["targets"]
    assert failed["tic"] == retried["tic"] == 101
    assert failed["tier"] == "incomplete" and failed["transitions"] == [] and first["counts"]["incomplete"] == 1
    assert retried["disposition"] == "promoted_t3" and len(retried["transitions"]) == 1
    assert len(downloads) == 2 and downloads[0] != downloads[1]


@pytest.mark.parametrize(("first_listing", "error"), [
    (OSError("calibration download interrupted"), "OSError: calibration download interrupted"),
    ("<html><h1>Maintenance</h1><p>Example: tess20200101-prf-1-1-row0200-col0200.fits</p></html>",
     "OSError: The TESS PRF directory response did not list calibration FITS files."),
])
def test_prf_calibration_listing_failure_leaves_tic_eligible(archive, monkeypatch, first_listing, error):
    monkeypatch.setitem(sys.modules, "numpy", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "cygnus.analysis.prf", SimpleNamespace(fit_deficit=Mock(), source_model=Mock()))
    monkeypatch.setitem(sys.modules, "cygnus.cloud_diagnostics", SimpleNamespace(_prf=Mock()))
    build_inventory = triage.build_inventory
    monkeypatch.setattr(triage, "build_inventory", lambda *args, **kwargs: [
        row for row in build_inventory(*args, **kwargs) if row["tic"] == 102
    ])
    census = archive["root"] / "gaia.csv"
    census.touch()
    monkeypatch.setattr(triage.t3_packets, "_stage_events", lambda *args: (
        [{"label": "E1", "gaia_neighbours": {"source_file": census.name}}], None,
    ))
    monkeypatch.setattr(triage, "_fetch_product", lambda *args: {"url": "https://example.test/pixels"})
    detector = {"sector": 1, "camera": 1, "ccd": 1, "row": 100, "column": 100}
    monkeypatch.setattr(triage.t3_packets, "_tpf_inputs", lambda *args: {"detector": detector, "provenance": {}})
    valid_listing = '<a href="tess20200101-prf-1-1-row0200-col0200.fits">Calibration</a>'
    listings = Mock(side_effect=[first_listing, valid_listing])

    def fetch_index(url, path, **kwargs):
        assert url.endswith("/start_s0001/cam1_ccd1/") and path.name == "index.html"
        path.write_text(listings(), encoding="utf-8")
        return {"http_status": 200, "truncated": False}

    monkeypatch.setattr(netio, "fetch_to_file", fetch_index)
    options = triage.Options(max_held_out_sectors=0)

    ledger = archive["state_dir"] / "t2_triage_ledger.json"
    assert triage.run_batches(**archive, batch_size=1, max_batches=1, workers=1, options=options) == 1
    first, = _read(archive["progress_file"])["batches"]
    assert [(row["tic"], row["tier"]) for row in first["targets"]] == [(102, "incomplete")]
    assert "tic:102" not in _read(ledger)["targets"]
    receipt = _read(archive["output_dir"] / first["cycle"] / "tic-102/TRIAGE.json")
    assert receipt["prf"]["retryable"] is True
    assert receipt["errors"] == [error]

    assert triage.run_batches(**archive, batch_size=1, max_batches=1, workers=1, options=options) == 1
    _, second = _read(archive["progress_file"])["batches"]
    assert [(row["tic"], row["tier"]) for row in second["targets"]] == [(102, "T2")]
    assert _read(ledger)["targets"]["tic:102"]["cycle"] == second["cycle"]
    assert listings.call_count == 2


def _cli_args(archive):
    return ["--handbacks-dir", str(archive["handbacks_dirs"][0]), "--state-dir", str(archive["state_dir"]),
            "--spoc-db", str(archive["spoc_db"]), "--workers", "1", "--max-held-out-sectors", "0", "--no-prf"]


@pytest.mark.parametrize(("flags", "sizes"), [
    (["--once", "--max-batches", "3", "--batch-size", "2"], [2]),
    (["--max-batches", "2", "--batch-size", "1"], [1, 1]),
    (["--max-batches", "0", "--batch-size", "3"], [3, 1]),
])
def test_cli_batch_limits(archive, flags, sizes):
    assert run_t2_triage.main(_cli_args(archive) + flags) == 0
    batches = _read(archive["progress_file"])["batches"]
    assert [len(row["targets"]) for row in batches] == sizes
    assert [row["cycle"] for row in batches] == [f"t2-triage-v7-b{i:02d}" for i in range(1, len(sizes) + 1)]


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
def test_cli_signal_clears_lanes_and_resumes_active_batch(archive, monkeypatch, signum):
    run = triage.run_batches
    previous_handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}

    def signal_after_checkpoint(**kwargs):
        notify = kwargs["notify"]

        def interrupt(message):
            notify(message)
            if message.startswith("Checkpointed"):
                signal.raise_signal(signum)

        return run(**dict(kwargs, notify=interrupt))

    monkeypatch.setattr(triage, "run_batches", signal_after_checkpoint)
    status = triage.WorkerStatus(archive["workers_file"])
    status.update(0, "t2-triage-v7-b01", "held_out", {"name": "TOI-101.01", "slug": "toi-101-01",
                                                    "tic": 101, "ra_deg": 15.0, "dec_deg": -2.0})
    argv = _cli_args(archive) + ["--once", "--batch-size", "2"]
    assert run_t2_triage.main(argv) == 128 + signum
    assert {sig: signal.getsignal(sig) for sig in previous_handlers} == previous_handlers
    worker, = _read(archive["workers_file"])["workers"]
    assert worker["stage"] == "idle"
    assert all(worker[field] is None for field in ("target", "tic", "slug", "ra_deg", "dec_deg"))
    ledger_file = archive["state_dir"] / "t2_triage_ledger.json"
    ledger = _read(ledger_file)
    assert not archive["progress_file"].exists()
    assert ledger["active"]["cycle"] == "t2-triage-v7-b01"
    assert [row["tic"] for row in ledger["active"]["pending"]] == [102]
    checkpoint = ledger["targets"]["tic:101"]

    monkeypatch.setattr(triage, "run_batches", run)
    monkeypatch.setattr(triage, "discover_targets", Mock(side_effect=AssertionError("Should resume active batch")))
    assert run_t2_triage.main(argv) == 0
    batch, = _read(archive["progress_file"])["batches"]
    assert [row["tic"] for row in batch["targets"]] == [101, 102]
    assert batch["cycle"] == "t2-triage-v7-b01"
    ledger = _read(ledger_file)
    assert ledger["active"] is None and ledger["targets"]["tic:101"] == checkpoint
