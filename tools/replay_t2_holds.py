"""Re-run the published post-b20 hold selection against manifest-verified stage inputs."""

import argparse
import json
from pathlib import Path
from threading import Event

from cygnus import storage, t2_triage
from cygnus.fileio import sha256_file


def replay(base, output, tics):
    ledger = json.loads((base / "t2_triage_ledger_v2_post_b20.json").read_bytes())
    if ledger["schema"] != t2_triage.LEDGER_SCHEMA:
        raise ValueError("Expected a version 1 ledger")
    catalog_path = base / "v3_catalog/exofop.csv"
    receipt = json.loads((catalog_path.parent / "exofop.receipt.json").read_bytes())
    if sha256_file(catalog_path) != receipt["sha256"]:
        raise ValueError("The ExoFOP catalogue differs from its retrieval receipt")
    catalog = t2_triage._parse_exofop(catalog_path.read_text(encoding="utf-8-sig"))
    stages = base / "stages_v3"
    manifests = {sha256_file(p): p.with_name("MANIFEST.sha256") for p in (stages / "manifests").glob("*/HANDBACK.json")}
    selected = {e["target"]["tic"]: e for e in ledger["targets"].values() if e["target"]["tier"] == "T2"}
    if set(tics) - selected.keys():
        raise ValueError("Requested TIC outside the ledger's held population")
    output.mkdir(parents=True, exist_ok=False)
    for tic in sorted(tics or selected):
        entry = selected[tic]
        old = base / "drive_triage_v2_post_b20" / f"tic-{tic}.json"
        if sha256_file(old) != entry["result_sha256"]:
            raise ValueError(f"Historical receipt mismatch for TIC {tic}")
        source = json.loads(old.read_bytes())["discovery"]
        stage = stages / f"tic-{tic}"
        inputs = t2_triage._source_inputs(stage)
        manifest = storage._read_pull_manifest(manifests[source["handback_sha256"]].read_bytes())
        if (source["tic"] != tic or any(inputs.get(k) != v for k, v in source["inputs"].items())
                or any(manifest.get(f"targets/{source['slug']}/T2/{key}") != digest for key, digest in inputs.items())):
            raise ValueError(f"Discovery identity or stage digest mismatch for TIC {tic}")
        # Hold the SPOC search footprint fixed at the historical index selection.
        target, = t2_triage.build_inventory([dict(source, stage=str(stage.resolve()))], catalog,
                                            spoc_db=output / "no-local-index")
        target.update(held_out_products=source["held_out_products"], follow_held_out=True)
        out = output / f"tic-{tic}"
        scratch = out / "scratch"
        scratch.mkdir(parents=True)
        result = t2_triage._triage_target(Path.cwd(), target, "t2-triage-replay-b01", out, scratch,
                                          t2_triage.Options(exhaustive=True), Event(), lambda _: None, receipt)
        t2_triage._write_target(out, result)
        print(f"{tic} {result['disposition']}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="Local post-b20 research directory")
    parser.add_argument("output", type=Path, help="A fresh local directory for the new epoch of receipts")
    parser.add_argument("--tic", type=int, action="append", default=[], help="Limit the run to specified held TICs")
    args = parser.parse_args()
    replay(args.snapshot, args.output, args.tic)
