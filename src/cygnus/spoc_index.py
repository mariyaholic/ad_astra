"""Local inventory of public TESS SPOC light curves and their download routes."""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote, unquote, urlsplit

from .config import scratch_dir
from .throttle import file_lock

_VERSION = 1
_MANIFEST_URL = "https://archive.stsci.edu/missions/tess/download_scripts/sector/tesscurl_sector_{sector}_lc.sh"
_MAST_URI = "mast:TESS/product/"
_MAST_DOWNLOAD = "https://mast.stsci.edu/api/v0.1/Download/file?uri="
_S3_TID = "https://stpubdata.s3.amazonaws.com/tess/public/tid/"
_STSCI_TID = "https://archive.stsci.edu/missions/tess/tid/"
_PRODUCT = re.compile(r"tess[0-9]{13}-(?P<sector>s[0-9]{4})-(?P<tic>[0-9]{16})-[0-9]{4}-s_(?:lc|tp)\.fits")
_CURL_LINE = re.compile(
    r"curl\s+(?:(?:-C\s+-|-[fLsS]+|--location|--fail|--silent|--show-error)\s+)*"
    r"(?:(?:-o|--output)\s+(?P<name_quote>['\"]?)(?P<name>[\w.-]+)(?P=name_quote)\s+|(?:-O|--remote-name)\s+)?"
    r"(?P<url_quote>['\"]?)(?P<url>https://[a-zA-Z0-9./_:?=%-]+)(?P=url_quote)"
)


def spoc_urls_for_product(product_id: str) -> list[str]:
    """Return the S3, STScI direct and MAST file routes for an exact SPOC LC or TPF filename."""
    match = _PRODUCT.fullmatch(product_id)
    if match is None:
        return []
    tic = match["tic"]
    tid_path = "/".join([match["sector"], *(tic[i:i + 4] for i in range(0, 16, 4)), product_id])
    return [_S3_TID + tid_path, _STSCI_TID + tid_path, _MAST_DOWNLOAD + quote(_MAST_URI + product_id, safe="")]


def parse_sector_manifest(text: str, sector: int) -> list[dict]:
    """Extract unique 120-second LCs from recognized curl lines in a sector manifest."""
    sector = int(sector)
    products = {}
    for line in text.splitlines():
        command = _CURL_LINE.fullmatch(line.strip())
        if command is None:
            continue
        url = unquote(command["url"])
        pid = url.rsplit("/", 1)[-1]
        match = _PRODUCT.fullmatch(pid)
        if match is None or not pid.endswith("_lc.fits") or int(match["sector"][1:]) != sector:
            continue
        s3, stsci, mast = spoc_urls_for_product(pid)
        mast_unquoted = unquote(mast)
        mast_slash = mast_unquoted.replace("/Download/file?uri=", "/Download/file/?uri=", 1)
        if url not in (s3, stsci, mast_unquoted, mast_slash) or command["name"] not in (None, pid):
            continue
        products[pid] = {"tic": int(match["tic"]), "sector": sector, "product_id": pid,
                         "s3_url": s3, "stsci_url": stsci, "mast_uri": _MAST_URI + pid}
    return list(products.values())


def _index_path(db_path) -> Path:
    if db_path is not None:
        return Path(db_path)
    override = os.environ.get("CYGNUS_SPOC_DB", "").strip()
    return Path(override) if override else scratch_dir("indexes") / "spoc_lc.sqlite"


def _check_version(db, allowed):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version not in allowed:
        raise sqlite3.DatabaseError(f"Unsupported SPOC index schema version {version}")


