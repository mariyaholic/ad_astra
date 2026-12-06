"""Assemble the Cygnus v7 shard Colab notebook from reviewable Python cell files."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PARTS = ROOT / 'notebooks/v7_shard'
OUTPUT = ROOT / 'notebooks/cygnus_v7_shard_colab.ipynb'


def build(output: Path = OUTPUT, *, cygnus_folder_id: str = '') -> Path:
    sections = [
        ('Configuration', '01_config.py',
         'Select sweep or T2 triage and configure the repository ref, workers, batches, and Drive paths.'),
        ('Drive mount and setup', '02_setup.py',
         ('Mount Google Drive, link `MyDrive/Cygnus` when needed, check out `ad_astra`, prepare `.venv`, '
          'and restore the selected mode’s state. Triage reuses a SPOC index or builds one from MAST manifests.')),
        ('Run batches', '03_run.py',
         ('Run swarm 2 batches continuously via `tools/run_sweep_1000.py`, delivering verified capsules '
          'to `Cygnus/colab_runs/`. Triage streams archive follow-up and mirrors compact receipts at each checkpoint.')),
        ('Batch readout', '04_readout.py',
         'Print sweep totals and handback locations, or triage buckets, promotions, and dispositions.'),
    ]
    payloads = [(PARTS / filename).read_bytes().replace(b'\r\n', b'\n').replace(b'\r', b'\n')
                for _, filename, _ in sections]
    revision = 'v7-shard-v1-' + hashlib.sha256(b''.join(payloads)).hexdigest()[:12]
    cells = [{'cell_type': 'markdown', 'id': 'intro', 'metadata': {}, 'source': (
        '# Cygnus v7 sweep and T2 triage on Colab\n\n'
        'Select a **CPU** runtime and click **Runtime → Run all**. '
        'This notebook runs swarm 2: the 2,000-target queue `campaigns/tess-sweep-2000/target_queue.csv`, '
        'opened on 2026-12-06 after swarm 1 (`tess-sweep-1000`, 1,500 targets) was exhausted. It takes the whole '
        'queue (`--shard 0/1`) from batch `501` (`sweep-1000-v7-b501` onward), clear of swarm 1 batches '
        '`01`-`25` (cloud container) and `101`-`170` (Colab).\n\n'
        'Completed `PLAN.json` files and `sweep_1000_progress_colab.json` sync to '
        '`Cygnus/colab_runs/swarm2_state/` after every batch so restarting after a Colab disconnect resumes '
        'without repeating completed targets. Swarm 1 state stays in `Cygnus/colab_runs/shard1_state/`.\n\n'
        'Set `MODE = "t2_triage"` to follow up completed T2 handbacks. When the local SPOC index has no unused '
        'sector, Stage B searches TESS-SPOC and QLP, then additional MAST high-level products, TESScut image cutouts, '
        'and external archive checks. Stage A re-vets discovery receipts and exact-TIC NASA ephemerides. '
        'Held targets are parked at the archival ceiling (`t2_archival_ceiling`) or held inconclusive (`t2_held_inconclusive`) '
        'until eligible checks gain new data. Existing closed and T3 entries keep their receipts. '
        'Triage journals and compact reports sync to `Cygnus/colab_runs/t2_triage_state/` by default.\n\n'
        f'Notebook build `{revision}`.\n'
    ).splitlines(keepends=True)}]
    for number, ((title, filename, description), raw) in enumerate(zip(sections, payloads, strict=True), 1):
        payload = (
            raw.decode('utf-8')
            .replace('V7_SHARD_WORKFLOW_REVISION', revision)
            .replace('CYGNUS_SHARED_FOLDER_ID', cygnus_folder_id)
        )
        compile(payload, filename, 'exec')
        identifier = f'cell-{number}'
        definition = f'### {title}\n\n{description}\n'
        cells.extend([
            {'cell_type': 'markdown', 'id': identifier + '-definition', 'metadata': {},
             'source': definition.splitlines(keepends=True)},
            {'cell_type': 'code', 'id': identifier, 'execution_count': None,
             'metadata': {'title': title}, 'outputs': [], 'source': payload.splitlines(keepends=True)},
        ])
    output = Path(output)
    notebook = {
        'nbformat': 4,
        'nbformat_minor': 5,
        'cells': cells,
        'metadata': {
            'kernelspec': {'display_name': 'Python 3', 'language': 'python', 'name': 'python3'},
            'language_info': {'name': 'python'},
            'colab': {'name': output.name, 'provenance': []},
            'cygnus': {'revision': revision, 'kind': 'v7_shard'},
        },
    }
    data = (json.dumps(notebook, indent=1, ensure_ascii=False) + '\n').encode('utf-8')
    output.write_bytes(data)
    print(f'{output.name} has {len(sections)} code cells and SHA-256 {hashlib.sha256(data).hexdigest()}')
    return output


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--output', type=Path, default=OUTPUT)
    ap.add_argument('--cygnus-folder-id', default='')
    args = ap.parse_args(argv)
    build(args.output, cygnus_folder_id=args.cygnus_folder_id)


if __name__ == '__main__':
    main()
