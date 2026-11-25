"""Assemble the Colab autopilot notebook from reviewable Python cell files."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PARTS = ROOT / 'notebooks/autopilot'
OUTPUT = ROOT / 'notebooks/cygnus_autopilot_colab.ipynb'


def build(output=OUTPUT):
    sections = [
        ('Configuration', '01_config.py',
         'Choose a Git ref, recipe, optional scout and delivery settings. The cell validates your choices.'),
        ('CPU setup', '02_setup.py',
         ('Check out the selected code on the VM, authorize the Drive mount and prepare the Python environment. '
          'The storage route uses the existing `Cygnus/` folder.')),
        ('Tier cycle', '03_run.py',
         'Run `cygnus.tier auto` and stream its output. A cycle can deliver a handback with incomplete targets.'),
        ('Cycle results', '04_readout.py',
         'Check the saved steps, incomplete targets and verified Drive location before pulling the handback locally.'),
    ]
    payloads = [(PARTS / filename).read_bytes().replace(b'\r\n', b'\n').replace(b'\r', b'\n')
                for _, filename, _ in sections]
    revision = 'autopilot-v1-' + hashlib.sha256(b''.join(payloads)).hexdigest()[:12]
    cells = [{'cell_type': 'markdown', 'id': 'intro', 'metadata': {}, 'source': (
        '# Cygnus autopilot on Colab\n\n'
        'Choose a CPU runtime and select **Run all**. Use a Git ref that contains the selected recipes. '
        'Authorize the Drive mount when Colab prompts you. Automated runs never promote evidence above Unverified lead.\n\n'
        f'This notebook uses build `{revision}`.\n'
    ).splitlines(keepends=True)}]
    for number, ((title, filename, description), raw) in enumerate(zip(sections, payloads, strict=True), 1):
        payload = raw.decode('utf-8').replace('AUTOPILOT_WORKFLOW_REVISION', revision)
        compile(payload, filename, 'exec')
        identifier = f'cell-{number}'
        definition = f'### {title}\n\n{description}\n'
        cells.extend([
            {'cell_type': 'markdown', 'id': identifier + '-definition', 'metadata': {},
             'source': definition.splitlines(keepends=True)},
            {'cell_type': 'code', 'id': identifier, 'execution_count': None,
             'metadata': {'title': title}, 'outputs': [], 'source': payload.splitlines(keepends=True)},
        ])
    notebook = {'nbformat': 4, 'nbformat_minor': 5, 'cells': cells,
                'metadata': {'kernelspec': {'display_name': 'Python 3', 'language': 'python', 'name': 'python3'},
                             'language_info': {'name': 'python'},
                             'colab': {'name': OUTPUT.name, 'provenance': []},
                             'cygnus': {'revision': revision, 'kind': 'autopilot'}}}
    data = (json.dumps(notebook, indent=1, ensure_ascii=False) + '\n').encode('utf-8')
    output.write_bytes(data)
    print(f'{output.name} has {len(sections)} code cells and SHA-256 {hashlib.sha256(data).hexdigest()}')


if __name__ == '__main__':
    build()
