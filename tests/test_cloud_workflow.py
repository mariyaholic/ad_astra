"""Cloud orchestration contracts; synthetic fixtures are not astronomical evidence."""
from __future__ import annotations

import csv
import importlib.util
import json
import shutil
import sys
import time
from pathlib import Path
from threading import Barrier, Event, Lock

import pytest


def cloud():
    assert importlib.util.find_spec("cygnus.cloud") is not None, "gated cloud controller is missing"
    from cygnus import cloud
    return cloud


def pool(root):
    path = root / "queue.csv"
    rows = [{"name": name, "tic": tic, "rank": i, "ra_deg": 10., "dec_deg": 20.,
             "t0_bjd": 2459000., "period_days": 4., "duration_h": 2., "depth_ppm": 1000.,
             "tmag": 10., "rationale": "synthetic ordering"}
            for i, (name, tic) in enumerate([("TOI-224.01", 224), ("TOI-2.01", 2),
                                            ("TOI-3.01", 3), ("TOI-4.01", 4)], 1)]
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    return path


def config(**changes):
    return {"schema": "cygnus.cloud/1", "queue": "queue.csv", "limit": 2, "max_tier": "T3",
            "budget": {"scratch_mb": 128, "stage_seconds": 60, "run_seconds": 300, "min_free_mb": 1},
            "discriminating_question": "Which source and conditional orbit can explain the synthetic event?",
            **changes}


def refreshed(row):
    from cygnus.ledger import now_utc
    return {**row, "catalogue_query": "synthetic exact-identity query", "catalogue_retrieved_utc": now_utc(),
            "toi_rowupdate": "2026-10-01", "position_source": "synthetic fixture"}


def plan_fixture(tmp_path, refresh=refreshed, **changes):
    module = cloud()
    pool(tmp_path)
    plan = module.make_plan(tmp_path, config(**changes), refresh=refresh)
    return module, plan


def record(cid="toi-2-01", tier="T2"):
    from cygnus.ledger import now_utc
    checks = [{"name": name, "state": "passed", "note": "synthetic fixture", "source": "fixture"}
              for name in ("Period aliases (repeat events)", "Catalogue cross-match",
                           "Event-time comparison vs published ephemerides",
                           "Calibrated false-alarm threshold (sign-flip null)",
                           "Moving objects at screen-event epochs", "Known-signal recovery (positive control)")]
    if tier == "T3":
        checks += [{"name": name, "state": "passed", "note": "synthetic fixture", "source": "fixture"}
                   for name in ("Vetting difference-image localization (E1)", "Blend and dilution census",
                                "Event-epoch null exceedance (k/N)")]
    return {"schema": "cygnus.sky_record/1", "id": cid, "title": "Synthetic cloud fixture",
            "kind": "test", "status": "completed", "outcome": "lead", "evidence": "Unverified lead",
            "date": now_utc()[:10], "summary": "Synthetic software test, not sky evidence",
            "targets": [{"name": "TOI-2.01", "ra_deg": 10., "dec_deg": 20., "frame": "ICRS",
                         "epoch": "J2015.5", "position_source": "synthetic fixture"}],
            "products": [], "checks": checks}


def seed_stage(module, root, plan, cid="toi-2-01", stage="screen", tier="T2", *, checkpoint=True):
    from cygnus.fileio import atomic_write_json, atomic_write_text
    out = module.stage_dir(root, plan, cid, stage)
    out.mkdir(parents=True)
    rec = record(cid, tier)
    rec["targets"][0]["name"] = plan["targets"][cid]["name"]
    rec.update(report=(out / "REPORT.md").relative_to(root).as_posix(),
               search_log=(out / "SEARCH_LOG.md").relative_to(root).as_posix(),
               spec=(out / "SPEC.yaml").relative_to(root).as_posix())
    atomic_write_text(out / "REPORT.md", "Synthetic fixture\n")
    atomic_write_text(out / "SEARCH_LOG.md", "Synthetic fixture\n")
    import yaml
    from cygnus.multi.scaffold import target_from_row
    target = target_from_row(plan["targets"][cid], "synthetic fixture",
                             allow_blind=plan["config"].get("mode") == "blind_transit")
    target.update(frame="ICRS", epoch="J2015.5")
    atomic_write_text(out / "SPEC.yaml", yaml.safe_dump({"schema": "cygnus.campaign/1", "campaign_id": cid,
        "random_seed": 1, "targets": [target], "steps": [], "record": {}}))
    atomic_write_json(out / "sky_record.json", rec)
    atomic_write_json(out / "STAGE.json", {"stage": stage, "complete": True,
                                          "executed": ["native_screen"], "synthetic": True})
    (out / "runner").mkdir()
    atomic_write_json(out / "runner/RUN_SUMMARY.json", {"complete": True})
    if checkpoint:
        module.save_stage(root, plan, cid, stage)
    return out


def test_plan_refreshes_exact_rows_and_accounts_for_every_exclusion(tmp_path):
    module = cloud()
    pool(tmp_path)
    (tmp_path / "campaigns").mkdir()
    (tmp_path / "campaigns/toi-3-01.yaml").touch()
    calls = []

    def refresh(row):
        calls.append(row["name"])
        return refreshed(row)

    plan = module.make_plan(tmp_path, config(), refresh=refresh)
    assert calls == ["TOI-2.01", "TOI-4.01"]
    assert list(plan["targets"]) == ["toi-2-01", "toi-4-01"]
    assert len(plan["selection"]) == 4
    assert "frozen" in plan["selection"][0]["reason"]
    assert plan["targets"]["toi-2-01"]["catalogue_query"] == "synthetic exact-identity query"
    assert module.load_plan(tmp_path, module.plan_path(tmp_path, plan)) == plan


def test_source_lookup_failure_is_recorded_without_stale_fallback(tmp_path):
    module = cloud()
    pool(tmp_path)

    def refresh(row):
        raise RuntimeError("archive unavailable")

    plan = module.make_plan(tmp_path, config(), refresh=refresh)
    assert not plan["targets"]
    assert any(row["state"] == "lookup_failed" for row in plan["selection"])


def test_toi_plan_records_the_refresh_endpoint(tmp_path):
    endpoint = "https://example.invalid/exofop-tess"
    _, plan = plan_fixture(tmp_path, limit=1, refresh=lambda row: {
        **refreshed(row), "catalogue_endpoint": endpoint})
    selected, = [item for item in plan["selection"] if item["state"] == "selected"]
    assert selected["endpoint"] == plan["targets"][selected["id"]]["catalogue_endpoint"] == endpoint


@pytest.mark.parametrize("bulk_fails", [False, True])
def test_default_plan_bulk_refreshes_eligible_tics_with_live_fallback(tmp_path, monkeypatch, bulk_fails):
    from cygnus import targets

    module = cloud()
    pool(tmp_path)
    (tmp_path / "campaigns").mkdir()
    (tmp_path / "campaigns/toi-3-01.yaml").touch()
    calls = []
    timestamps = ["2026-10-17T00:00:01Z", "2026-10-17T00:00:02Z"]

    def fetch(query):
        calls.append(query)
        is_bulk = " IN " in query
        if bulk_fails and is_bulk:
            raise RuntimeError("synthetic bulk outage")
        tics = [2, 4] if is_bulk else [int(query.split(" = ")[-1])]
        return [{"toi": f"{tic}.01", "tid": str(tic), "ra": "11", "dec": "21", "pl_tranmid": "2459001",
                 "pl_orbper": "7.5", "rowupdate": "2026-10-01"} for tic in tics]

    monkeypatch.setattr(targets, "_fetch", fetch)
    monkeypatch.setattr(targets, "now_utc", iter(timestamps).__next__)
    plan = module.make_plan(tmp_path, config(max_source_queries=2))
    assert calls[0].endswith("WHERE tid IN (2, 4)")
    assert len(calls) == (3 if bulk_fails else 1)
    assert list(plan["targets"]) == ["toi-2-01", "toi-4-01"]
    selection = json.loads((module.report_dir(tmp_path, plan) / "SELECTION.json").read_text())["rows"]
    assert selection == plan["selection"]
    assert [row["state"] for row in selection] == ["excluded", "selected", "excluded", "selected"]
    expected_queries = calls[1:] if bulk_fails else calls * 2
    expected_timestamps = timestamps if bulk_fails else timestamps[:1] * 2
    for target, item, query, stamp in zip(plan["targets"].values(), selection[1::2],
                                           expected_queries, expected_timestamps, strict=True):
        if bulk_fails:
            assert query.endswith(f"WHERE tid = {target['tic']}")
        assert item["query"] == target["catalogue_query"] == query
        assert item["request_utc"] == target["catalogue_retrieved_utc"] == stamp
        assert item["endpoint"] == targets.EXO_TAP
        assert target["period_days"] == 7.5


def test_bulk_refresh_deduplicates_valid_integer_tics_and_chunks_queries(monkeypatch):
    from cygnus import targets

    queries = []
    timestamps = ["2026-10-17T00:00:01Z", "2026-10-17T00:00:02Z"]
    monkeypatch.setattr(targets, "now_utc", iter(timestamps).__next__)

    def fetch(query):
        queries.append(query)
        tids = query.rsplit("(", 1)[1].rstrip(")").split(", ")
        return [{"tid": tid, "toi": f"{tid}.01"} for tid in tids] + [{"tid": "invalid"}]

    rows = [{"tic": tic} for tic in [1, "2", "2.0", "1.5", "garbage", False, -3, "3", 4]]
    lookup = targets.bulk_refresh_rows(rows, fetch=fetch, chunk_size=2)
    assert [q.split("WHERE ")[-1] for q in queries] == ["tid IN (1, 2)", "tid IN (3, 4)"]
    assert lookup("WHERE tid = 2") == [{"tid": "2", "toi": "2.01"}]
    assert lookup("WHERE tid = 5") == []
    assert lookup._provenance == {1: (queries[0], timestamps[0]), 2: (queries[0], timestamps[0]),
                                  3: (queries[1], timestamps[1]), 4: (queries[1], timestamps[1])}


