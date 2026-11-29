"""Offline tests for the generated v7 shard Colab notebook and its cell helpers."""
from __future__ import annotations

import hashlib
import io
import json
import re
import runpy
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = ROOT / 'notebooks/cygnus_v7_shard_colab.ipynb'
PARTS = ROOT / 'notebooks/v7_shard'


@pytest.fixture(scope='module')
def notebook():
    return json.loads(NOTEBOOK.read_text(encoding='utf-8'))


def cell_source(notebook, number):
    cell = next(cell for cell in notebook['cells'] if cell['id'] == f'cell-{number}')
    return ''.join(cell['source'])


@pytest.fixture(scope='module')
def cells(notebook):
    helpers = {}
    for number in range(1, 5):
        namespace = {'__name__': '__main__', 'CYGNUS_TEST_MODE': True}
        exec(compile(cell_source(notebook, number), f'{NOTEBOOK.name}:cell-{number}', 'exec'), namespace)  # noqa: S102
        helpers[number] = namespace
    return helpers


def test_deterministic_build(notebook, tmp_path):
    build = runpy.run_path(str(ROOT / 'tools/build_v7_shard_colab_notebook.py'))['build']
    output = tmp_path / NOTEBOOK.name
    build(output)
    assert output.read_bytes() == NOTEBOOK.read_bytes()

    parts = sorted(PARTS.glob('*.py'))
    assert len(parts) == 4
    payloads = [part.read_bytes().replace(b'\r\n', b'\n').replace(b'\r', b'\n') for part in parts]
    revision = notebook['metadata']['cygnus']['revision']
    assert re.fullmatch(r'v7-shard-v1-[0-9a-f]{12}', revision)
    assert revision == 'v7-shard-v1-' + hashlib.sha256(b''.join(payloads)).hexdigest()[:12]
    assert notebook['metadata']['cygnus']['kind'] == 'v7_shard'
    assert 'CYGNUS_SHARED_FOLDER_ID' not in NOTEBOOK.read_text(encoding='utf-8')


def test_every_code_cell_compiles(notebook):
    code_cells = [cell for cell in notebook['cells'] if cell['cell_type'] == 'code']
    assert len(code_cells) == 4
    for cell in code_cells:
        compile(''.join(cell['source']), cell['id'], 'exec')


def test_default_config_targets_gitlab_and_shard_1_of_2(cells):
    config = cells[1]['validate_config'](cells[1])
    assert config['REPO_URL'] == 'https://gitlab.com/mariyaholic-group/ad_astra.git'
    assert config['SHARD'] == '1/2'
    assert config['START_BATCH'] == 101
    assert config['PREFIX'] == 'sweep-1000-v7-b'
    assert config['MAX_BATCHES_PER_SESSION'] == 0
    assert config['DRIVE_STATE_REL'] == 'colab_runs/shard1_state'
    assert config['CYGNUS_FOLDER_ID'] == ''


@pytest.mark.parametrize(('key', 'value'), [
    ('REPO_URL', 'http://gitlab.com/mariyaholic-group/ad_astra.git'),
    ('REPO_URL', 'https://evil.example/mariyaholic-group/ad_astra.git'),
    ('GIT_REF', '-main'),
    ('RECIPE', 'other/sweep.yaml'),
    ('PREFIX', '-bad'),
    ('SHARD', '2/2'),
    ('SHARD', '0/0'),
    ('SHARD', 'bad'),
    ('START_BATCH', 0),
    ('TARGET_GOAL', 0),
    ('MAX_BATCHES_PER_SESSION', -1),
    ('WORKERS', 0),
    ('WORKERS', 9),
    ('DELIVER', 'upload'),
    ('PURGE_HANDBACKS', 'yes'),
    ('DRIVE_STATE_REL', 'handbacks/shard1'),
    ('DRIVE_STATE_REL', 'colab_runs/../escape'),
    ('CYGNUS_FOLDER_ID', 'short'),
])
def test_validate_config_rejects_invalid_values(cells, key, value):
    with pytest.raises(ValueError, match=key):
        cells[1]['validate_config'](cells[1]['CONFIG'] | {key: value})


