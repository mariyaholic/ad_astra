"""Assemble and validate build/pages/ with the Sky Explorer at the root."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from stat import S_ISREG

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cygnus.publish.safety import CSP, LIVE_CSP, scan_for_leaks  # noqa: E402

SITE = ROOT / "build" / "site"
MOCK = ROOT / "design-system" / "mockups"
OUT = ROOT / "build" / "pages"

HEADERS = f"""/*
  Content-Security-Policy: {CSP}
  X-Content-Type-Options: nosniff
  Referrer-Policy: no-referrer
  Permissions-Policy: geolocation=(), microphone=(), camera=()

/live
  ! Content-Security-Policy
  Content-Security-Policy: {LIVE_CSP}

/live/*
  ! Content-Security-Policy
  Content-Security-Policy: {LIVE_CSP}

/files/*
  Content-Disposition: attachment

"""

REDIRECTS = """/preview/explorer/ / 301
/preview/explorer/index.html / 301
/preview/* / 301
"""


MAX_PAGES_FILE_BYTES = 25 * 1024 * 1024  # Cloudflare Pages per-file upload limit (25 MiB)


def file_sizes(root: Path):
    for path in root.rglob("*"):
        try:
            info = path.stat()
        except FileNotFoundError:
            continue
        if S_ISREG(info.st_mode):
            yield path.relative_to(root).as_posix(), info.st_size


def find_oversized_files(root: Path, limit: int = MAX_PAGES_FILE_BYTES) -> list[tuple[str, int]]:
    return sorted((path, size) for path, size in file_sizes(root) if size > limit)


def main() -> int:
    if not (SITE / "index.html").is_file():
        print("build the site first: python -m cygnus.publish build", file=sys.stderr)
        return 2
    exp = MOCK / "explorer"
    if not (exp / "data" / "sky.json").is_file():
        print("build the explorer first: python design-system/mockups/build_explorer.py", file=sys.stderr)
        return 2
    clash = [rel for rel, _ in file_sizes(exp) if Path(rel).name != "index.html" and (SITE / rel).exists()]
    if clash:
        print("explorer files would overwrite site files: " + ", ".join(clash), file=sys.stderr)
        return 1
    tmp = OUT.with_name("pages.tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(SITE, tmp)
    shutil.copytree(exp, tmp, dirs_exist_ok=True)
    (tmp / "_headers").write_text(HEADERS, encoding="utf-8")
    (tmp / "_redirects").write_text(REDIRECTS, encoding="utf-8")
    leaks = scan_for_leaks(tmp)
    if leaks:
        shutil.rmtree(tmp)
        print("LEAK SCAN FAILED — nothing written:\n  " + "\n  ".join(leaks), file=sys.stderr)
        return 1
    sizes = dict(file_sizes(tmp))
    oversized = sorted((rel, sz) for rel, sz in sizes.items() if sz > MAX_PAGES_FILE_BYTES)
    if oversized:
        shutil.rmtree(tmp)
        lines = [f"{rel} ({sz / (1024 * 1024):.1f} MiB > 25.0 MiB)" for rel, sz in oversized]
        print("FILE SIZE CHECK FAILED — Cloudflare Pages rejects files > 25 MiB:\n  " + "\n  ".join(lines), file=sys.stderr)
        return 1
    shutil.rmtree(OUT, ignore_errors=True)
    tmp.rename(OUT)
    print(f"bundle ok: {len(sizes)} files, {sum(sizes.values()) / 1e6:.1f} MB -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