def test_plan_rejects_changed_queue_and_lineage(tmp_path):
    module, plan = plan_fixture(tmp_path)
    (tmp_path / "queue.csv").write_text("changed\n")
    with pytest.raises(ValueError, match="queue|source"):
        module.load_plan(tmp_path, module.plan_path(tmp_path, plan))


@pytest.mark.parametrize("mutation", ["record", "extra", "decision"])
def test_completed_stage_is_verified_and_never_trusts_mutable_tier_labels(tmp_path, mutation):
    module, plan = plan_fixture(tmp_path)
    out = seed_stage(module, tmp_path, plan)
    assert module.verify_stage(tmp_path, plan, "toi-2-01", "screen")["earned"] == "T2"
    if mutation == "record":
        (out / "sky_record.json").write_text("{}")
    elif mutation == "extra":
        (out / "unlisted.json").write_text("{}")
    else:
        path = module.checkpoint_path(tmp_path, plan, "toi-2-01", "screen")
        data = json.loads(path.read_text())
        data["decision"]["earned"] = "T4"
        path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="checkpoint|artifact|decision"):
        module.verify_stage(tmp_path, plan, "toi-2-01", "screen")


def test_gate_blocks_t3_for_failed_localization_and_for_failed_positive_control(tmp_path):
    module, plan = plan_fixture(tmp_path)
    rec = record(tier="T3")
    assert module.gate(rec, plan["config"])["tier"] == "T3"
    rec["checks"].append({"name": "Difference-image centroids / blend audit", "state": "failed"})
    assert module.gate(rec, plan["config"])["tier"] == "T2"
    rec = record()
    next(c for c in rec["checks"] if c["name"].startswith("Known-signal"))["state"] = "failed"
    assert module.gate(rec, plan["config"])["escalation"]


@pytest.mark.parametrize(("flagged", "missing", "catalogue", "earned", "next_stage"), [
    ((True, True), False, "passed", "closed", None),
    ((True, True), False, "inconclusive", "closed", None),
    ((True, True), True, "passed", "T2", "T2"),
    ((True, False), False, "passed", "T2", "T2"),
    ((True, False), False, "inconclusive", "T1", None),
])
def test_recovery_board_uses_event_census_coverage(tmp_path, monkeypatch, flagged, missing, catalogue,
                                                   earned, next_stage):
    from types import SimpleNamespace

    import numpy as np

    from cygnus import t1_recovery
    from cygnus.fileio import atomic_write_json
    from cygnus.multi import measure_steps, steps

    module, plan = plan_fixture(tmp_path, max_tier="T2", allow_prior_plans=True)
    cid = "toi-2-01"
    stage = seed_stage(module, tmp_path, plan, cid, checkpoint=False)
    path = stage / "sky_record.json"
    rec = json.loads(path.read_text())
    next(c for c in rec["checks"] if c["name"] == "Catalogue cross-match")["state"] = catalogue
    t = np.linspace(2458000, 2458006, 3001)
    series = dict.fromkeys(("MOM_CENTR1", "MOM_CENTR2", "POS_CORR1", "POS_CORR2", "SAP_BKG"),
                           np.zeros(t.size))
    events = [{"product": str(i), "mid_time_BJD_like": mid, "span_days": 0.1}
              for i, mid in enumerate((2458002, 2458004))]
    quality = np.zeros(t.size, dtype=int)
    for event, flagged_in_event in zip(events, flagged):
        if flagged_in_event:
            quality[np.abs(t - event["mid_time_BJD_like"]) <= 0.015] = 32  # momentum dump
    monkeypatch.setattr(measure_steps, "_persistent_events", lambda ctx: events)
    monkeypatch.setattr(measure_steps, "_engineering", lambda *a: ((t, quality, series), None))
    monkeypatch.setattr(steps, "_lightcurve_products",
                        lambda ctx: {str(i): {"path": str(tmp_path)} for i in range(1 if missing else 2)})
    ctx = SimpleNamespace(outdir=stage, optional_result=lambda *a: True, rel=lambda p: p.name,
                          check=lambda name, state, note: rec["checks"].append(
                              dict(name=name, state=state, note=note, source="synthetic census fixture")))
    measure_steps.step_event_census(ctx, {})
    atomic_write_json(path, rec)
    module.save_stage(tmp_path, plan, cid, "screen")
    row = module._target_board_row(tmp_path, plan, cid)
    assert (row["earned"], row["next_stage"]) == (earned, next_stage)
    if earned == "closed":
        assert row["reason"] == "pointing and quality census flagged every persistent screen event"
        ledger = {"targets": {cid: {"attempts": 0}}}
        summary = t1_recovery.record_batch_outcome(ledger, "recovery-test", [cid],
                                                  [{"slug": cid, "tier": row["earned"]}], [])
        assert summary["recovered"] == 1
        assert ledger["targets"][cid]["final_tier"] == "closed"
    elif earned == "T1":
        assert row["reason"] == "catalogue cross-match not passed"
    else:
        assert row["reason"] == "T1 gates passed and the target qualifies for T2 vetting"


def test_t2_without_a_measured_defining_event_cannot_checkpoint(tmp_path):
    module, plan = plan_fixture(tmp_path)
    out = seed_stage(module, tmp_path, plan)
    target = module.stage_dir(tmp_path, plan, "toi-2-01", "T2")
    import shutil
    shutil.copytree(out, target)
    (target / "STAGE.json").write_text(json.dumps({"stage": "T2", "complete": True, "executed": ["vet"]}))
    with pytest.raises(ValueError, match="T2|defining|vet"):
        module.save_stage(tmp_path, plan, "toi-2-01", "T2")


def test_missing_t3_inputs_are_not_passes_or_a_completed_stage(tmp_path):
    module, plan = plan_fixture(tmp_path)
    result = module.run_diagnostics(tmp_path, record(tier="T3"), {}, ["rv_fit", "prf_source_fit"])
    assert not result["complete"]
    assert all(row["state"] == "not_tested" and not row["ran"] for row in result["tests"].values())


def test_resource_guard_stops_owned_child_and_reports_incomplete(tmp_path):
    module = cloud()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    (scratch / "bulk").write_bytes(b"x" * 20)
    result = module.supervise([sys.executable, "-c", "import time; time.sleep(20)"], tmp_path,
                              tmp_path / "child.log", scratch, timeout_s=5, max_bytes=10, min_free_bytes=0)
    assert result["returncode"] != 0 and result["state"] == "budget_stopped"
    assert "scratch" in result["reason"]


def test_config_rejects_t4_and_nonfinite_budgets():
    module = cloud()
    with pytest.raises(ValueError, match="T3|tier"):
        module.normalize_config(config(max_tier="T4"))
    data = config()
    data["budget"]["stage_seconds"] = float("nan")
    with pytest.raises(ValueError, match="budget"):
        module.normalize_config(data)


def input_packet(root, path, **fields):
    from cygnus.fileio import atomic_write_json, sha256_file
    quality = root / (path.stem + "-quality.json")
    atomic_write_json(quality, {"target": "TOI-2.01", "input_sha256": sha256_file(path), "state": "passed",
                                "checks": [{"name": "Synthetic known-answer validation", "state": "passed",
                                            "source": "explicit synthetic test fixture"}]})
    return {"path": path.relative_to(root).as_posix(), "sha256": sha256_file(path),
            "target": "TOI-2.01", "tic": 2,
            "validation": {"path": quality.name, "sha256": sha256_file(quality)},
            "provenance": {"archive": "synthetic", "product_id": path.name,
                           "url": "https://example.invalid/synthetic", "retrieved_utc": "2026-10-17T00:00:00Z",
                           "method": "explicitly synthetic software validation"}, **fields}


def test_t3_rv_uses_the_defining_event_epoch_and_preserves_conditional_claim(tmp_path):
    import numpy as np
    from cygnus.analysis.rv import rv_template
    module = cloud()
    time = np.linspace(2459000., 2459015., 30)
    velocity = 12. + 1.5 * rv_template(time, 4., 2459001.)
    path = tmp_path / "rv.csv"
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["time_bjd_tdb", "rv_kms", "sigma_kms"])
        writer.writerows(zip(time, velocity, np.full(len(time), .01)))
    entry = input_packet(tmp_path, path, time_standard="BJD_TDB", velocity_unit="km/s", rv_frame="barycentric",
                         periods_days=[4.], event_label="E1", event_bjd=2459001.)
    target = {"name": "TOI-2.01", "tic": 2, "t0_bjd": 2459000., "defining_events": {"E1": 2459001.}}
    result = module.run_diagnostics(tmp_path, record(tier="T3"), {"rv_fit": entry}, ["rv_fit"], target=target)
    assert result["complete"]
    test = result["tests"]["rv_fit"]
    assert test["state"] == "inconclusive" and test["ran"]
    assert test["result"]["fits"][0]["semiamplitude_kms"] == pytest.approx(1.5, abs=.001)
    entry["event_bjd"] = 2459000.
    with pytest.raises(ValueError, match="event"):
        module.run_diagnostics(tmp_path, record(), {"rv_fit": entry}, ["rv_fit"], target=target)