def test_build_sweep_argv_uses_single_batch_and_shard_flags(cells, tmp_path):
    cfg = cells[1]['CONFIG']
    progress = tmp_path / 'state/sweep_1000_progress_colab.json'
    argv = cells[3]['build_sweep_argv'](tmp_path, cfg, progress)
    assert argv[:2] == [str(tmp_path / '.venv/bin/python'), 'tools/run_sweep_1000.py']
    assert '--shard' in argv and argv[argv.index('--shard') + 1] == '1/2'
    assert '--start-batch' in argv and argv[argv.index('--start-batch') + 1] == '101'
    assert '--max-batches' in argv and argv[argv.index('--max-batches') + 1] == '1'
    assert '--purge-handbacks' in argv


def test_drive_state_sync_and_restore_roundtrip(cells, tmp_path):
    repo_a = tmp_path / 'repo_a'
    drive_state = tmp_path / 'drive/Cygnus/colab_runs/shard1_state'
    plan_a = repo_a / 'state/cloud_runs/cloud-1111222233334444/PLAN.json'
    plan_a.parent.mkdir(parents=True)
    plan_a.write_text(json.dumps({'id': 'cloud-1111222233334444', 'targets': ['toi-101']}), encoding='utf-8')
    unfinished_a = repo_a / 'state/cloud_runs/cloud-5555666677778888/PLAN.json'
    unfinished_a.parent.mkdir(parents=True)
    unfinished_a.write_text(json.dumps({'id': 'cloud-5555666677778888', 'targets': ['toi-102']}), encoding='utf-8')
    prog_a = repo_a / 'state/sweep_1000_progress_colab.json'
    prog_a.write_text(json.dumps({
        'processed_targets': 20,
        'batches': [
            {
                'cycle': 'sweep-1000-v7-b101',
                'exit_code': 0,
                'handback': 'docs/handbacks/cloud-1111222233334444',
            },
            {
                'cycle': 'sweep-1000-v7-b102',
                'exit_code': 1,
                'handback': None,
            },
        ],
    }), encoding='utf-8')

    synced = cells[3]['sync_state_to_drive'](repo_a, drive_state, prog_a)
    assert synced == 1
    assert (drive_state / 'plans/cloud-1111222233334444/PLAN.json').is_file()
    assert not (drive_state / 'plans/cloud-5555666677778888/PLAN.json').exists()
    assert (drive_state / 'sweep_1000_progress_colab.json').is_file()

    # Even if an orphan unfinished PLAN.json already exists on Drive, restore skips it.
    orphan_drive = drive_state / 'plans/cloud-9999aaaabbbbcccc/PLAN.json'
    orphan_drive.parent.mkdir(parents=True)
    orphan_drive.write_text(json.dumps({'id': 'cloud-9999aaaabbbbcccc', 'targets': ['toi-103']}), encoding='utf-8')

    # Fresh Colab VM checkout restores completed PLAN.json files and progress JSON from Drive
    repo_b = tmp_path / 'repo_b'
    restored_plans, processed = cells[2]['restore_state_from_drive'](repo_b, drive_state)
    assert restored_plans == 1
    assert processed == 20
    assert (repo_b / 'state/cloud_runs/cloud-1111222233334444/PLAN.json').read_bytes() == plan_a.read_bytes()
    assert not (repo_b / 'state/cloud_runs/cloud-9999aaaabbbbcccc/PLAN.json').exists()


def test_ensure_drive_cygnus_creates_shortcut_when_missing(cells, tmp_path):
    mydrive = tmp_path / 'MyDrive'
    mydrive.mkdir()
    folder_id = 'TEST_CYGNUS_FOLDER_ID_01'

    files_api = MagicMock()
    files_api.list.return_value.execute.return_value = {'files': []}
    files_api.create.return_value.execute.return_value = {'id': 'shortcut123'}
    service = MagicMock()
    service.files.return_value = files_api

    def fake_mount(_path, force_remount=False):
        assert force_remount is True
        (mydrive / 'Cygnus/colab_runs').mkdir(parents=True, exist_ok=True)

    authed = []
    cygnus = cells[2]['ensure_drive_cygnus'](
        mydrive, folder_id,
        mount_fn=fake_mount,
        auth_fn=lambda: authed.append(True),
        build_fn=lambda name, ver: service,
        sleep_fn=lambda _s: None,
    )
    assert cygnus == mydrive / 'Cygnus'
    assert authed == [True]
    files_api.create.assert_called_once()