def index_sector_manifest(sector: int, text: str, url: str, db_path=None) -> int:
    """Replace a sector's inventory and provenance in one transaction. Return its product count."""
    sector = int(sector)
    products = parse_sector_manifest(text, sector)
    if not products:
        raise ValueError(f"Sector {sector} manifest contains no recognized SPOC light curves")
    path = _index_path(db_path)
    with file_lock(path.with_suffix(".lock")), closing(sqlite3.connect(path, timeout=30.0)) as db:
        db.execute("PRAGMA busy_timeout=30000")
        db.execute("PRAGMA journal_mode=WAL").fetchone()
        with db:
            db.execute("BEGIN IMMEDIATE")
            _check_version(db, (0, _VERSION))
            db.execute("""
                CREATE TABLE IF NOT EXISTS manifests (
                    sector INTEGER PRIMARY KEY, url TEXT NOT NULL, retrieved_utc TEXT NOT NULL,
                    sha256 TEXT NOT NULL, n_products INTEGER NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS products (
                    tic INTEGER NOT NULL, sector INTEGER NOT NULL, product_id TEXT PRIMARY KEY,
                    s3_url TEXT NOT NULL, stsci_url TEXT NOT NULL, mast_uri TEXT NOT NULL
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS products_tic ON products (tic, sector)")
            db.execute("CREATE INDEX IF NOT EXISTS products_sector ON products (sector)")
            db.execute(f"PRAGMA user_version = {_VERSION}")
            db.execute("DELETE FROM products WHERE sector = ?", (sector,))
            db.executemany("INSERT INTO products VALUES (:tic, :sector, :product_id, :s3_url, :stsci_url, :mast_uri)",
                           products)
            db.execute("INSERT OR REPLACE INTO manifests VALUES (?, ?, ?, ?, ?)",
                       (sector, url, datetime.now(timezone.utc).isoformat(),
                        hashlib.sha256(text.encode("utf-8")).hexdigest(), len(products)))
    return len(products)


def fetch_and_index_sectors(sectors, db_path=None) -> dict[int, int]:
    """Fetch the official manifests as UTF-8 text and return the indexed count for each sector."""
    import requests

    from .throttle import wait

    indexed = {}
    for sector in dict.fromkeys(map(int, sectors)):
        if not 0 < sector <= 9999:
            raise ValueError(f"Invalid TESS sector {sector}")
        url = _MANIFEST_URL.format(sector=sector)
        wait(url)
        response = requests.get(url, timeout=(6.0, 20.0))
        response.raise_for_status()
        indexed[sector] = index_sector_manifest(sector, response.content.decode("utf-8"), url, db_path)
    return indexed


def lookup_spoc_lcs(tic: int, max_products: int = 2, t0_bjd: float | None = None, db_path=None) -> list[dict]:
    """Return exact holdings in filename order. Manifests leave epoch coverage unknown, even with t0_bjd."""
    path = _index_path(db_path)
    if not path.is_file() or max_products <= 0:
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30.0)) as db:
        db.execute("PRAGMA busy_timeout=30000")
        _check_version(db, (_VERSION,))
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT * FROM products WHERE tic = ? ORDER BY product_id LIMIT ?", (int(tic), max_products))
        return [dict(row, data_uri=row["mast_uri"], covers_known_epoch=None) for row in rows]


def outside_toi_tics(toi_tics, db_path=None, min_sectors: int = 1) -> list[int]:
    """Return indexed TICs absent from the supplied TOI set, ordered by TIC number."""
    path = _index_path(db_path)
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30.0)) as db:
        db.execute("PRAGMA busy_timeout=30000")
        _check_version(db, (_VERSION,))
        db.execute("CREATE TEMP TABLE toi_tics (tic INTEGER PRIMARY KEY)")
        db.executemany("INSERT OR IGNORE INTO toi_tics VALUES (?)", ((int(tic),) for tic in toi_tics))
        rows = db.execute("""
            SELECT p.tic FROM products AS p LEFT JOIN toi_tics AS t ON p.tic = t.tic
            WHERE t.tic IS NULL GROUP BY p.tic HAVING COUNT(DISTINCT p.sector) >= ? ORDER BY p.tic
        """, (min_sectors,))
        return [tic for (tic,) in rows]


def fetch_spoc_product(urls: list[str], dest: Path, *, timeout_s: float, max_bytes: int | None = None,
                       expected_sha256: str | None = None, expected_bytes: int | None = None) -> tuple[str, dict]:
    """Stage each route independently and publish a complete, verified download atomically."""
    import requests

    from .ingest.access import sniff_container
    from .ingest.netio import fetch_to_file, sha256_file

    dest.parent.mkdir(parents=True, exist_ok=True)
    transport_errors = (getattr(requests, "RequestException", OSError), OSError)
    failures = []
    with TemporaryDirectory(dir=dest.parent, prefix=f".{dest.name}.") as tmp:
        staged = Path(tmp) / dest.name
        for url in urls:
            host = urlsplit(url).netloc
            try:
                download = fetch_to_file(url, staged, timeout_s=timeout_s, max_bytes=max_bytes, max_retries=1) or {}
            except transport_errors as exc:
                failures.append(f"{host}: {exc}")
                staged.unlink(missing_ok=True)
                staged.with_name(staged.name + ".part").unlink(missing_ok=True)
                continue
            if download.get("truncated"):
                return url, download
            size = staged.stat().st_size
            if max_bytes is not None and size > max_bytes:
                return url, {**download, "truncated": True}
            with staged.open("rb") as fh:
                is_fits = sniff_container(fh.read(6)) == "fits"
            digest = sha256_file(staged) if is_fits else None
            if not is_fits:
                failures.append(f"{host}: response lacks a FITS header")
            elif ((expected_sha256 and digest != expected_sha256.lower()) or
                  (expected_bytes not in (None, "") and size != int(expected_bytes))):
                failures.append(f"{host}: checksum/size mismatch (sha256 {digest}, {size} bytes)")
            else:
                staged.replace(dest)
                return url, {**download, "path": str(dest), "sha256": digest, "bytes": size}
            staged.unlink()
    raise RuntimeError(f"{dest.name}: all SPOC download routes failed ({'; '.join(failures)})")