def test_t3_prf_runs_native_model_and_refuses_changed_input(tmp_path):
    import numpy as np
    from cygnus.analysis.prf import source_model
    module = cloud()
    axis = np.exp(-.5 * ((np.arange(117) - 58) / 9.) ** 2)
    prf = np.outer(axis, axis)
    path = tmp_path / "pixels.npz"
    np.savez(path, difference=source_model(prf, (11, 11), 5., 5.), sigma=np.full((11, 11), .01), prf=prf)
    entry = input_packet(tmp_path, path, instrument="TESS", pixel_unit="cutout_pixel", flux_unit="electron/s",
                         positions={"TOI-2.01": [5., 5.], "neighbour": [8., 8.]},
                         shifts=[[0., 0.]], floors=[.01, .03], event_label="E1", event_bjd=2459001.)
    target = {"name": "TOI-2.01", "tic": 2, "defining_events": {"E1": 2459001.}}
    result = module.run_diagnostics(tmp_path, record(), {"prf_source_fit": entry}, ["prf_source_fit"], target=target)
    assert result["complete"] and result["tests"]["prf_source_fit"]["state"] == "inconclusive"
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="checksum"):
        module.run_diagnostics(tmp_path, record(), {"prf_source_fit": entry}, ["prf_source_fit"], target=target)


def test_budget_detects_a_fast_childs_final_write(tmp_path):
    module = cloud()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    result = module.supervise([sys.executable, "-c", "from pathlib import Path; Path('scratch/bulk').write_bytes(b'x'*100)"],
                              tmp_path, tmp_path / "child.log", scratch, timeout_s=10,
                              max_bytes=10, min_free_bytes=0)
    assert result["state"] == "budget_stopped"


@pytest.mark.parametrize(("mode", "tic"), [("toi", 2), ("blind_transit", 2), ("blind_transit", None)])
def test_native_t2_reuses_pinned_light_curve_and_keeps_missing_pixels_inconclusive(tmp_path, monkeypatch, mode, tic):
    import yaml
    from _multi_fixtures import write_spoc, product_entry
    from cygnus.fileio import atomic_write_json, atomic_write_text, sha256_file
    from cygnus.campaign import vet as vet_module
    blind = mode == "blind_transit"
    module, plan = plan_fixture(tmp_path, limit=1, mode=mode, refresh=lambda r: {
        **refreshed(r), "tic": tic, "t0_bjd": None if blind else 2459002., "period_days": None if blind else 20.})
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    out = seed_stage(module, tmp_path, plan)
    module.checkpoint_path(tmp_path, plan, "toi-2-01", "screen").unlink()
    product = "tess-fixture-s0001-s_lc.fits"
    path = tmp_path / "scratch/campaign_toi-2-01" / product
    write_spoc(path, n=1728, cadence_s=600, t_start=0., bjdrefi=2459000,
               dips=[2., 6.], depth=.01, half_width_d=1/24, noise=.0002, sector=1)
    # The test fixture's source metadata uses TIC 2; write that exact identity in the FITS header.
    from astropy.io import fits
    with fits.open(path, mode="update") as hdus:
        hdus[0].header["TICID"] = 2
    target = {"name": "TOI-2.01", "tic": tic, "ra_deg": 10., "dec_deg": 20.,
              "frame": "ICRS", "epoch": "J2015.5", "position_source": "synthetic fixture",
              "duration_h": 2., "t0_bjd": 2459002., "period_days": 20.}
    spec = {"schema": "cygnus.campaign/1", "runner": "cygnus.multi", "campaign_id": "toi-2-01",
            "outputs": out.relative_to(tmp_path).as_posix(), "random_seed": 1, "targets": [target],
            "veto": {"kind": "ephemeris", "period_days": 20., "t0_bjd": 2459002.,
                     "veto_phase": .02, "source": "synthetic fixture"}, "steps": [], "record": {}}
    if blind:
        spec.pop("veto")
        target.pop("t0_bjd")
        target.pop("period_days")
    atomic_write_text(out / "SPEC.yaml", yaml.safe_dump(spec))
    rec = json.loads((out / "sky_record.json").read_text())
    rec["targets"] = [target]
    rec["products"] = [{"id": product, "archive": "MAST", "sha256": sha256_file(path)}]
    if blind:
        from cygnus.multi.measure_steps import CHECK_BLEND, CHECK_IDENT_PM

        rec["checks"].append({"name": CHECK_IDENT_PM, "state": "passed"})
        atomic_write_json(out / "stellar_context.json", {target["name"]: {
            "n_rows": 1, "dilution": {"computed": True, "n_neighbours": 0, "neighbours": []}}})
    atomic_write_json(out / "sky_record.json", rec)
    entry = product_entry(path, target="TOI-2.01", tic=tic, sector=1)
    atomic_write_json(out / "runner/fetch_products.json", {"result": {"products": {product: entry}}})
    atomic_write_json(out / "runner/known_signal_recovery.json", {"result": {"per_product": {product: {
        "epochs": [] if blind else [{"epoch_bjd": 2459002., "state": "recovered"}]}}}})
    atomic_write_json(out / "period_aliases.json", {"candidates": [{"product": product, "event_bjd": 2459006.,
                       "depth_ppm": 10000., "n_allowed": 0 if blind else 1,
                       "allowed_periods_days": [] if blind else [4.]}]})
    module.save_stage(tmp_path, plan, "toi-2-01", "screen")
    source_hash = sha256_file(out / "sky_record.json")
    monkeypatch.setattr(vet_module, "siblings", lambda tic: ([], "synthetic archive boundary"))
    neighbour_tics = []

    def neighbour_lcs(ra, dec, sector, camera, ccd, tic, scratch):
        neighbour_tics.append(tic)
        return []

    monkeypatch.setattr(vet_module, "neighbour_lcs", neighbour_lcs)
    monkeypatch.setattr(vet_module, "tpf_for", lambda *args: (_ for _ in ()).throw(FileNotFoundError("no synthetic pixels")))
    result = module.run_stage(tmp_path, plan, "toi-2-01", "T2")
    assert result["status"] == "completed" and result["run_at"] == "T2"
    assert neighbour_tics == ([] if tic is None else [tic])
    # Only the supervisor commits checkpoints after enforcing the final resource postcondition.
    assert module.verify_stage(tmp_path, plan, "toi-2-01", "T2") is None
    module.save_stage(tmp_path, plan, "toi-2-01", "T2")
    assert sha256_file(out / "sky_record.json") == source_hash
    final = module.stage_dir(tmp_path, plan, "toi-2-01", "T2")
    derived = json.loads((final / "sky_record.json").read_text())
    states = {c["name"]: c["state"] for c in derived["checks"]}
    assert states["Vetting difference-image localization (E1)"] == "inconclusive"
    assert states["Event-epoch null exceedance (k/N)"] != "not_tested"
    if blind:
        assert states[CHECK_BLEND] == "passed"
    assert derived["evidence"] == "Unverified lead"
    assert module.board(tmp_path, plan)["toi-2-01"]["next_stage"] is None
    assert module.verify_stage(tmp_path, plan, "toi-2-01", "T2")["run_at"] == "T2"


def test_t3_metadata_retains_exact_query_and_does_not_clear_identity(tmp_path, monkeypatch):
    from cygnus.multi.archives import base
    module = cloud()

    class Adapter:
        def tap_csv(self, endpoint, query):
            return []

        def discover(self, target, **kwargs):
            self.tap_csv("https://example.invalid/tap", "SELECT synthetic_fixture")
            return []

    adapter = Adapter()
    original_tap = adapter.tap_csv
    monkeypatch.setattr(base, "get", lambda name: adapter)
    target = {"name": "TOI-2.01", "tic": 2, "ra_deg": 10., "dec_deg": 20.}
    result = module.run_diagnostics(tmp_path, record(), {}, ["archive_metadata"], target=target)
    assert result["complete"] and result["tests"]["archive_metadata"]["state"] == "inconclusive"
    assert result["tests"]["archive_metadata"]["queries"][0]["query"] == "SELECT synthetic_fixture"
    assert adapter.tap_csv == original_tap
    assert "tap_csv" not in adapter.__dict__
    again = module.run_diagnostics(tmp_path, record(), {}, ["archive_metadata"], target=target)
    assert len(again["tests"]["archive_metadata"]["queries"]) == 1


def test_finished_targets_resume_without_invoking_a_worker(tmp_path, monkeypatch):
    module, plan = plan_fixture(tmp_path, limit=1, max_tier="T0")
    seed_stage(module, tmp_path, plan)
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    monkeypatch.setattr(module, "supervise", lambda *a, **kw: pytest.fail("verified target was recomputed"))
    assert module.run_plan(tmp_path, plan) == 0
    from cygnus.skyrecord import validate
    rec = json.loads((module.report_dir(tmp_path, plan) / "sky_record.json").read_text())
    assert not validate(rec, tmp_path)


def seed_t2(module, root, plan, cid="toi-2-01", *, checkpoint=True, localization="passed"):
    from cygnus.fileio import atomic_write_json
    out = module.stage_dir(root, plan, cid, "screen")
    if not out.exists():
        seed_stage(module, root, plan, cid)
    target = module.stage_dir(root, plan, cid, "T2")
    shutil.copytree(out, target)
    source = json.loads((out / "sky_record.json").read_text())
    derived = record(cid, tier="T3")
    for check in derived["checks"]:
        if check["name"] == "Vetting difference-image localization (E1)":
            check["state"] = localization
    derived["targets"] = source["targets"]
    derived.update({k: source[k] for k in ("spec", "report", "search_log")})
    atomic_write_json(target / "sky_record.json", derived)
    atomic_write_json(target / "SOURCE_RECORD.json", source)
    atomic_write_json(target / "STAGE.json", {"stage": "T2", "complete": True, "executed": ["vet", "event_null"]})
    atomic_write_json(target / "period_aliases.json", {"candidates": [{"product": "synthetic_lc.fits", "event_bjd": 2459001.}]})
    (target / "vetting").mkdir()
    atomic_write_json(target / "vetting/vetting.json", {"events": [{"label": "E1", "product": "synthetic_lc.fits",
        "fit": {"mid_bjd": 2459001., "duration_h": 2., "depth_ppm": 1000., "depth_err_ppm": 100., "n_in": 12}}]})
    atomic_write_json(target / "event_null.json", {"events": [{"product": "synthetic_lc.fits", "event_bjd": 2459001.,
        "observed": {"state": "measured", "depth_ppm": 1000., "n_event": 12, "coverage": 1.},
        "null": {"n_exceed": 0, "n_covered": 300}}]})
    if checkpoint:
        module.save_stage(root, plan, cid, "T2")
    return target