def test_run_shard_loop_stops_on_queue_exhausted_and_syncs_drive(cells, tmp_path):
    repo = tmp_path / 'repo'
    (repo / 'state/cloud_runs/cloud-aaaa1111bbbb2222').mkdir(parents=True)
    (repo / 'state/cloud_runs/cloud-aaaa1111bbbb2222/PLAN.json').write_text('{"targets": ["toi-1"]}', encoding='utf-8')
    drive_state = tmp_path / 'drive_state'
    prog = repo / 'state/sweep_1000_progress_colab.json'

    class FakeProc:
        def __init__(self, lines, rc=0):
            self.stdout = io.StringIO(''.join(lines))
            self._rc = rc

        def wait(self):
            return self._rc

    calls = []

    def fake_popen(argv, **kwargs):
        calls.append(argv)
        prog.write_text(json.dumps({
            'processed_targets': 20,
            'batches': [{
                'cycle': 'sweep-1000-v7-b101',
                'exit_code': 0,
                'handback': 'docs/handbacks/cloud-aaaa1111bbbb2222',
            }],
        }), encoding='utf-8')
        return FakeProc(['[2026-11-28T19:00:00Z] Queue exhausted after sweep-1000-v7-b101.\n'], rc=0)

    final = cells[3]['run_shard_loop'](
        repo, drive_state, cells[1]['CONFIG'],
        popen=fake_popen, sleep_fn=lambda _s: None, secret_getter=lambda _k: '',
    )
    assert len(calls) == 1
    assert '--live-workers-file' in calls[0]
    assert final['processed_targets'] == 20
    assert (drive_state / 'sweep_1000_progress_colab.json').is_file()
    assert (drive_state / 'plans/cloud-aaaa1111bbbb2222/PLAN.json').is_file()
    summary = cells[4]['summarize_progress'](drive_state / 'sweep_1000_progress_colab.json')
    assert 'Processed targets: 20' in summary


def test_relay_token_resolution_and_push_on_batch_finish(cells, tmp_path):
    drive_state = tmp_path / 'drive_state'
    drive_state.mkdir()
    (drive_state / 'live_ingest_token.txt').write_text('drive_token_value_123456\n', encoding='utf-8')
    cfg = cells[1]['CONFIG']
    assert cells[3]['resolve_relay_token'](cfg, drive_state, env={}, secret_getter=lambda _k: '') == 'drive_token_value_123456'
    assert cells[3]['resolve_relay_token'](cfg, drive_state, env={}, secret_getter=lambda _k: 'secret_token_value_123456') == 'secret_token_value_123456'

    repo = tmp_path / 'repo'
    (repo / 'state').mkdir(parents=True)
    prog = repo / 'state/sweep_1000_progress_colab.json'

    class FakeProc:
        def __init__(self):
            self.stdout = io.StringIO('[2026-11-28T19:00:00Z] Queue exhausted after sweep-1000-v7-b101.\n')

        def wait(self):
            return 0

    pushes = []

    def fake_push(repo_dir, config, token, progress_file, workers_file):
        pushes.append((token, config['LIVE_RELAY_URL'], progress_file.name, workers_file.name))
        return True

    def fake_popen(argv, **kwargs):
        prog.write_text(json.dumps({
            'processed_targets': 5,
            'batches': [{'cycle': 'sweep-1000-v7-b101', 'exit_code': 0}],
        }), encoding='utf-8')
        return FakeProc()

    cells[3]['run_shard_loop'](
        repo, drive_state, cfg,
        popen=fake_popen, sleep_fn=lambda _s: None, push_fn=fake_push, secret_getter=lambda _k: '',
    )
    assert pushes == [(
        'drive_token_value_123456',
        'https://d6c4b80a4762861813d7.agent37.app/ingest',
        'sweep_1000_progress_colab.json',
        'live_workers_colab.json',
    )]


