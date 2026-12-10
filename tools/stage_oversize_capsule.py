"""Stage a verified cloud capsule that exceeds the delivery size cap for local T2 triage.

`handback.verify` rejects a capsule larger than MAX_TOTAL_BYTES (512 MiB), so the cloud
runner could not pack or deliver it, and triage finds no HANDBACK.json to read. The cap
limits transport; triage reads only the T2 stage files. This tool:

1. runs `handback.verify` on the full capsule and refuses unless the only problems are the
   size cap and the missing HANDBACK.json;
2. copies LINEAGE.json and every `targets/<slug>/T2/` folder into a staging directory;
3. writes HANDBACK.json there from `handback.summary` of the full capsule (so the
   manifest digest names the original), plus a `STAGED_FOR_TRIAGE` note on why.

The staged copy is a local triage input, not a delivery and not an ingest.

Usage:
    python tools/stage_oversize_capsule.py docs/handbacks/<capsule> --out state/t2_triage/oversize_capsules
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cygnus import handback  # noqa: E402
from cygnus.ledger import now_utc  # noqa: E402

ALLOWED = ("handback exceeds", "cloud capsule has no HANDBACK.json")


def stage(capsule: Path, out_root: Path, environment: str = "cloud-agent") -> dict:
    capsule = capsule.resolve()
    found = handback.verify(capsule, repo=ROOT)
    blocking = [p for p in found["problems"] if not p.startswith(ALLOWED)]
    if blocking:
        raise SystemExit(f"{capsule.name}: refusing to stage; problems: {blocking[:8]}")
    claims = handback.summary(capsule, handback.detect(capsule), found, environment)
    claims["packed_utc"] = now_utc()
    dest = out_root / capsule.name
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    shutil.copy2(capsule / "LINEAGE.json", dest / "LINEAGE.json")
    copied = []
    for slug, row in claims["targets"].items():
        src = capsule / "targets" / slug / "T2"
        if row.get("earned") == "T2" and src.is_dir():
            shutil.copytree(src, dest / "targets" / slug / "T2", symlinks=False)
            copied.append(slug)
    (dest / handback.HANDBACK_FILE).write_text(json.dumps(claims, indent=1) + "\n")
    note = {"staged_utc": claims["packed_utc"], "source": str(capsule.relative_to(ROOT)),
            "manifest_sha256": claims["manifest_sha256"],
            "waived": [p for p in found["problems"] if p.startswith(ALLOWED)],
            "t2_stages_copied": copied}
    (dest / "STAGED_FOR_TRIAGE.json").write_text(json.dumps(note, indent=1) + "\n")
    return note


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("capsules", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    for c in args.capsules:
        note = stage(c, args.out)
        print(c.name, len(note["t2_stages_copied"]), "T2 stages;", "waived:", note["waived"])


if __name__ == "__main__":
    main()