def test_blind_t3_can_run_with_measured_epochs_and_no_period(tmp_path):
    import yaml

    module, plan = plan_fixture(
        tmp_path, limit=1, mode="blind_transit", t3={"tests": ["independent_sky"]},
        refresh=lambda row: {**refreshed(row), "t0_bjd": None, "period_days": None})
    cid, = plan["targets"]
    seed_t2(module, tmp_path, plan)
    assert module.board(tmp_path, plan)[cid]["next_stage"] == "T3"
    result = module.run_stage(tmp_path, plan, cid, "T3")
    out = module.stage_dir(tmp_path, plan, cid, "T3")
    spec = yaml.safe_load((out / "SPEC.yaml").read_text())
    assert spec["targets"][0]["defining_events"] == {"E1": 2459001.}
    assert spec["targets"][0]["period_days"] is None and spec.get("veto") is None
    diagnostics = json.loads((out / "diagnostics.json").read_text())
    assert diagnostics["period_aliases_days"] == []
    assert diagnostics["tests"]["independent_sky"]["state"] == "not_tested"
    assert result["status"] == "blocked" and module.verify_stage(tmp_path, plan, cid, "T3") is None


def test_parallel_targets_keep_stage_order_scratch_and_verified_checkpoints(tmp_path, monkeypatch):
    from cygnus.colab import verify_manifest
    from cygnus.fileio import atomic_write_json
    from cygnus.ledger import Ledger

    module, plan = plan_fixture(tmp_path)
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    managed = tmp_path / "scratch/cloud" / plan["id"]
    state = module.plan_path(tmp_path, plan).parent
    overlap, guard = Barrier(2), Lock()
    stages = {cid: [] for cid in plan["targets"]}

    def supervise(argv, cwd, log, scratch, *, env, budget_root, **kwargs):
        cid, stage = argv[-2:]
        assert scratch == managed / "targets" / cid
        assert budget_root == managed and env["CYGNUS_SCRATCH"] == str(scratch)
        with guard:
            stages[cid].append(stage)
        scratch.mkdir(parents=True, exist_ok=True)
        (scratch / "owned").write_text(cid)
        if stage == "screen":
            overlap.wait(timeout=5)
            ledger = Ledger(state / "ledger.sqlite")
            try:
                assert ledger.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
                assert ledger.db.execute("PRAGMA synchronous").fetchone()[0] == 1
                assert ledger.db.execute("PRAGMA busy_timeout").fetchone()[0] == 60000
                with ledger.recorded_run(f"cygnus_multi:{cid}:parallel-test"):
                    seed_stage(module, cwd, plan, cid, checkpoint=False)
            finally:
                ledger.close()
        elif stage == "T2":
            assert module.verify_stage(cwd, plan, cid, "screen")
            seed_t2(module, cwd, plan, cid, checkpoint=False)
        else:
            assert module.verify_stage(cwd, plan, cid, "T2")
            out = module.stage_dir(cwd, plan, cid, stage)
            shutil.copytree(module.stage_dir(cwd, plan, cid, "T2"), out)
            atomic_write_json(out / "STAGE.json", {"stage": stage, "complete": True})
            atomic_write_json(out / "diagnostics.json", {"tests": {name: {"ran": True}
                              for name in plan["config"]["t3"]["tests"]}})
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("synthetic stage complete\n")
        return {"state": "ok", "returncode": 0, "reason": None}

    monkeypatch.setattr(module, "supervise", supervise)
    assert module.run_plan(tmp_path, plan, max_workers=2) == 0
    assert all(row == list(module.STAGES) for row in stages.values())
    rows = module.board(tmp_path, plan)
    assert all(row["completed_stages"] == list(module.STAGES) and row["next_stage"] is None for row in rows.values())
    attempts, interrupted = module.read_attempts(state / "ATTEMPTS.jsonl")
    assert len(attempts) == 6 and not interrupted
    out = module.report_dir(tmp_path, plan)
    assert not verify_manifest(out / "MANIFEST.sha256", out)
    monkeypatch.setattr(module, "supervise", lambda *a, **k: pytest.fail("checkpointed target was restarted"))
    assert module.run_plan(tmp_path, plan, max_workers=2) == 0


@pytest.mark.parametrize("failure", ["bulk.fits", "ledger.sqlite", "symlink", "seed"])
def test_parallel_target_failure_preserves_other_checkpoint_and_report(tmp_path, monkeypatch, failure):
    from cygnus import batch, cloud_scout
    from cygnus.colab import verify_manifest

    module, plan = plan_fixture(tmp_path, max_tier="T0")
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    failed, good = plan["targets"]
    out = module.report_dir(tmp_path, plan)
    (out / "REPORT.md").unlink()
    (out / "MANIFEST.sha256").unlink()
    closed = []

    def close_orphans(ledger, cid, note):
        closed.append((cid, note))

    def seed(root, plan, cid, scratch, **kwargs):
        if cid == failed:
            raise OSError("synthetic seed failure")

    def supervise(argv, cwd, log, scratch, **kwargs):
        cid, stage = argv[-2:]
        assert failure != "seed" or cid == good
        folder = seed_stage(module, cwd, plan, cid, checkpoint=False)
        if cid == failed:
            if failure == "symlink":
                (folder / failure).symlink_to(folder / "REPORT.md")
            else:
                (folder / failure).write_bytes(b"forbidden artifact")
            with pytest.raises(ValueError, match="artifact"):
                module._stage_decision(cwd, plan, cid, stage)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("synthetic worker exit\n")
        return {"state": "ok", "returncode": 0, "reason": None}

    if failure == "seed":
        plan["config"]["acquisition"] = {"synthetic": True}
    monkeypatch.setattr(batch, "close_orphan_runs", close_orphans)
    monkeypatch.setattr(cloud_scout, "seed_products", seed)
    monkeypatch.setattr(module, "supervise", supervise)

    assert module.run_plan(tmp_path, plan, max_workers=2) == 1

    assert (failed, "cloud attempt incomplete/failed") in closed
    assert module.verify_stage(tmp_path, plan, failed, "screen") is None
    assert module.verify_stage(tmp_path, plan, good, "screen")
    state = module.plan_path(tmp_path, plan).parent
    attempts, interrupted = module.read_attempts(state / "ATTEMPTS.jsonl")
    assert not interrupted
    assert {row["target"]: row["state"] for row in attempts} == {failed: "failed", good: "ok"}
    failure_row = next(row for row in attempts if row["target"] == failed)
    assert ("synthetic seed failure" if failure == "seed" else "artifact") in failure_row["error"]
    assert "failed" in (out / "REPORT.md").read_text()
    assert not verify_manifest(out / "MANIFEST.sha256", out)


def test_run_finalizes_report_under_writer_lock_after_unexpected_worker_error(tmp_path, monkeypatch):
    from cygnus.batch import LedgerLock
    from cygnus.colab import verify_manifest

    module, plan = plan_fixture(tmp_path, limit=1, max_tier="T0")
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    state = module.plan_path(tmp_path, plan).parent
    lock = LedgerLock(state / "ledger.sqlite")
    report = module.write_report
    finalized = []

    def supervise(*args, **kwargs):
        raise OSError("synthetic supervisor failure")

    def finalize(root, plan):
        assert lock.path.is_file()
        finalized.append(report(root, plan))

    monkeypatch.setattr(module, "supervise", supervise)
    monkeypatch.setattr(module, "write_report", finalize)

    with pytest.raises(OSError, match="synthetic supervisor failure"):
        module.run_plan(tmp_path, plan, max_workers=2)

    [report_path] = finalized
    assert report_path.is_file()
    assert not verify_manifest(report_path.with_name("MANIFEST.sha256"), report_path.parent)
    assert not lock.path.exists()


def test_parallel_watchdog_times_out_while_checkpoint_holds_guard(tmp_path, monkeypatch):
    budget = {**config()["budget"], "stage_seconds": 0.5}
    module, plan = plan_fixture(tmp_path, max_tier="T0", budget=budget)
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    slow, fast = plan["targets"]
    slow_ready, saving, watchdog_done = Event(), Event(), Event()
    save_stage, supervise = module.save_stage, module.supervise

    def busy_checkpoint(root, plan, cid, stage):
        assert cid == fast
        saving.set()
        assert watchdog_done.wait(timeout=2)
        return save_stage(root, plan, cid, stage)

    def worker(argv, cwd, log, scratch, **kwargs):
        cid = argv[-2]
        if cid == fast:
            assert slow_ready.wait(timeout=5)
            seed_stage(module, cwd, plan, cid, checkpoint=False)
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("synthetic completed stage\n")
            return {"state": "ok", "returncode": 0, "reason": None}
        slow_ready.set()
        assert saving.wait(timeout=5)
        try:
            return supervise([sys.executable, "-c", "import time; time.sleep(10)"], cwd, log, scratch, **kwargs)
        finally:
            watchdog_done.set()

    monkeypatch.setattr(module, "save_stage", busy_checkpoint)
    monkeypatch.setattr(module, "supervise", worker)

    assert module.run_plan(tmp_path, plan, max_workers=2) == 1

    rows = module.board(tmp_path, plan)
    timed_out = rows[slow]["last_attempt"]
    assert timed_out["state"] == "budget_stopped" and "wall-clock" in timed_out["reason"]
    assert timed_out["seconds"] <= 1.0
    assert rows[fast]["completed_stages"] == ["screen"]