def test_ensure_venv_falls_back_to_virtualenv_when_std_venv_fails(cells, tmp_path):
    calls = []

    class FakeProc:
        def __init__(self, rc, text):
            self.stdout = io.StringIO(text)
            self._rc = rc

        def wait(self):
            return self._rc

    def fake_popen(argv, **kwargs):
        calls.append(argv)
        if '-m' in argv and argv[argv.index('-m') + 1] == 'venv':
            return FakeProc(1, 'ensurepip is not available\n')
        return FakeProc(0, 'ok\n')

    venv_dir = cells[2]['ensure_venv'](tmp_path, popen=fake_popen)
    assert venv_dir == tmp_path / '.venv'
    assert len(calls) == 3
    assert calls[0][1:3] == ['-m', 'venv']
    assert calls[1][1:5] == ['-m', 'pip', 'install', '-q']
    assert calls[2][1:3] == ['-m', 'virtualenv']

    setup_envs = []

    def fake_run(argv, **kwargs):
        setup_envs.append((argv, kwargs.get('env', {}).get('MPLBACKEND')))

    cells[2]['run_setup'](tmp_path, run=fake_run)
    assert [m for _, m in setup_envs] == ['Agg', 'Agg']


def _seed_cycle(root: Path, cycle: str, plan_id: str, *, delivered: bool = False,
                location_file: bool = False, spooled: bool = False):
    plan_rel = f'state/cloud_runs/{plan_id}/PLAN.json'
    plan_path = root / plan_rel
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    plan_path.write_text(json.dumps({'id': plan_id, 'targets': {'toi-1': {}}}), encoding='utf-8')
    cycle_dir = root / 'state/tier_cycles' / cycle
    cycle_dir.mkdir(parents=True, exist_ok=True)
    steps = {'plan': {'state': 'done', 'plan': plan_rel}}
    if delivered:
        steps['deliver'] = {'state': 'done'}
    (cycle_dir / 'CYCLE.json').write_text(json.dumps({'name': cycle, 'steps': steps}), encoding='utf-8')
    handback_dir = root / 'docs/handbacks' / plan_id
    handback_dir.mkdir(parents=True, exist_ok=True)
    (handback_dir / 'REPORT.md').write_text('# partial\n', encoding='utf-8')
    if location_file:
        (handback_dir / 'LOCATION.json').write_text('{}', encoding='utf-8')
    if spooled:
        spool_dir = root / 'state/delivery_spool'
        spool_dir.mkdir(parents=True, exist_ok=True)
        (spool_dir / f'{plan_id}.json').write_text('{}', encoding='utf-8')
    return cycle_dir, plan_path.parent, handback_dir


def test_retire_stale_cycle_archives_undelivered_version_mismatch(tmp_path, monkeypatch):
    from cygnus import cloud
    from tools import run_sweep_1000 as sweep

    cycle = 'sweep-1000-v7-b134'
    plan_id = 'cloud-05f85caf2e42dc6a'
    cycle_dir, run_dir, handback_dir = _seed_cycle(tmp_path, cycle, plan_id)
    monkeypatch.setattr(
        cloud, 'load_plan',
        lambda _root, _path: (_ for _ in ()).throw(ValueError('source/runtime version changed; create a new plan')),
    )

    assert sweep._retire_stale_cycle(tmp_path, cycle) is True
    assert not cycle_dir.exists()
    assert not run_dir.exists()
    assert not handback_dir.exists()
    archived = list((tmp_path / 'state/interrupted_stale').glob(f'{cycle}-*'))
    assert len(archived) == 1
    assert (archived[0] / 'cycle/CYCLE.json').is_file()
    assert (archived[0] / plan_id / 'PLAN.json').is_file()
    assert (archived[0] / 'handback/REPORT.md').is_file()


