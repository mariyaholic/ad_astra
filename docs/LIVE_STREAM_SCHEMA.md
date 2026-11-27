# Cygnus Live Observatory Telemetry Schema (`cygnus.live_frame/2` & `cygnus.live_history/1`)

Frozen contract shared across the Colab broadcaster (`src/cygnus/live_stream.py`), the Project Cygnus site (`src/cygnus/publish/`), and `mariyaholic.github.io`.

## 1. Fixed Channel & Pinned Ed25519 Public Key

- **Fixed ntfy.sh topic**: `cygnus-astraea-live-v7-m98` (clients MUST ignore `?topic=` query parameters).
- **SSE endpoint**: `https://ntfy.sh/cygnus-astraea-live-v7-m98/sse?since=30m` (reconnects use `&since=<last_accepted_ntfy_id>`).
- **Pinned Ed25519 public key**:
  - Raw 32-byte (`base64url`, no padding): `_TsLgh2w_gsUqjwFKBCRHYyomu2hJW-6m56AKL4f-jc`
  - SPKI DER (`base64`): `MCowBQYDK2VwAyEA/TsLgh2w/gsUqjwFKBCRHYyomu2hJW+6m56AKL4f+jc=`
  - Key ID (`kid`): `cygnus-live-2026-11-27`

## 2. Signed Live Envelope (`cygnus.live_frame/2`)

Every message published to `ntfy.sh` MUST be valid UTF-8 JSON <= **3,500 bytes** matching:

```json
{
  "schema": "cygnus.live_frame/2",
  "kid": "cygnus-live-2026-11-27",
  "payload": "{\"expected_interval_s\":360,\"host\":\"Colab CPU (2 vCPU)\",\"kind\":\"heartbeat\",\"run\":\"v7\",\"seq\":12,\"utc\":\"2026-11-27T16:45:00Z\",...}",
  "sig": "<base64url Ed25519 signature over exact UTF-8 bytes of `payload`>"
}
```

### Canonical Signing Rules
1. `payload` is a canonical JSON string (`json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)`).
2. `sig` is the `base64url` (no `=`) Ed25519 signature over `payload.encode("utf-8")`.
3. Clients MUST verify `sig` against the pinned public key over the exact UTF-8 bytes of `payload` **before** calling `JSON.parse(envelope.payload)` or touching UI state.
4. Clients MUST reject:
   - Non-matching `schema` or `kid`.
   - Envelope > `3,500` bytes.
   - `utc` older than `3600 s` or more than `120 s` in the future (when validating live stream freshness; relaxed only for explicit replay fixtures).
   - Non-increasing `seq` for the same `run` (deduplication / replay-attack guard).
   - Any ntfy attachments or action fields (ignored/dropped).

### `payload` Body Fields
- `run` (`str`, `^[a-zA-Z0-9_-]{1,32}$`): e.g. `"v7"`.
- `seq` (`int`, `>= 1`): strictly monotonic per run.
- `utc` (`str`, ISO-8601 UTC `YYYY-MM-DDTHH:MM:SSZ`): processing timestamp.
- `kind` (`"heartbeat" | "delta" | "batch_done"`).
- `expected_interval_s` (`int`, `30..1800`): producer cadence used for `STALE` detection (`2 * expected_interval_s`).
- `session` (`str`, max 40 chars): e.g. `"cygnus-v7"`.
- `host` (`str`, max 40 chars): generic label (`"Colab CPU (2 vCPU)"` — never real hostnames or local paths).
- `processed_targets` (`int`, `0..100000`), `target_goal` (`int`, `1..100000`), `n_batches` (`int`, `0..10000`).
- `spoc_sectors` (`int | null`, `0..500`).
- `tier_totals` (`dict[str, int]`): keys strictly in `{"T0", "T1", "T2", "T3", "closed", "incomplete"}`.
- `current_cycle` (`str`, max 48 chars).
- `workers` (`list`, max 16 items): `{"lane": int, "target": str | null, "stage": "idle"|"fetch"|"screen"|"null"|"t2_vet"|"deliver", "ra_deg": float|null, "dec_deg": float|null}`.
- `recent_batches` (`list`, max 8 items): `{"cycle": str, "finished_utc": str, "elapsed_s": float, "counts": dict[str, int]}`.
- `targets` (`list`, max 20 items — optional recent/notable target updates):
  `{"slug": str, "name": str, "tic": int, "batch": str, "ra_deg": float, "dec_deg": float, "frame": "ICRS", "epoch": "J2015.5", "tier": str, "disposition": str|null, "depth_ppm": float|null, "depth_err_ppm": float|null, "event_bjd": float|null, "time_scale": "BJD_TDB", "tmag": float|null, "period_days": float|null, "loc": str|null, "source_url": str|null}`.
- Coordinate bounds enforced strictly: `0 <= ra_deg < 360`, `-90 <= dec_deg <= 90`, all floats finite (`Number.isFinite`).
- **Forbidden fields**: raw filesystem paths, credentials, unredacted stdout/stderr logs, hostnames.

## 3. Static Historical Replay Manifest (`cygnus.live_history/1`)

Generated deterministically from verified repository reports (`reports/t2-t3-triage-2026-11-27/`, `reports/t1-resolution-2026-11-27/`, `reports/pre-v6-resolution-2026-11-27/`, `reports/t3-t4-disposition-2026-11-25/`, `reports/t2-t3-triage-2026-11-25/`):

- `manifest.json`:
  ```json
  {
    "schema": "cygnus.live_history/1",
    "generated_utc": "2026-11-27T16:45:00Z",
    "default_run": "v6",
    "runs": [
      {
        "run": "v6",
        "title": "TESS v6 Sweep (1,011 targets · 53 batches)",
        "total_targets": 1011,
        "recorded_targets": 282,
        "n_batches": 53,
        "tier_totals": {"T0": 705, "T1": 31, "T2": 251, "closed": 24, "incomplete": 49},
        "chunks": [
          {"id": "v6-001", "path": "v6-001.json", "sha256": "...", "n_batches": 53, "n_targets": 282}
        ]
      }
    ]
  }
  ```
- Each chunk JSON (`v6-001.json`, `pre-v6-001.json`):
  - `schema`: `"cygnus.live_history_chunk/1"`
  - `run`: string
  - `batches`: list of `{"index": int, "cycle": str, "finished_utc": str, "elapsed_s": float, "counts": dict[str, int], "target_indices": list[int]}`
  - `targets`: compact list of verified target records (same strict fields as live `targets`, preserving `tier` and post-triage `disposition` separately).

## 4. Deep-Link Hash Contract (Shared Across Both Sites)

- URL hash format: `#run=<run>&batch=<cycle>&target=<slug>&mode=<live|replay>`
- Example: `cygnus-live.html#run=v6&batch=sweep-1000-v6-b12&target=toi-5633-01&mode=replay`
- Both `mariyaholic.github.io/cygnus-live.html` and `cygnus-sky.pages.dev/live/` parse and update this exact hash format without page reload.