def test_parallel_worker_scratch_overshoot_spares_worker_within_share(tmp_path, monkeypatch):
    budget = {**config()["budget"], "scratch_mb": 128 / 1024**2}
    module, plan = plan_fixture(tmp_path, max_tier="T0", budget=budget)
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    oversized, good = plan["targets"]
    supervise = module.supervise
    written = Barrier(2)

    def worker(argv, cwd, log, scratch, **kwargs):
        cid = argv[-2]
        scratch.mkdir(parents=True, exist_ok=True)
        (scratch / "bulk").write_bytes(b"x" * (160 if cid == oversized else 20))
        written.wait(timeout=5)
        script = "import time; time.sleep(10)" if cid == oversized else "pass"
        result = supervise([sys.executable, "-c", script], cwd, log, scratch, **kwargs)
        if cid == good and result["state"] == "ok":
            seed_stage(module, cwd, plan, cid, checkpoint=False)
        return result

    monkeypatch.setattr(module, "supervise", worker)

    assert module.run_plan(tmp_path, plan, max_workers=2) == 1

    rows = module.board(tmp_path, plan)
    stopped = rows[oversized]["last_attempt"]
    assert stopped["state"] == "budget_stopped" and "worker scratch byte" in stopped["reason"]
    assert stopped["scratch_bytes_peak"] > 128
    assert rows[good]["completed_stages"] == ["screen"]


def test_worker_within_share_completes_when_peer_frees_scratch_during_sample(tmp_path, monkeypatch):
    module = cloud()
    budget_root = tmp_path / "managed"
    scratch = budget_root / "worker"
    peer_file = budget_root / "peer" / "bulk"
    scratch.mkdir(parents=True)
    peer_file.parent.mkdir()
    (scratch / "bulk").write_bytes(b"x" * 20)
    peer_file.write_bytes(b"x" * 160)
    budget_lock = Lock()
    scan_roots = []
    rglob = Path.rglob

    def release_peer(root, pattern):
        if root.is_relative_to(budget_root):
            assert budget_lock.locked()
            scan_roots.append(root)
        for path in rglob(root, pattern):
            yield path
            if path == peer_file:
                peer_file.unlink()

    monkeypatch.setattr(Path, "rglob", release_peer)
    result = module.supervise([sys.executable, "-c", "pass"], tmp_path, tmp_path / "child.log", scratch,
                              timeout_s=5, max_bytes=128, min_free_bytes=0,
                              budget_root=budget_root, budget_lock=budget_lock, worker_max_bytes=64)

    assert result["state"] == "ok" and result["reason"] is None
    assert result["returncode"] == 0 and result["scratch_bytes_peak"] == 180
    assert not peer_file.exists() and set(scan_roots) == {budget_root}


@pytest.mark.parametrize("wall_clock", [False, True])
def test_parallel_targets_share_run_and_scratch_budgets(tmp_path, monkeypatch, wall_clock):
    budget = {"scratch_mb": 128 / 1024**2, "min_free_mb": 1,
              "stage_seconds": 20, "run_seconds": 1.0 if wall_clock else 20}
    module, plan = plan_fixture(tmp_path, max_tier="T0", budget=budget)
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    verify_resources = module.supervise
    overlap = Barrier(2)

    def supervise(argv, cwd, log, scratch, **kwargs):
        scratch.mkdir(parents=True, exist_ok=True)
        if not wall_clock:
            (scratch / "bulk").write_bytes(b"x" * 70)
        overlap.wait(timeout=5)
        script = "import time; time.sleep(10)" if wall_clock else "pass"
        return verify_resources([sys.executable, "-c", script], cwd, log, scratch, **kwargs)

    monkeypatch.setattr(module, "supervise", supervise)
    started = time.monotonic()
    assert module.run_plan(tmp_path, plan, max_workers=2) == 1
    assert time.monotonic() - started < 5
    rows = module.board(tmp_path, plan)
    assert all(row["completed_stages"] == [] for row in rows.values())
    reason = "wall-clock" if wall_clock else "scratch byte"
    assert all(row["last_attempt"]["state"] == "budget_stopped" and reason in row["last_attempt"]["reason"]
               for row in rows.values())


def test_t3_missing_inputs_retains_t2_checkpoint_and_cannot_be_marked_done(tmp_path):
    module, plan = plan_fixture(tmp_path, limit=1, t3={"tests": ["rv_fit"]})
    seed_t2(module, tmp_path, plan)
    result = module.run_stage(tmp_path, plan, "toi-2-01", "T3")
    assert result["status"] == "blocked"
    assert module.verify_stage(tmp_path, plan, "toi-2-01", "T2")
    assert module.verify_stage(tmp_path, plan, "toi-2-01", "T3") is None
    with pytest.raises(ValueError, match="completed|execution proof"):
        module.save_stage(tmp_path, plan, "toi-2-01", "T3")
    assert module.board(tmp_path, plan)["toi-2-01"]["run_at"] == "T2"


def test_failed_native_artifact_check_blocks_t3_without_rewriting_earned_tier(tmp_path):
    from cygnus.fileio import atomic_write_json
    module, plan = plan_fixture(tmp_path, limit=1)
    target = seed_t2(module, tmp_path, plan)
    rec = json.loads((target / "sky_record.json").read_text())
    report = {"events": [{"label": "E1", "checks": {
        "Background / centroid / pointing": ["failed", "synthetic pointing excursion"],
        "Quality flags and coverage": ["not_tested", "unavailable"],
        "Shape matches reference transit": ["failed", "different shape is not an artifact verdict"]}}]}
    rec = module.retain_vetting_checks(rec, report)
    atomic_write_json(target / "sky_record.json", rec)
    module.save_stage(tmp_path, plan, "toi-2-01", "T2")
    row = module.board(tmp_path, plan)["toi-2-01"]
    assert row["earned"] == "T3" and row["next_stage"] is None
    assert "artifact" in row["reason"]
    assert any(c["state"] == "not_tested" for c in rec["checks"])
    with pytest.raises(ValueError, match="gate|artifact"):
        module.run_stage(tmp_path, plan, "toi-2-01", "T3")
    only_shape = module.retain_vetting_checks(record(tier="T3"), {"events": [{"label": "E1", "checks": {
        "Shape matches reference transit": ["failed", "conditional model mismatch"]}}]})
    assert not module.gate(only_shape, plan["config"])["escalation"]


def test_report_ships_lineage_and_a_complete_verifiable_manifest(tmp_path):
    from cygnus.colab import verify_manifest
    module, plan = plan_fixture(tmp_path, limit=1)
    seed_stage(module, tmp_path, plan)
    module.write_report(tmp_path, plan)
    out = module.report_dir(tmp_path, plan)
    assert json.loads((out / "LINEAGE.json").read_text()) == plan
    assert not verify_manifest(out / "MANIFEST.sha256", out)
    assert (out / "CHECKPOINTS.json").is_file()


def test_checkpoint_rejects_wrong_target_even_when_record_id_is_unchanged(tmp_path):
    module, plan = plan_fixture(tmp_path, limit=1)
    out = seed_stage(module, tmp_path, plan)
    value = json.loads((out / "sky_record.json").read_text())
    value["targets"][0]["name"] = "AnotherSource"
    (out / "sky_record.json").write_text(json.dumps(value))
    with pytest.raises(ValueError, match="identity|source"):
        module.save_stage(tmp_path, plan, "toi-2-01", "screen")


def test_truncated_attempt_log_does_not_hide_verified_checkpoints(tmp_path, monkeypatch):
    module, plan = plan_fixture(tmp_path, limit=1, max_tier="T0")
    seed_stage(module, tmp_path, plan)
    journal = module.plan_path(tmp_path, plan).parent / "ATTEMPTS.jsonl"
    journal.write_text('{"interrupted":')
    assert module.board(tmp_path, plan)["toi-2-01"]["earned"] == "T2"
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    assert module.run_plan(tmp_path, plan) == 0
    assert all(json.loads(line) for line in journal.read_text().splitlines())


def test_t3_worker_completes_a_supported_validated_diagnostic_without_promotion(tmp_path):
    import numpy as np
    from cygnus.analysis.rv import rv_template
    module = cloud()
    path = tmp_path / "rv.csv"
    time = np.linspace(2459000., 2459015., 30)
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["time_bjd_tdb", "rv_kms", "sigma_kms"])
        writer.writerows(zip(time, 12. + 1.5 * rv_template(time, 4., 2459001.), np.full(len(time), .01)))
    entry = input_packet(tmp_path, path, time_standard="BJD_TDB", velocity_unit="km/s", rv_frame="barycentric",
                         periods_days=[4.], event_label="E1", event_bjd=2459001.)
    _, plan = plan_fixture(tmp_path, limit=1, t3={"tests": ["rv_fit"], "inputs": {"toi-2-01": {"rv_fit": entry}}})
    seed_t2(module, tmp_path, plan)
    result = module.run_stage(tmp_path, plan, "toi-2-01", "T3")
    assert result["status"] == "completed" and result["evidence"] == "Unverified lead"
    assert module.verify_stage(tmp_path, plan, "toi-2-01", "T3") is None
    module.save_stage(tmp_path, plan, "toi-2-01", "T3")
    assert module.board(tmp_path, plan)["toi-2-01"]["next_stage"] is None
    module.write_report(tmp_path, plan)
    out = module.stage_dir(tmp_path, plan, "toi-2-01", "T3")
    data = json.loads((out / "diagnostics.json").read_text())
    assert data["tests"]["rv_fit"]["result"]["fits"][0]["semiamplitude_kms"] == pytest.approx(1.5, abs=.001)
    assert json.loads((out / "sky_record.json").read_text())["evidence"] == "Unverified lead"