def test_retire_stale_cycle_preserves_resumable_or_delivered_cycles(tmp_path, monkeypatch):
    from cygnus import cloud
    from tools import run_sweep_1000 as sweep

    # Resumable cycle (load_plan succeeds) stays in place.
    c1, r1, _ = _seed_cycle(tmp_path, 'sweep-1000-v7-b134', 'cloud-1111222233334444')
    monkeypatch.setattr(cloud, 'load_plan', lambda _root, _path: {'id': 'cloud-1111222233334444'})
    assert sweep._retire_stale_cycle(tmp_path, 'sweep-1000-v7-b134') is False
    assert c1.is_dir() and r1.is_dir()

    # Delivered, located, or spooled cycles are never retired even on version change.
    monkeypatch.setattr(
        cloud, 'load_plan',
        lambda _root, _path: (_ for _ in ()).throw(ValueError('source/runtime version changed; create a new plan')),
    )
    for name, pid, kwargs in [
        ('sweep-1000-v7-b135', 'cloud-2222333344445555', {'delivered': True}),
        ('sweep-1000-v7-b136', 'cloud-3333444455556666', {'location_file': True}),
        ('sweep-1000-v7-b137', 'cloud-4444555566667777', {'spooled': True}),
    ]:
        c_dir, r_dir, _ = _seed_cycle(tmp_path, name, pid, **kwargs)
        assert sweep._retire_stale_cycle(tmp_path, name) is False
        assert c_dir.is_dir() and r_dir.is_dir()


def test_cell2_retire_stale_local_cycles_clears_mismatched_cycle_and_orphan(cells, tmp_path):
    venv_py = tmp_path / '.venv/bin/python'
    venv_py.parent.mkdir(parents=True)
    venv_py.write_text('', encoding='utf-8')

    # Completed plan stays intact.
    done_plan = tmp_path / 'state/cloud_runs/cloud-1111222233334444/PLAN.json'
    done_plan.parent.mkdir(parents=True)
    done_plan.write_text('{"id": "cloud-1111222233334444"}', encoding='utf-8')
    # Orphan unfinished plan (no cycle) gets archived.
    orphan_plan = tmp_path / 'state/cloud_runs/cloud-aaaa1111bbbb2222/PLAN.json'
    orphan_plan.parent.mkdir(parents=True)
    orphan_plan.write_text('{"id": "cloud-aaaa1111bbbb2222"}', encoding='utf-8')
    # Stale interrupted cycle fails load_plan version check and gets archived.
    stale_c, stale_r, stale_hb = _seed_cycle(tmp_path, 'sweep-1000-v7-b134', 'cloud-05f85caf2e42dc6a')
    # Resumable cycle passes load_plan and stays intact.
    ok_c, ok_r, _ = _seed_cycle(tmp_path, 'sweep-1000-v7-b135', 'cloud-5555666677778888')
    (tmp_path / 'state/sweep_1000_progress_colab.json').write_text(json.dumps({
        'processed_targets': 20,
        'batches': [{'cycle': 'sweep-1000-v7-b101', 'exit_code': 0,
                     'handback': 'docs/handbacks/cloud-1111222233334444'}],
    }), encoding='utf-8')

    class Res:
        def __init__(self, rc, stderr=''):
            self.returncode = rc
            self.stdout = ''
            self.stderr = stderr

    def fake_run(argv, **kwargs):
        if 'cloud-05f85caf2e42dc6a' in argv[-1]:
            return Res(1, 'ValueError: source/runtime version changed; create a new plan\n')
        return Res(0)

    retired = cells[2]['retire_stale_local_cycles'](tmp_path, run=fake_run)
    assert retired == ['sweep-1000-v7-b134 (cloud-05f85caf2e42dc6a)', 'orphan (cloud-aaaa1111bbbb2222)']
    assert not stale_c.exists() and not stale_r.exists() and not stale_hb.exists()
    assert not orphan_plan.parent.exists()
    assert done_plan.is_file()
    assert ok_c.is_dir() and ok_r.is_dir()