@pytest.mark.parametrize("promote_evidence", [False, True])
def test_screen_uses_fresh_source_period_and_native_runner_interface(tmp_path, monkeypatch, promote_evidence):
    from cygnus.multi import runner, scaffold
    from cygnus.fileio import atomic_write_json
    module, plan = plan_fixture(tmp_path, limit=1, max_tier="T0", refresh=lambda row: {
        **refreshed(row), "period_days": 7.5})
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    calls = []

    def native_run(path, *, ledger, root):
        spec = runner.load_spec(path)
        calls.append(spec)
        assert spec["veto"]["kind"] == "ephemeris" and spec["veto"]["period_days"] == 7.5
        ctx = runner.Context(spec, ledger, root)
        ctx.check("Known-signal recovery (positive control)", "passed", "synthetic interface fixture")
        runner.write_record(ctx, True)
        if promote_evidence:
            path = ctx.outdir / "sky_record.json"
            rec = json.loads(path.read_text())
            atomic_write_json(path, {**rec, "outcome": "lead", "evidence": "Vetted candidate"})
        (ctx.outdir / "runner").mkdir()
        atomic_write_json(ctx.outdir / "runner/RUN_SUMMARY.json", {"complete": True})
        return {"complete": True}

    def report(spec, root):
        # Scientific runner behaviour is covered by native tests; this checks the cloud boundary.
        return []

    monkeypatch.setattr(runner, "run", native_run)
    monkeypatch.setattr(scaffold, "draft_report", report)
    if promote_evidence:
        with pytest.raises(ValueError, match="evidence exceeds the Unverified lead cap"):
            module.run_stage(tmp_path, plan, "toi-2-01", "screen")
        assert not (module.stage_dir(tmp_path, plan, "toi-2-01", "screen") / "STAGE.json").exists()
        return
    result = module.run_stage(tmp_path, plan, "toi-2-01", "screen")
    assert result["status"] == "completed" and len(calls) == 1
    module.save_stage(tmp_path, plan, "toi-2-01", "screen")
    assert module.board(tmp_path, plan)["toi-2-01"]["next_stage"] is None


@pytest.mark.parametrize("tic", ["123.0", "123.5", None])
def test_blind_scaffold_preserves_coordinates_and_optional_identity(tic):
    import yaml

    from cygnus.multi.scaffold import spec_for, target_from_row

    row = {"name": "Gaia: 123", "ra_deg": "10.5", "dec_deg": "-20", "tic": tic,
           "gaia_dr3_id": "1234567890123456789", "kic": "123", "epic": "456",
           "gmag": "12.1", "tmag": 11.4, "epoch": "J2016.0", "position_source": "Gaia DR3",
           "catalogue_query": {"selection": "synthetic"}, "catalogue_endpoint": "https://example.invalid/catalogue",
           "catalogue_retrieved_utc": "2026-11-25T00:00:00Z"}
    with pytest.raises(SystemExit, match="no t0_bjd"):
        target_from_row(row, "fixture")
    for invalid in ({"name": " "}, {"ra_deg": "inf"}, {"dec_deg": float("nan")}):
        with pytest.raises(ValueError, match="name and finite coordinates"):
            target_from_row({**row, **invalid}, "fixture", allow_blind=True)
    target = target_from_row(row, "fixture", allow_blind=True)
    assert target["tic"] == (123 if tic == "123.0" else None)
    assert target["t0_bjd"] is target["period_days"] is None
    spec = yaml.safe_load(spec_for(target, parent=None, origin="fixture", seed=1))
    assert spec["domain"] == "worlds.planetary.blind_transit" and spec.get("veto") is None
    assert "unverified lead" in spec["objective"] and "no orbital period" in spec["objective"]
    saved, = spec["targets"]
    assert saved["ra_deg"] == 10.5 and saved["dec_deg"] == -20
    assert ("tic" in saved) == (target["tic"] is not None)
    for key in ("gaia_dr3_id", "kic", "epic", "tmag", "gmag", "epoch", "position_source",
                "catalogue_query", "catalogue_endpoint", "catalogue_retrieved_utc"):
        assert saved[key] == target[key]


@pytest.mark.parametrize(("changes", "error"), [
    ({"ra_deg": True}, "finite coordinates"), ({"dec_deg": False}, "finite coordinates"),
    ({"ra_deg": -0.01}, "coordinate ranges"), ({"ra_deg": 360}, "coordinate ranges"),
    ({"dec_deg": -90.01}, "coordinate ranges"), ({"dec_deg": 90.01}, "coordinate ranges"),
    ({"name": "Lead\n"}, "one line"), ({"name": "Lead\r"}, "one line"),
    ({"name": "Lead\u2028One"}, "one line"), ({"name": "Lead\u2028"}, "one line"),
])
def test_blind_scaffold_rejects_invalid_coordinates_and_names(changes, error):
    from cygnus.multi.scaffold import target_from_row

    row = {"name": "Lead", "ra_deg": 10, "dec_deg": 20, **changes}
    with pytest.raises(ValueError, match=error):
        target_from_row(row, "fixture", allow_blind=True)


@pytest.mark.parametrize("dec", [-90, 90])
def test_blind_scaffold_accepts_coordinate_boundaries_and_drops_boolean_measurements(dec):
    from cygnus.multi.scaffold import target_from_row

    row = {"name": "Lead", "ra_deg": 0, "dec_deg": dec, "t0_bjd": True, "period_days": False}
    target = target_from_row(row, "fixture", allow_blind=True)
    assert (target["ra_deg"], target["dec_deg"]) == (0, dec)
    assert target["t0_bjd"] is target["period_days"] is None


@pytest.mark.parametrize("source", ["csv", "receipt", "receipt_and_queue"])
def test_blind_plan_and_screen_checkpoint(tmp_path, monkeypatch, source):
    from cygnus import cloud_scout
    from cygnus.fileio import atomic_write_json, sha256_file
    from cygnus.ledger import now_utc
    from cygnus.multi import runner

    module = cloud()
    monkeypatch.setenv("CYGNUS_SCRATCH", str(tmp_path / "scratch"))
    row = {"name": "Gaia DR3 123", "ra_deg": 10.5, "dec_deg": -20., "position_source": "Gaia DR3",
           "epoch": "J2016.0", "source": "gaia"}
    recipe = config(mode="blind_transit", max_tier="T0", queue=None)
    queue = tmp_path / "queue.csv"
    if source != "receipt":
        with queue.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=row)
            writer.writeheader()
            writer.writerow(row)
        recipe["queue"] = queue.name
    receipt = tmp_path / "ACQUISITION.json"
    product = "synthetic-s0001-s_lc.fits"
    stamp = now_utc()
    query = "synthetic MAST selection"
    if source != "csv":
        eligible = {"product": {"target": row, "ref": {"archive": "mast", "product_id": product,
                    "url": "https://example.invalid/lc", "format": "spoc_lc"},
                    "queries": [{"endpoint": "https://example.invalid/mast", "query": query}]},
                    "retrieved_utc": stamp, "eligible": True, "sha256": "a" * 64, "bytes": 15}
        atomic_write_json(receipt, {"products": [
            {**eligible, "route": "blind_transit"}, {**eligible, "route": "transit"},
            {**eligible, "route": "time_series_review"}]})
        recipe["acquisition"] = {"path": receipt.name, "sha256": sha256_file(receipt)}

        def verify_acquisition(root, path):
            assert root == tmp_path and path == receipt
            return json.loads(path.read_text())

        monkeypatch.setattr(cloud_scout, "verified_acquisition", verify_acquisition)
    else:
        # Neither a missing stamp nor a naive timestamp can enter a plan.
        for bad_refresh in (None, lambda row: {"catalogue_retrieved_utc": "2026-11-25T00:00:00"}):
            bad = module.make_plan(tmp_path, recipe, refresh=bad_refresh)
            assert not bad["targets"] and bad["selection"][0]["state"] == "lookup_failed"
    refresh = (lambda row: {"catalogue_retrieved_utc": stamp, "catalogue_query": query}) if source == "csv" else None
    plan = module.make_plan(tmp_path, recipe, refresh=refresh)
    cid, = plan["targets"]
    assert plan["targets"][cid]["t0_bjd"] is None
    assert plan["selection"][0]["query"] == query and plan["selection"][0]["request_utc"] == stamp
    source_file = receipt if source == "receipt" else queue
    assert plan["queue_sha256"] == sha256_file(source_file)
    plan_file = module.plan_path(tmp_path, plan)
    assert module.load_plan(tmp_path, plan_file) == plan

    def native_run(path, *, ledger, root):
        spec = runner.load_spec(path)
        assert spec.get("veto") is None
        assert spec["targets"][0]["name"] == row["name"] and "tic" not in spec["targets"][0]
        if source == "csv":
            assert "from_targets" in spec["steps"][0]["fetch_products"]
        else:
            assert "from_targets" not in spec["steps"][0]["fetch_products"]
            assert all(p["expected_sha256"] == "a" * 64 for p in spec["input"]["products"])
            assert all(p["product_id"] == product for p in spec["input"]["products"])
        ctx = runner.Context(spec, ledger, root)
        runner.write_record(ctx, True)
        atomic_write_json(ctx.outdir / "runner/RUN_SUMMARY.json", {"complete": True})
        event = {"mid_time_BJD_like": 2459006., "persistent": True, "deepest_median_residual": -.001,
                 "max_cadences": 20, "flux_types": ["SAP", "PDCSAP"], "baselines_days": [1., 2.]}
        atomic_write_json(ctx.outdir / "runner/residual_screen.json", {"result": {"per_product": {
            product: {"distinct_events_outside_veto": [event], "entries_outside_veto": 1, "entries": 1,
                      "rows": 1000, "usable": 900, "k_mad": 5.0}}}})

    monkeypatch.setattr(runner, "run", native_run)
    result = module.run_stage(tmp_path, plan, cid, "screen")
    assert result["status"] == "completed" and result["evidence"] == "Unverified lead"
    assert module.save_stage(tmp_path, plan, cid, "screen") == result
    assert module.verify_stage(tmp_path, plan, cid, "screen") == result
    out = module.stage_dir(tmp_path, plan, cid, "screen")
    assert "The blind screen found" in (out / "REPORT.md").read_text()
    events = json.loads((out / "period_aliases.json").read_text())
    assert events["reference_epoch_bjd"] is None
    assert events["candidates"][0]["allowed_periods_days"] == []
    assert module.board(tmp_path, plan)[cid]["next_stage"] is None
    source_file.write_text("changed")
    with pytest.raises(ValueError, match="source queue changed|acquisition manifest changed"):
        module.load_plan(tmp_path, plan_file)


def test_cloud_normalizes_blind_recipe_and_rejects_invalid_modes():
    import yaml

    module = cloud()
    recipe = yaml.safe_load((module.CODE_ROOT / "cloud/blind_transit.yaml").read_text())
    normalized = module.normalize_config(recipe)
    assert normalized["mode"] == "blind_transit" and normalized["limit"] == 3
    assert normalized["t3"] == recipe["t3"]
    assert normalized["budget"] == recipe["budget"]
    assert module.normalize_config(config())["mode"] == "toi"
    with pytest.raises(ValueError, match="toi mode requires a queue"):
        module.normalize_config(config(queue=None))
    for invalid in ("NSS", "", None):
        with pytest.raises(ValueError, match="cloud mode"):
            module.normalize_config(config(mode=invalid))


@pytest.mark.parametrize("acquisition", [None, {"path": "ACQUISITION.json", "sha256": "a" * 64}])
def test_nss_config_rejects_acquisition(acquisition):
    with pytest.raises(ValueError, match="nss_companion mode does not support acquisition"):
        cloud().normalize_config(config(mode="nss_companion", max_tier="T0", acquisition=acquisition))


@pytest.mark.parametrize(("source", "name", "expected_cid"), [
    ("csv", "Gaia DR3 900", "gaia-dr3-900"),
    ("csv", "Lead 1", "lead-1"),
    ("live", "Gaia DR3 900", "gaia-dr3-900"),
])
def test_nss_plan_and_screen_dispatch(tmp_path, monkeypatch, source, name, expected_cid):
    from types import SimpleNamespace

    import cygnus
    from cygnus.fileio import atomic_write_json, sha256_file
    from cygnus.ledger import now_utc

    module = cloud()
    calls = []
    row = {"name": "Gaia DR3 900", "gaia_dr3_id": "900", "ra_deg": 10., "dec_deg": 20.,
           "epoch": "J2016.0", "position_source": "Gaia DR3", "catalogue_retrieved_utc": now_utc(),
           "catalogue_query": "synthetic NSS query", "catalogue_endpoint": "https://example.invalid/nss"}
    queue = tmp_path / "queue.csv"
    if source == "csv":
        queue.write_text(f"name,gaia_dr3_id\n{name},900\n")
    selected = {**row, "name": name}
    recipe = config(mode="nss_companion", max_tier="T0", limit=1, queue=queue.name if queue.is_file() else None,
                    nss={"solution_types": ["SB1"], "top": 5})

    def fetch(options):
        calls.append("discover")
        assert options == recipe["nss"]
        return [row, {**row, "name": "Gaia DR3 100", "gaia_dr3_id": "100"}]

    def refresh(queued):
        calls.append("refresh")
        assert queued["gaia_dr3_id"] == row["gaia_dr3_id"]
        return row

    def validate(candidate):
        calls.append("validate")
        assert candidate == selected

    def screen(root, out, current, resolved_config, *, ledger, cid=None):
        calls.append("screen")
        assert current == selected and resolved_config["nss"] == recipe["nss"] and ledger is not None
        assert cid == expected_cid
        rec = record(cid)
        rec["targets"][0].update(name=name, gaia_dr3_id=row["gaia_dr3_id"],
                                 epoch=row["epoch"], position_source=row["position_source"])
        report = out / "REPORT.md"
        report.write_text("Synthetic NSS screen\n")
        rec["report"] = report.relative_to(root).as_posix()
        atomic_write_json(out / "sky_record.json", rec)
        atomic_write_json(out / "SOURCE_ROW.json", current)
        (out / "SPEC.yaml").write_text(
            f"schema: cygnus.campaign/1\ncampaign_id: {cid}\ntargets:\n"
            f"  - name: {name!r}\n    gaia_dr3_id: {row['gaia_dr3_id']!r}\n"
            f"    ra_deg: {row['ra_deg']}\n    dec_deg: {row['dec_deg']}\n"
        )
        atomic_write_json(out / "runner/RUN_SUMMARY.json", {"complete": True})

    monkeypatch.setattr(cygnus, "nss_cloud", SimpleNamespace(
        fetch_nss_candidates=fetch, refresh_nss_target=refresh, validate_nss_target_row=validate,
        run_nss_screen=screen), raising=False)
    plan = module.make_plan(tmp_path, recipe)
    cid, = plan["targets"]
    assert cid == expected_cid and plan["targets"][cid] == selected
    assert plan["queue_sha256"] == (sha256_file(queue) if source == "csv" else None)
    assert module.load_plan(tmp_path, module.plan_path(tmp_path, plan)) == plan
    assert calls == ["refresh" if source == "csv" else "discover", "validate"]
    result = module.run_stage(tmp_path, plan, cid, "screen")
    assert calls[-3:] == ["validate", "screen", "validate"]
    assert module.save_stage(tmp_path, plan, cid, "screen") == result
    assert module.verify_stage(tmp_path, plan, cid, "screen") == result
    assert module.board(tmp_path, plan)[cid]["next_stage"] is None
    out = module.stage_dir(tmp_path, plan, cid, "screen")
    saved_spec = (out / "SPEC.yaml").read_text()
    (out / "SPEC.yaml").write_text(saved_spec.replace("'900'", "'1234567'"))
    with pytest.raises(ValueError, match="checkpoint target/source identity differs"):
        module.save_stage(tmp_path, plan, cid, "screen")
    (out / "SPEC.yaml").write_text(saved_spec)
    saved_rec = json.loads((out / "sky_record.json").read_text())
    bad_rec = {**saved_rec, "targets": [{**saved_rec["targets"][0], "gaia_dr3_id": "1234567"}]}
    atomic_write_json(out / "sky_record.json", bad_rec)
    with pytest.raises(ValueError, match="checkpoint target/source identity differs"):
        module.save_stage(tmp_path, plan, cid, "screen")
    atomic_write_json(out / "sky_record.json", saved_rec)
    saved_src = json.loads((out / "SOURCE_ROW.json").read_text())
    atomic_write_json(out / "SOURCE_ROW.json", {**saved_src, "ra_deg": 99.0})
    with pytest.raises(ValueError, match="checkpoint source row identity differs"):
        module.save_stage(tmp_path, plan, cid, "screen")
    atomic_write_json(out / "SOURCE_ROW.json", saved_src)
    atomic_write_json(out / "STAGE.json", {"stage": "screen", "complete": True, "executed": ["native_screen"]})
    with pytest.raises(ValueError, match="screen checkpoint is incomplete"):
        module.save_stage(tmp_path, plan, cid, "screen")


def test_t3_config_keeps_existing_defaults_and_accepts_explicit_options():
    module = cloud()
    old = module.normalize_config(config())
    assert old["t3"] == {"tests": ["archive_metadata", "rv_fit", "prf_source_fit"], "archives": ["koa"], "inputs": {}}
    assert "t3_prf_resolution" not in old
    new = module.normalize_config(config(t3={"tests": ["independent_sky"], "auto_build": True},
                                         t3_prf_resolution=True))
    assert new["t3"]["auto_build"] and new["t3_prf_resolution"]
    for extra in ({"t3": {"auto_build": "True"}}, {"t3_prf_resolution": 1}):
        with pytest.raises(ValueError, match="booleans"):
            module.normalize_config(config(**extra))

    rec = record(tier="T3")
    for check in rec["checks"]:
        if check["name"] == "Vetting difference-image localization (E1)":
            check["state"] = "inconclusive"
    assert module.gate(rec, old)["tier"] == "T2"
    assert module.gate(rec, new)["tier"] == "T3"


@pytest.mark.parametrize("tests", [["prf_source_fit"], ["rv_fit"], ["prf_source_fit", "independent_sky"]])
def test_t3_stage_limits_inconclusive_localization_to_prf(tmp_path, monkeypatch, tests):
    module, plan = plan_fixture(tmp_path, limit=1, t3={"tests": tests}, t3_prf_resolution=True)
    cid = "toi-2-01"
    seed_t2(module, tmp_path, plan, localization="inconclusive")
    assert module.board(tmp_path, plan)[cid]["next_stage"] == "T3"

    def run_prf(root, record, inputs, requested, **kwargs):
        assert requested == ["prf_source_fit"]
        return {"complete": True, "tests": {"prf_source_fit": {
            "ran": True, "state": "inconclusive", "note": "Synthetic PRF diagnostic completed."}}}

    monkeypatch.setattr(module, "run_diagnostics", run_prf)
    if tests == ["prf_source_fit"]:
        result = module.run_stage(tmp_path, plan, cid, "T3")
        assert result["status"] == "completed" and result["decision"]["localization"] == "inconclusive"
        assert module.save_stage(tmp_path, plan, cid, "T3") == result
        assert module.verify_stage(tmp_path, plan, cid, "T3") == result
    else:
        with pytest.raises(ValueError, match="^scoped T3 permits PRF resolution only until localization passes$"):
            module.run_stage(tmp_path, plan, cid, "T3")


@pytest.mark.parametrize("operation", ["save_stage", "verify_stage", "_stage_decision", "handback"])
def test_t3_checkpoint_rejects_rv_with_inconclusive_upstream_localization(tmp_path, operation):
    from cygnus import handback
    from cygnus.fileio import atomic_write_json, sha256_file
    from test_handback import no_git, remanifest

    module, plan = plan_fixture(tmp_path, limit=1, t3={"tests": ["rv_fit"]}, t3_prf_resolution=True)
    cid = "toi-2-01"
    t2_dir = seed_t2(module, tmp_path, plan, localization="inconclusive", checkpoint=operation != "handback")
    if operation == "handback":
        screen_dir = module.stage_dir(tmp_path, plan, cid, "screen")
        atomic_write_json(screen_dir / "SOURCE_ROW.json", plan["targets"][cid])
        module.save_stage(tmp_path, plan, cid, "screen")
        (t2_dir / "SOURCE_SPEC.yaml").write_text((screen_dir / "SPEC.yaml").read_text())
        atomic_write_json(t2_dir / "runner/fetch_products.json", {"products": []})
        atomic_write_json(t2_dir / "FOLLOWUP_PRODUCTS.json", {"products": []})
        module.save_stage(tmp_path, plan, cid, "T2")
    upstream = module.verify_stage(tmp_path, plan, cid, "T2")
    assert upstream["earned"] == "T3" and upstream["decision"]["localization"] == "inconclusive"
    out = seed_stage(module, tmp_path, plan, cid, "T3", tier="T3", checkpoint=False)
    if operation == "_stage_decision":
        rec = json.loads((out / "sky_record.json").read_text())
        for check in rec["checks"]:
            if check["name"] == "Vetting difference-image localization (E1)":
                check["state"] = "inconclusive"
        atomic_write_json(out / "sky_record.json", rec)
    atomic_write_json(out / "STAGE.json", {"stage": "T3", "complete": True, "executed": ["rv_fit"]})
    atomic_write_json(out / "diagnostics.json", {"tests": {"rv_fit": {"ran": True, "state": "inconclusive"}}})
    atomic_write_json(out / "INPUTS.json", {"rv_fit": {}})
    (out / "SOURCE_RECORD.json").write_text((t2_dir / "sky_record.json").read_text())
    checkpoint = module.checkpoint_path(tmp_path, plan, cid, "T3")
    if operation == "handback":
        module.write_report(tmp_path, plan)
        handback.pack(module.report_dir(tmp_path, plan), environment="local", code_check=no_git)
    if operation in ("verify_stage", "handback"):
        rec = json.loads((out / "sky_record.json").read_text())
        decision = {"earned": "T3", "run_at": "T3", "decision": module.gate(rec, plan["config"]),
                    "evidence": rec["evidence"], "status": "completed"}
        atomic_write_json(checkpoint, {"lineage_sha256": module.digest(plan), "artifacts": module._stage_files(out),
                                       "decision": decision, "decision_sha256": module.digest(decision),
                                       "upstream_sha256": sha256_file(module.checkpoint_path(tmp_path, plan, cid, "T2"))})
    if operation == "handback":
        capsule = module.report_dir(tmp_path, plan)
        receipts = json.loads((capsule / "CHECKPOINTS.json").read_text())
        receipts[f"{cid}.T3"] = json.loads(checkpoint.read_text())
        atomic_write_json(capsule / "CHECKPOINTS.json", receipts)
        remanifest(module, plan, tmp_path)
        found = handback.verify(capsule, code_check=no_git)
        assert not found["ok"]
        assert any("scoped T3 permits PRF resolution only until localization passes" in p for p in found["problems"])
        return
    with pytest.raises(ValueError, match="scoped T3 permits PRF resolution only until localization passes"):
        getattr(module, operation)(tmp_path, plan, cid, "T3")
    assert checkpoint.exists() == (operation == "verify_stage")


def test_t3_stage_builds_rv_and_records_independent_epoch_without_promotion(tmp_path, monkeypatch):
    import numpy as np

    from cygnus import t3_packets
    from cygnus.analysis.rv import rv_template
    from cygnus.fileio import atomic_write_json

    module, plan = plan_fixture(tmp_path, limit=1, t3={"tests": ["rv_fit", "independent_sky"], "auto_build": True},
                                t3_prf_resolution=True)
    stage = seed_t2(module, tmp_path, plan, checkpoint=False)
    atomic_write_json(stage / "period_aliases.json", {"candidates": [
        {"product": "synthetic_lc.fits", "event_bjd": 2459001., "allowed_periods_days": [4.]}]})
    source = json.loads((stage / "sky_record.json").read_text())
    source["products"] = [{"id": "tess2000000000000-s0001-0000000000000002-0000-s_lc.fits", "archive": "MAST"}]
    check_name = "Dated follow-up T3 independent_sky"
    source["checks"].append({"name": check_name, "state": "inconclusive",
                             "note": "Earlier synthetic check.", "source": "fixture"})
    atomic_write_json(stage / "sky_record.json", source)
    module.save_stage(tmp_path, plan, "toi-2-01", "T2")

    epochs = np.linspace(2459000., 2459015., 30)
    rows = list(zip(epochs, 12. + 1.5 * rv_template(epochs, 4., 2459001.), np.full(len(epochs), .01)))
    dataset = {**t3_packets.RV_CONVENTIONS, "rows": rows, "provenance": {
        "archive": "Synthetic archive", "product_id": "rv fixture", "url": "https://example.invalid/rv",
        "retrieved_utc": "2026-10-17T00:00:00Z", "method": "Synthetic offline verification series."}}
    monkeypatch.setattr(t3_packets, "discover_archival_rvs", lambda target, **kwargs: [dataset])

    actual_check = t3_packets.check_independent_sky

    def check(target, **kwargs):
        assert kwargs["defining_events"][0]["fit"]["mid_bjd"] == 2459001.
        assert kwargs["period_aliases"]["candidates"][0]["allowed_periods_days"] == [4.]
        assert "synthetic_lc.fits" in kwargs["discovery_products"]
        offset = np.arange(-.25, .251, .005)
        flux = 1. + 1e-5 * np.sin(np.arange(len(offset))) - .001 * (np.abs(offset) <= 1 / 24)
        return actual_check(target, **kwargs, adapters={"fixture": lambda *a, **k: [
            {"product_id": "independent.fits", "instrument": "TESS", "sector": 2,
             "time_bjd_tdb": 2459005. + offset, "flux": flux}]})

    monkeypatch.setattr(t3_packets, "check_independent_sky", check)
    result = module.run_stage(tmp_path, plan, "toi-2-01", "T3")
    assert result["evidence"] == source["evidence"] and result["status"] == "completed"
    assert result["decision"]["localization"] == "passed"
    module.save_stage(tmp_path, plan, "toi-2-01", "T3")
    assert module.verify_stage(tmp_path, plan, "toi-2-01", "T3") == result
    out = module.stage_dir(tmp_path, plan, "toi-2-01", "T3")
    verdict = json.loads((out / "T3_VERDICT.json").read_text())
    assert verdict["verdict"] == "ready_for_human_review" and verdict["independent_sky_passed"]
    assert verdict["evidence_unchanged"] and not verdict["automated_promotion"]
    dossier = (out / "T3_DOSSIER.md").read_text()
    assert "CYGNUS CANDIDATE DOSSIER" in dossier and "independent.fits" in dossier
    assert "1000.0 ± 100.0 ppm" in dossier and "Unverified lead" in dossier
    rec = json.loads((out / "sky_record.json").read_text())
    checks = {check["name"]: check["state"] for check in rec["checks"]}
    assert checks["Independent-epoch confirmation (T3)"] == "passed"
    updated, = [check for check in rec["checks"] if check["name"] == check_name]
    assert updated["state"] == "passed" and updated["source"] == "diagnostics.json"
    inputs = json.loads((out / "INPUTS.json").read_text())
    assert (tmp_path / inputs["rv_fit"]["path"]).is_file()


def test_run_plan_shares_ratelimit_dir_and_spoc_db_across_parallel_children(tmp_path, monkeypatch):
    parent_scratch = tmp_path / "parent_scratch"
    spoc_db = parent_scratch / "indexes" / "spoc_lc.sqlite"
    spoc_db.parent.mkdir(parents=True)
    spoc_db.write_bytes(b"placeholder")
    monkeypatch.setenv("CYGNUS_SCRATCH", str(parent_scratch))
    monkeypatch.delenv("CYGNUS_RATELIMIT_DIR", raising=False)
    monkeypatch.delenv("CYGNUS_SPOC_DB", raising=False)

    module, plan = plan_fixture(tmp_path, limit=2)
    captured = []

    def fake_supervise(argv, root, log, scratch, **kwargs):
        captured.append((scratch, dict(kwargs["env"])))
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("ok\n", encoding="utf-8")
        return {"state": "failed", "returncode": 1, "elapsed_s": 0.01, "scratch_bytes_peak": 0}

    monkeypatch.setattr(module, "supervise", fake_supervise)
    module.run_plan(tmp_path, plan, max_workers=2)

    assert len(captured) >= 2
    child_scratches = {str(s) for s, _ in captured}
    assert len(child_scratches) == 2
    for scratch, env in captured:
        assert env["CYGNUS_SCRATCH"] == str(scratch)
        assert env["CYGNUS_RATELIMIT_DIR"] == str(parent_scratch / "ratelimit")
        assert env["CYGNUS_SPOC_DB"] == str(spoc_db)
        assert env["OMP_NUM_THREADS"] == "1"
        assert env["OPENBLAS_NUM_THREADS"] == "1"
        assert env["MKL_NUM_THREADS"] == "1"
