"""Offline tests for the generated v7 shard Colab notebook and its cell helpers."""
from __future__ import annotations

import ast
import hashlib
import io
import json
import re
import runpy
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from types import ModuleType, SimpleNamespace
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
    for number, raw in enumerate(payloads, 1):
        assert cell_source(notebook, number) == raw.decode().replace('V7_SHARD_WORKFLOW_REVISION', revision).replace(
            'CYGNUS_SHARED_FOLDER_ID', '',
        )


def test_every_code_cell_compiles(notebook):
    code_cells = [cell for cell in notebook['cells'] if cell['cell_type'] == 'code']
    assert len(code_cells) == 4
    for cell in code_cells:
        compile(''.join(cell['source']), cell['id'], 'exec')


def test_default_config_targets_github_and_swarm_2(cells):
    config = cells[1]['validate_config'](cells[1])
    assert config['MODE'] == 'sweep'
    assert cells[1]['validate_config']({key: value for key, value in config.items() if key != 'MODE'}) == config
    assert config['REPO_URL'] == 'https://github.com/mariyaholic/ad_astra.git'
    assert config['SHARD'] == '0/1'
    assert config['START_BATCH'] == 501
    assert config['TARGET_GOAL'] == 2000
    assert config['RECIPE'] == 'cloud/sweep_2000_batch.yaml'
    assert config['PREFIX'] == 'sweep-1000-v7-b'
    assert config['MAX_BATCHES_PER_SESSION'] == 0
    assert config['DRIVE_STATE_REL'] == 'colab_runs/swarm2_state'
    assert 'colab_runs/shard1_state/handbacks' in config['TRIAGE_HANDBACKS_RELS']
    assert 'colab_runs/swarm2_state/handbacks' in config['TRIAGE_HANDBACKS_RELS']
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
    ('MODE', 'triage'),
    ('TRIAGE_BATCH_SIZE', 0),
    ('TRIAGE_MAX_BATCHES', -1),
    ('TRIAGE_WORKERS', 17),
    ('TRIAGE_RUN_PRF', 'yes'),
    ('TRIAGE_MAX_HELD_OUT_SECTORS', 61),
    ('TRIAGE_STATE_REL', 'colab_runs/../escape'),
    ('TRIAGE_HANDBACKS_RELS', ['../escape']),
])
def test_validate_config_rejects_invalid_values(cells, key, value):
    mode = 't2_triage' if key.startswith('TRIAGE_') else 'sweep'
    with pytest.raises(ValueError, match=key):
        cells[1]['validate_config'](cells[1]['CONFIG'] | {'MODE': mode, key: value})


def test_triage_config_defaults_and_validation(cells):
    config = cells[1]['CONFIG']
    assert config['TRIAGE_MAX_HELD_OUT_SECTORS'] == 12
    assert config['TRIAGE_SPOC_LAST_SECTOR'] == 108

    validate = cells[1]['validate_config']
    triage_cfg = config | {'MODE': 't2_triage'}
    assert validate(triage_cfg | {'TRIAGE_MAX_HELD_OUT_SECTORS': 12})['TRIAGE_MAX_HELD_OUT_SECTORS'] == 12
    assert validate(triage_cfg | {'TRIAGE_MAX_HELD_OUT_SECTORS': 60})['TRIAGE_MAX_HELD_OUT_SECTORS'] == 60

    with pytest.raises(ValueError, match='TRIAGE_MAX_HELD_OUT_SECTORS'):
        validate(triage_cfg | {'TRIAGE_MAX_HELD_OUT_SECTORS': 61})
    with pytest.raises(ValueError, match='TRIAGE_MAX_HELD_OUT_SECTORS'):
        validate(triage_cfg | {'TRIAGE_MAX_HELD_OUT_SECTORS': -1})



@pytest.mark.parametrize(('mode', 'unused'), [
    ('sweep', {'TRIAGE_WORKERS': -1, 'TRIAGE_STATE_REL': '../escape'}),
    ('t2_triage', {'SHARD': 'bad', 'PEER_PLANS_REL': '../escape', 'LIVE_RELAY_PEER': None}),
])
def test_only_selected_mode_and_shared_settings_are_validated(cells, mode, unused):
    config = cells[1]['CONFIG'] | {'MODE': mode} | unused
    validate = cells[1]['validate_config']
    assert validate(config)['MODE'] == mode
    with pytest.raises(ValueError, match='DRIVE_STATE_REL'):
        validate(config | {'DRIVE_STATE_REL': '../escape'})


def test_build_sweep_argv_uses_single_batch_and_shard_flags(cells, tmp_path):
    cfg = cells[1]['CONFIG']
    progress = tmp_path / 'state/sweep_1000_progress_colab.json'
    argv = cells[3]['build_sweep_argv'](tmp_path, cfg, progress)
    assert argv[:2] == [str(tmp_path / '.venv/bin/python'), 'tools/run_sweep_1000.py']
    assert '--shard' in argv and argv[argv.index('--shard') + 1] == '0/1'
    assert '--start-batch' in argv and argv[argv.index('--start-batch') + 1] == '501'
    assert '--max-batches' in argv and argv[argv.index('--max-batches') + 1] == '1'
    assert '--purge-handbacks' in argv


def _run_cell_entrypoint(notebook, number, scope):
    filename = f'{NOTEBOOK.name}:cell-{number}'
    module = ast.parse(cell_source(notebook, number), filename)
    entrypoint = ast.Module(body=module.body[-1:], type_ignores=[])
    exec(compile(entrypoint, filename, 'exec'), scope)  # noqa: S102


@pytest.mark.parametrize('mode', ['sweep', 't2_triage'])
def test_notebook_mode_dispatch_across_all_cells(notebook, cells, tmp_path, monkeypatch, capsys, mode):
    config_source = cell_source(notebook, 1)
    if mode == 't2_triage':
        config_source = config_source.replace('MODE = "sweep"', 'MODE = "t2_triage"', 1)
        config_source = config_source.replace("SHARD = '0/1'", "SHARD = 'invalid'", 1)
    else:
        config_source = config_source.replace('TRIAGE_WORKERS = 6', 'TRIAGE_WORKERS = 0', 1)
    scope = {'__name__': '__main__', 'CYGNUS_TEST_MODE': False}
    exec(compile(config_source, '01_config.py', 'exec'), scope)  # noqa: S102
    config = scope['CONFIG']
    assert config['MODE'] == mode
    repo, cygnus = tmp_path / 'repo', tmp_path / 'Drive/Cygnus'
    entry = repo / (config['RECIPE'] if mode == 'sweep' else 'tools/run_t2_triage.py')
    entry.parent.mkdir(parents=True)
    entry.touch()
    colab = ModuleType('google.colab')
    colab.drive = SimpleNamespace(mount=MagicMock())
    google = ModuleType('google')
    google.colab = colab
    monkeypatch.setitem(sys.modules, 'google', google)
    monkeypatch.setitem(sys.modules, 'google.colab', colab)
    monkeypatch.delenv('COLAB_TPU_ADDR', raising=False)
    monkeypatch.delenv('CYGNUS_DRIVE', raising=False)
    monkeypatch.setattr(cells[2]['shutil'], 'which', lambda _command: None)
    for name, value in {
        'ensure_drive_cygnus': MagicMock(return_value=cygnus), 'ensure_checkout': MagicMock(return_value=repo),
        'run_setup': MagicMock(), 'restore_state_from_drive': MagicMock(return_value=(2, 30)),
        'retire_stale_local_cycles': MagicMock(return_value=[]),
        'ensure_triage_spoc_index': MagicMock(return_value=repo / 'spoc.sqlite'),
        'triage_handback_paths': MagicMock(return_value=['batches']),
    }.items():
        scope[name] = value
    setup_scope = cells[2] | scope
    _run_cell_entrypoint(notebook, 2, setup_scope)
    colab.drive.mount.assert_called_once_with('/content/drive')
    scope['run_setup'].assert_called_once_with(repo)
    drive_state = setup_scope['DRIVE_STATE_DIR']
    assert drive_state == cygnus / config['DRIVE_STATE_REL' if mode == 'sweep' else 'TRIAGE_STATE_REL']
    if mode == 'sweep':
        scope['restore_state_from_drive'].assert_called_with(repo, drive_state, peer_plans_dir=cygnus / config['PEER_PLANS_REL'])
        scope['retire_stale_local_cycles'].assert_called_with(repo)
        scope['ensure_triage_spoc_index'].assert_not_called()
    else:
        assert setup_scope['TRIAGE_LOCAL_DIR'] == repo / 'state/t2_triage'
        scope['ensure_triage_spoc_index'].assert_called_with(repo, cygnus, setup_scope['TRIAGE_LOCAL_DIR'], config)
        scope['triage_handback_paths'].assert_called_with(cygnus, config)
        scope['restore_state_from_drive'].assert_not_called()

    sweep_run = MagicMock(return_value={'processed_targets': 30})
    triage_run = MagicMock(return_value={'batches': [{'cycle': 't2-triage-v7-b01'}]})
    run_scope = cells[3] | setup_scope | {'run_shard_loop': sweep_run, 'run_triage_loop': triage_run}
    _run_cell_entrypoint(notebook, 3, run_scope)
    if mode == 'sweep':
        sweep_run.assert_called_once_with(repo, drive_state, config)
        triage_run.assert_not_called()
        assert run_scope['FINAL_PROGRESS'] == sweep_run.return_value
        progress = drive_state / 'sweep_1000_progress_colab.json'
        progress.write_text(json.dumps(sweep_run.return_value), encoding='utf-8')
        expected_text = 'Processed targets: 30'
    else:
        triage_run.assert_called_once_with(repo, drive_state, setup_scope['TRIAGE_LOCAL_DIR'], cygnus,
                                           config, repo / 'spoc.sqlite', ['batches'])
        sweep_run.assert_not_called()
        assert run_scope['FINAL_PROGRESS'] == triage_run.return_value
        progress = drive_state / 't2_triage_progress.json'
        progress.write_text(json.dumps({'batches': [{
            'cycle': 't2-triage-v7-b01', 'elapsed_s': 3, 'counts': {'T3': 1, 'closed': 1, 'T2': 2},
            'inventory_buckets': {'TOP_INCONCLUSIVE': 4}, 'transitions': {'dispositions': {'promoted_t3': 1}},
        }]}), encoding='utf-8')
        expected_text = 'T2 → T3 promotions 1, closures 1, held at T2 2 (archival ceiling parked: 0), incomplete attempts 0.'
    _run_cell_entrypoint(notebook, 4, cells[4] | run_scope)
    assert expected_text in capsys.readouterr().out


def test_triage_loop_mirrors_checkpoints_and_restores_active_receipts(cells, tmp_path, monkeypatch):
    config = cells[1]['validate_config'](cells[1]['CONFIG'] | {
        'MODE': 't2_triage', 'TRIAGE_BATCH_SIZE': 3, 'TRIAGE_MAX_BATCHES': 2, 'TRIAGE_WORKERS': 4,
        'TRIAGE_RUN_PRF': False, 'TRIAGE_EXHAUSTIVE': True, 'TRIAGE_MAX_HELD_OUT_SECTORS': 1,
        'TRIAGE_LIVE_INGEST': True,
    })
    repo, cygnus = tmp_path / 'repo', tmp_path / 'Drive/Cygnus'
    setup, run = cells[2], cells[3]
    local, drive_state = setup['restore_triage_state'](repo, cygnus, config)
    sweep_state = cygnus / config['DRIVE_STATE_REL']
    sweep_state.mkdir(parents=True)
    (cygnus / 'batches').mkdir()
    (cygnus / 'colab_runs/cloud-capsule').mkdir()
    (sweep_state / 'sweep_1000_progress_colab.json').write_text(json.dumps({'batches': [
        {'exit_code': 0, 'location': 'colab_runs/cloud-capsule'},
        {'exit_code': 75, 'location': 'colab_runs/cloud-capsule'},
        {'exit_code': 1, 'location': 'batches'},
        {'exit_code': 0, 'location': '../outside'},
    ]}), encoding='utf-8')
    handbacks = setup['triage_handback_paths'](cygnus, config)
    assert handbacks == ['batches', 'colab_runs/cloud-capsule']

    cached = cygnus / 'indexes/spoc_lc.sqlite'
    cached.parent.mkdir()
    with closing(sqlite3.connect(cached)) as conn, conn:
        conn.execute('CREATE TABLE manifests (sector INTEGER)')
        conn.execute('INSERT INTO manifests VALUES (3)')
    monkeypatch.delenv('CYGNUS_SCRATCH', raising=False)
    build_index = MagicMock(side_effect=AssertionError('Should reuse verified Drive index'))
    db = setup['ensure_triage_spoc_index'](repo, cygnus, local, config, run=build_index)
    assert db == local / 'spoc_lc.sqlite'
    build_index.assert_not_called()

    cycle = 't2-triage-v7-b01'
    progress = {'schema': 'cygnus.t2_triage_progress/1', 'batches': [
        {'cycle': cycle, 'elapsed_s': 8.5, 'counts': {'T3': 1}, 'transitions': {'dispositions': {'promoted_t3': 1}}},
    ]}
    target = {'tic': 101, 'disposition': 'promoted_t3'}
    ledger = {'schema': 'cygnus.t2_triage_ledger/1', 'active': {'cycle': cycle, 'results': {'tic:101': target}}}
    files = {
        't2_triage_progress.json': progress, 't2_triage_ledger.json': ledger,
        'live_workers_t2_triage.json': {'workers': [{'stage': 'idle'}]},
        f'reports/{cycle}/BATCH.json': progress['batches'][0],
        f'reports/{cycle}/tic-101/TRIAGE.json': {'target': target},
        f'reports/{cycle}/tic-102/sky_record.json': {'status': 'draft'},
    }
    monkeypatch.delenv('CYGNUS_LIVE_INGEST_TOKEN', raising=False)

    def popen(argv, **kwargs):
        assert argv[:2] == [str(repo / '.venv/bin/python'), 'tools/run_t2_triage.py']
        for flag, value in {
            '--run': 'v7', '--state-dir': str(local), '--spoc-db': str(db), '--batch-size': '3', '--max-batches': '2',
            '--workers': '4', '--max-held-out-sectors': '1', '--relay-url': config['LIVE_RELAY_URL'],
            '--relay-peer': 'colab-t2-triage', '--relay-interval': str(config['LIVE_RELAY_INTERVAL_S']),
        }.items():
            assert argv[argv.index(flag) + 1] == value
        assert [argv[i + 1] for i, flag in enumerate(argv) if flag == '--drive-handbacks-dir'] == handbacks
        assert '--no-prf' in argv and '--exhaustive' in argv and '--shard' not in argv
        assert kwargs['cwd'] == repo
        assert kwargs['env']['CYGNUS_DRIVE'] == str(cygnus)
        assert kwargs['env']['CYGNUS_LIVE_INGEST_TOKEN'] == 'mock_relay_token_1234'
        assert 'mock_relay_token_1234' not in argv
        for name, payload in files.items():
            path = local / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload), encoding='utf-8')
        (local / f'reports/{cycle}/tic-101/sector3.fits').touch()
        lines = f'Checkpointed toi-101-01 in {cycle} (promoted_t3)\nCompleted {cycle} counters\n'
        return SimpleNamespace(stdout=io.StringIO(lines), wait=lambda: 0)

    synced = MagicMock(wraps=run['sync_triage_to_drive'])
    assert run['run_triage_loop'](repo, drive_state, local, cygnus, config, db, handbacks, popen=popen,
                                  secret_getter=lambda _key: 'mock_relay_token_1234', sync=synced) == progress
    assert synced.call_args_list == [((local, drive_state, cygnus), {'live_ingest': True})] * 3
    for name, payload in files.items():
        if name == 't2_triage_ledger.json':
            assert json.loads((drive_state / name).read_text(encoding='utf-8')) == dict(ledger, checkpoint_progress=progress)
        elif '/tic-102/' not in name:
            assert json.loads((drive_state / name).read_text(encoding='utf-8')) == payload
    assert not (drive_state / f'reports/{cycle}/tic-102').exists()
    assert not list(drive_state.rglob('*.fits'))
    for name, payload in (('progress', progress), ('workers', files['live_workers_t2_triage.json'])):
        assert json.loads((cygnus / f'live_ingest/colab-t2-triage.{name}.json').read_text(encoding='utf-8')) == payload

    restored, _ = setup['restore_triage_state'](tmp_path / 'fresh_repo', cygnus, config)
    assert json.loads((restored / 't2_triage_ledger.json').read_text(encoding='utf-8')) == ledger
    assert json.loads((restored / f'reports/{cycle}/tic-101/TRIAGE.json').read_text(encoding='utf-8')) == {'target': target}
    assert not list(restored.rglob('*.fits'))


def _triage_receipt(state, cycle, tic, *, slug=None, legacy=False):
    directory = f'tic-{tic}' if tic is not None else (slug if legacy else f'slug-{slug}')
    rel = Path('reports', cycle, directory, 'TRIAGE.json')
    path = state / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    target = {'tic': tic, 'tier': 'T2'}
    if slug is not None:
        target['slug'] = slug
    data = json.dumps({'target': target}).encode('utf-8')
    path.write_bytes(data)
    return rel, {'cycle': cycle, 'target': target, 'result_sha256': hashlib.sha256(data).hexdigest()}


@pytest.mark.parametrize('legacy', [False, True])
def test_triage_drive_sync_keeps_lookalike_receipts_distinct(cells, tmp_path, legacy):
    local = tmp_path / 'local'
    cygnus = tmp_path / 'Cygnus'
    drive = cygnus / 'state'
    cycle = 't2-triage-v7-b01'
    tic_rel, tic = _triage_receipt(local, cycle, 101, slug='toi-101-01')
    slug_rel, slug = _triage_receipt(drive if legacy else local, cycle, None, slug='tic-101', legacy=legacy)
    ledger = {'targets': {'tic:101': tic, 'slug:tic-101': slug}, 'active': None}
    (local / 't2_triage_ledger.json').write_text(json.dumps(ledger), encoding='utf-8')
    progress = {'batches': [{'cycle': cycle, 'targets': [tic['target'], slug['target']]}]}
    (local / 't2_triage_progress.json').write_text(json.dumps(progress), encoding='utf-8')

    cells[3]['sync_triage_to_drive'](local, drive, cygnus)

    slug_destination = slug_rel.parent.with_name('slug-tic-101') / slug_rel.name
    for rel, entry in ((tic_rel, tic), (slug_destination, slug)):
        data = (drive / rel).read_bytes()
        assert json.loads(data)['target'] == entry['target']
        assert hashlib.sha256(data).hexdigest() == entry['result_sha256']
    assert json.loads((drive / 't2_triage_ledger.json').read_bytes()) == dict(ledger, checkpoint_progress=progress)


@pytest.mark.parametrize('conflict', ['target', 'digest'])
def test_triage_drive_sync_rejects_conflicting_receipt_registrations(cells, tmp_path, conflict):
    local = tmp_path / 'local'
    cygnus = tmp_path / 'Cygnus'
    drive = cygnus / 'state'
    cycle = 't2-triage-v7-b01'
    rel, entry = _triage_receipt(local, cycle, 101, slug='toi-101-01')
    ledger = local / 't2_triage_ledger.json'
    ledger.write_text(json.dumps({'targets': {'tic:101': entry}}), encoding='utf-8')
    sync = cells[3]['sync_triage_to_drive']
    sync(local, drive, cygnus)
    committed = (drive / ledger.name).read_bytes()

    if conflict == 'target':
        conflicting = dict(entry['target'], tier='closed')
        progress = {'batches': [{'cycle': cycle, 'targets': [conflicting]}]}
        (local / 't2_triage_progress.json').write_text(json.dumps(progress), encoding='utf-8')
    else:
        duplicate = dict(entry, result_sha256='0' * 64)
        ledger.write_text(json.dumps({'targets': {'alias:101': duplicate, 'tic:101': entry}}), encoding='utf-8')
    with pytest.raises(ValueError, match='Conflicting triage receipt registrations'):
        sync(local, drive, cygnus)
    assert (drive / ledger.name).read_bytes() == committed
    assert (drive / rel).read_bytes() == (local / rel).read_bytes()
    assert not (drive / 't2_triage_progress.json').exists()


def test_triage_drive_sync_freezes_the_ledger_before_copying_receipts(cells, tmp_path, monkeypatch):
    local = tmp_path / 'local'
    cygnus = tmp_path / 'Cygnus'
    drive = cygnus / 'state'
    cycle = 't2-triage-v7-b01'
    rel_a, entry_a = _triage_receipt(local, cycle, 101)
    ledger_path = local / 't2_triage_ledger.json'
    ledger = {'targets': {'tic:101': entry_a}, 'active': None}
    ledger_path.write_text(json.dumps(ledger), encoding='utf-8')
    run = cells[3]
    copyfile = run['shutil'].copyfile

    def advance_worker(src, dst):
        if src == local / rel_a:
            _, entry_b = _triage_receipt(local, cycle, 102)
            ledger['targets']['tic:102'] = entry_b
            ledger_path.write_text(json.dumps(ledger), encoding='utf-8')
        return copyfile(src, dst)

    monkeypatch.setattr(run['shutil'], 'copyfile', advance_worker)
    sync = run['sync_triage_to_drive']
    sync(local, drive, cygnus)
    drive_ledger = drive / ledger_path.name
    assert set(json.loads(drive_ledger.read_bytes())['targets']) == {'tic:101'}
    assert (drive / rel_a).read_bytes() == (local / rel_a).read_bytes()
    rel_b = rel_a.parent.with_name('tic-102') / rel_a.name
    assert not (drive / rel_b).exists()

    actual_receipt = (local / rel_b).read_bytes()
    (local / rel_b).write_bytes(b'altered receipt')
    with pytest.raises(OSError, match='SHA-256'):
        sync(local, drive, cygnus)
    assert set(json.loads(drive_ledger.read_bytes())['targets']) == {'tic:101'}
    assert not (drive / rel_b).exists()

    (local / rel_b).write_bytes(actual_receipt)
    sync(local, drive, cygnus)
    assert set(json.loads(drive_ledger.read_bytes())['targets']) == {'tic:101', 'tic:102'}
    assert (drive / rel_b).read_bytes() == actual_receipt


@pytest.mark.parametrize('prior_checkpoint', [False, True])
def test_triage_restore_uses_progress_committed_with_the_ledger(cells, tmp_path, monkeypatch, prior_checkpoint):
    setup, run = cells[2], cells[3]
    config = cells[1]['CONFIG']
    cygnus = tmp_path / 'Cygnus'
    local, drive = setup['restore_triage_state'](tmp_path / 'repo', cygnus, config)
    ledger = local / 't2_triage_ledger.json'
    progress = local / 't2_triage_progress.json'
    if prior_checkpoint:
        ledger.write_text(json.dumps({'targets': {}, 'active': None}), encoding='utf-8')
        progress.write_text(json.dumps({'batches': []}), encoding='utf-8')
        run['sync_triage_to_drive'](local, drive, cygnus)

    cycle = 't2-triage-v7-b01'
    _, entry = _triage_receipt(local, cycle, 101)
    ledger.write_text(json.dumps({'targets': {'tic:101': entry}, 'active': None}), encoding='utf-8')
    progress.write_text(json.dumps({'batches': [{'cycle': cycle, 'targets': [entry['target']]}]}), encoding='utf-8')
    replace = Path.replace

    def interrupt_ledger(path, dst):
        if dst == drive / ledger.name:
            raise OSError('interrupted ledger publication')
        return replace(path, dst)

    monkeypatch.setattr(Path, 'replace', interrupt_ledger)
    with pytest.raises(OSError, match='interrupted ledger publication'):
        run['sync_triage_to_drive'](local, drive, cygnus)
    assert (drive / progress.name).read_bytes() == progress.read_bytes()
    restored, _ = setup['restore_triage_state'](tmp_path / 'fresh', cygnus, config)
    if prior_checkpoint:
        assert json.loads((restored / ledger.name).read_bytes())['targets'] == {}
        assert json.loads((restored / progress.name).read_bytes()) == {'batches': []}
    else:
        assert not (restored / ledger.name).exists()
        assert not (restored / progress.name).exists()


def test_triage_drive_sync_hashes_large_artifacts_without_file_digest(cells, tmp_path, monkeypatch):
    monkeypatch.delattr(hashlib, 'file_digest', raising=False)
    local = tmp_path / 'local'
    cygnus = tmp_path / 'Cygnus'
    drive = cygnus / 'state'
    rel, entry = _triage_receipt(local, 't2-triage-v7-b01', 101)
    (local / 't2_triage_ledger.json').write_text(json.dumps({'targets': {'tic:101': entry}}), encoding='utf-8')
    artifact = rel.with_name('diagnostic.npz')
    data = b'a' * (1 << 20) + b'b'
    (local / artifact).write_bytes(data)
    cells[3]['sync_triage_to_drive'](local, drive, cygnus)
    assert (drive / artifact).read_bytes() == data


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


def test_relay_token_is_found_in_an_earlier_swarm_state_folder(cells, tmp_path):
    """Swarm 2 moved state to swarm2_state; the saved token stayed in shard1_state."""
    runs = tmp_path / 'Cygnus/colab_runs'
    swarm2, shard1 = runs / 'swarm2_state', runs / 'shard1_state'
    swarm2.mkdir(parents=True)
    shard1.mkdir()
    (shard1 / 'live_ingest_token.txt').write_text('shard1_token_value_123456\n', encoding='utf-8')
    cfg = cells[1]['CONFIG']
    resolve, siblings = cells[3]['resolve_relay_token'], cells[3]['sibling_token_dirs']
    assert siblings(swarm2) == [shard1, tmp_path / 'Cygnus']
    assert resolve(cfg, swarm2, env={}, secret_getter=lambda _k: '') == ''
    assert resolve(cfg, swarm2, env={}, secret_getter=lambda _k: '',
                   extra_dirs=siblings(swarm2)) == 'shard1_token_value_123456'
    (swarm2 / 'live_ingest_token.txt').write_text('swarm2_token_value_123456\n', encoding='utf-8')
    assert resolve(cfg, swarm2, env={}, secret_getter=lambda _k: '',
                   extra_dirs=siblings(swarm2)) == 'swarm2_token_value_123456'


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


def test_peer_plans_restored_preserved_and_excluded_from_drive_sync(cells, tmp_path):
    venv_py = tmp_path / '.venv/bin/python'
    venv_py.parent.mkdir(parents=True)
    venv_py.write_text('', encoding='utf-8')

    drive_state = tmp_path / 'drive/Cygnus/colab_runs/shard1_state'
    peer_dir = tmp_path / 'drive/Cygnus/batches/cloud_v7_plans'
    own_id = 'cloud-1111222233334444'
    peer_id = 'cloud-9999aaaabbbbcccc'
    (drive_state / 'plans' / own_id).mkdir(parents=True)
    (drive_state / 'plans' / own_id / 'PLAN.json').write_text(
        json.dumps({'id': own_id, 'targets': {'toi-1': {}}}), encoding='utf-8',
    )
    (drive_state / 'sweep_1000_progress_colab.json').write_text(json.dumps({
        'processed_targets': 20,
        'batches': [{'cycle': 'sweep-1000-v7-b101', 'exit_code': 0, 'handback': f'docs/handbacks/{own_id}'}],
    }), encoding='utf-8')
    (peer_dir / peer_id).mkdir(parents=True)
    (peer_dir / peer_id / 'PLAN.json').write_text(
        json.dumps({'id': peer_id, 'targets': {'toi-2': {}}}), encoding='utf-8',
    )

    restored, processed = cells[2]['restore_state_from_drive'](tmp_path, drive_state, peer_plans_dir=peer_dir)
    assert restored == 2
    assert processed == 20
    assert (tmp_path / f'state/cloud_runs/{peer_id}/PLAN.json').is_file()

    # Peer plans are never retired as orphans and never uploaded into shard1_state/plans/.
    retired = cells[2]['retire_stale_local_cycles'](tmp_path, run=lambda *_a, **_k: None)
    assert retired == []
    assert (tmp_path / f'state/cloud_runs/{peer_id}/PLAN.json').is_file()
    synced = cells[3]['sync_state_to_drive'](
        tmp_path, drive_state, tmp_path / 'state/sweep_1000_progress_colab.json',
    )
    assert synced == 0
    assert not (drive_state / 'plans' / peer_id).exists()


def test_peer_plans_rel_validation(cells):
    assert cells[1]['validate_config'](cells[1])['PEER_PLANS_REL'] == 'batches/cloud_v7_plans'
    assert cells[1]['validate_config'](cells[1]['CONFIG'] | {'PEER_PLANS_REL': ''})['PEER_PLANS_REL'] == ''
    for bad in ('../escape', 'other/plans', 'batches/has space'):
        with pytest.raises(ValueError, match='PEER_PLANS_REL'):
            cells[1]['validate_config'](cells[1]['CONFIG'] | {'PEER_PLANS_REL': bad})


def test_run_sweep_handles_no_target_selected_and_stdout_errors(tmp_path, monkeypatch, capsys):
    from tools import run_sweep_1000 as sweep

    monkeypatch.setattr(sweep, 'ROOT', tmp_path)
    progress_file = tmp_path / 'state/sweep_1000_progress.json'
    monkeypatch.setattr(sweep, 'PROGRESS_PATH', progress_file)
    monkeypatch.setattr(
        sweep.subprocess, 'run',
        lambda *_a, **_k: SimpleNamespace(
            returncode=1,
            stdout='',
            stderr='no target selected for cycle sweep-1000-v7-b137; read docs/handbacks/cloud-0000000000000000/SELECTION.json\n',
        ),
    )
    rc = sweep.main(['--prefix', 'sweep-1000-v7-b', '--start-batch', '137', '--max-batches', '1',
                     '--progress-file', str(progress_file)])
    assert rc == 0
    out = capsys.readouterr().out
    assert 'Queue exhausted before sweep-1000-v7-b137' in out
    assert json.loads(progress_file.read_text(encoding='utf-8'))['batches'] == []

    # Stdout-only errors (such as preflight failed) are preserved in output and progress stderr_tail.
    monkeypatch.setattr(
        sweep.subprocess, 'run',
        lambda *_a, **_k: SimpleNamespace(
            returncode=1,
            stdout='preflight failed: [\'disk\']; see state/tier_cycles/b137/PREFLIGHT.json\n',
            stderr='',
        ),
    )
    rc_err = sweep.main(['--prefix', 'sweep-1000-v7-b', '--start-batch', '137', '--max-batches', '1',
                         '--progress-file', str(progress_file)])
    assert rc_err == 1
    out_err = capsys.readouterr().out
    assert 'preflight failed' in out_err
    saved = json.loads(progress_file.read_text(encoding='utf-8'))
    assert 'preflight failed' in saved['batches'][-1]['stderr_tail']


def test_retire_stale_cycle_clears_empty_and_shard_changed_plans(tmp_path, monkeypatch):
    from cygnus import cloud
    from tools import run_sweep_1000 as sweep

    c1, r1, _ = _seed_cycle(tmp_path, 'sweep-1000-v7-b137', 'cloud-1234567890abcdef')
    monkeypatch.setattr(cloud, 'load_plan', lambda _r, _p: {'id': 'cloud-1234567890abcdef', 'targets': {}})
    assert sweep._retire_stale_cycle(tmp_path, 'sweep-1000-v7-b137') is True
    assert not c1.exists() and not r1.exists()

    c2, r2, _ = _seed_cycle(tmp_path, 'sweep-1000-v7-b138', 'cloud-abcdef1234567890')
    monkeypatch.setattr(
        cloud, 'load_plan',
        lambda _r, _p: {
            'id': 'cloud-abcdef1234567890',
            'targets': {'toi-1': {}},
            'config': {'shard': {'index': 1, 'total': 2}},
        },
    )
    monkeypatch.setenv('CYGNUS_SHARD_INDEX', '2')
    monkeypatch.setenv('CYGNUS_SHARD_TOTAL', '4')
    assert sweep._retire_stale_cycle(tmp_path, 'sweep-1000-v7-b138') is True
    assert not c2.exists() and not r2.exists()


def test_push_site_branch_fetches_explicit_remote_tracking_ref(tmp_path, monkeypatch):
    import subprocess
    from tools import push_site_branch as psb

    remote = tmp_path / 'remote.git'
    subprocess.run(['git', 'init', '--bare', '-b', 'main', str(remote)], check=True, capture_output=True)
    seed = tmp_path / 'seed'
    subprocess.run(['git', 'clone', str(remote), str(seed)], check=True, capture_output=True)
    subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=seed, check=True)
    subprocess.run(['git', 'config', 'user.name', 'Test'], cwd=seed, check=True)
    (seed / 'README.md').write_text('main\n', encoding='utf-8')
    subprocess.run(['git', 'add', 'README.md'], cwd=seed, check=True)
    subprocess.run(['git', 'commit', '-m', 'init'], cwd=seed, check=True, capture_output=True)
    subprocess.run(['git', 'push', '-u', 'origin', 'main'], cwd=seed, check=True, capture_output=True)
    subprocess.run(['git', 'checkout', '--orphan', 'site'], cwd=seed, check=True, capture_output=True)
    subprocess.run(['git', 'rm', '-rf', '.'], cwd=seed, check=True, capture_output=True)
    (seed / 'README.md').write_text('site v1\n', encoding='utf-8')
    subprocess.run(['git', 'add', 'README.md'], cwd=seed, check=True)
    subprocess.run(['git', 'commit', '-m', 'site v1'], cwd=seed, check=True, capture_output=True)
    subprocess.run(['git', 'push', '-u', 'origin', 'site'], cwd=seed, check=True, capture_output=True)

    # Single-branch clone of main does not have origin/site mapped initially.
    clone = tmp_path / 'clone'
    subprocess.run(['git', 'clone', '--single-branch', '--branch', 'main', str(remote), str(clone)],
                   check=True, capture_output=True)
    subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=clone, check=True)
    subprocess.run(['git', 'config', 'user.name', 'Test'], cwd=clone, check=True)
    bundle = clone / 'build/pages'
    bundle.mkdir(parents=True)
    (bundle / 'index.html').write_text('<h1>site v2</h1>\n', encoding='utf-8')
    wf = clone / 'tools/site_branch/deploy-site.yml'
    wf.parent.mkdir(parents=True)
    wf.write_text('name: deploy\n', encoding='utf-8')

    monkeypatch.setattr(psb, 'ROOT', clone)
    monkeypatch.setattr(psb, 'BUNDLE', bundle)
    monkeypatch.setattr(psb, 'WORKFLOW', wf)
    assert psb.main([]) == 0
    log = subprocess.run(['git', '--git-dir', str(remote), 'log', '--oneline', 'site'],
                         check=True, capture_output=True, text=True).stdout.splitlines()
    assert len(log) == 2


def test_hlsp_flag_and_readout_across_rechecks(cells, tmp_path):
    cfg = cells[1]['validate_config'](cells[1]['CONFIG'] | {'MODE': 't2_triage', 'TRIAGE_USE_HLSP': False})
    argv = cells[3]['build_triage_argv'](tmp_path, tmp_path, cfg, tmp_path / 'db', [])
    assert '--no-hlsp' in argv
    with pytest.raises(ValueError, match='TRIAGE_USE_HLSP'):
        cells[1]['validate_config'](cfg | {'TRIAGE_USE_HLSP': 'False'})
    batches = []
    for index, tier in enumerate(('T2', 'T3', 'incomplete')):
        batches.append({'cycle': f't2-triage-v7-b0{index + 1}', 'elapsed_s': 1, 'counts': {tier: 1},
                        'targets': [{'tic': 101, 'slug': 'old-name', 'tier': tier}]})
    batches[-1]['diagnostics'] = {'tic:101': {'availability': 'not_tested', 'analyzed_sectors': 0}}
    file = tmp_path / 'progress.json'
    file.write_text(json.dumps({'batches': batches}))
    text = cells[4]['summarize_triage'](file)
    assert "Latest settled tier per identity {'T3': 1}" in text
    assert "Latest batch Stage B availability {'not_tested': 1}, sectors analyzed 0" in text


def test_mirror_checks_historical_held_receipt_digest(cells, tmp_path):
    cygnus, local = tmp_path / 'Cygnus', tmp_path / 'local'
    remote = cygnus / 'colab_runs/t2_triage_state'
    remote.mkdir(parents=True)
    local.mkdir()
    entries = []
    for batch, tier in (('t2-triage-v7-b01', 'T2'), ('t2-triage-v7-b02', 'T3')):
        target = {'tic': 101, 'batch': batch, 'tier': tier}
        rel = Path('reports', batch, 'tic-101', 'TRIAGE.json')
        source = local / rel
        source.parent.mkdir(parents=True)
        source.write_bytes(json.dumps({'target': target, 'note': 'frozen'}).encode())
        entries.append({'cycle': batch, 'target': target, 'result_sha256': hashlib.sha256(source.read_bytes()).hexdigest()})
    entries[1]['history'] = [entries[0]]
    ledger = {'schema': 'cygnus.t2_triage_ledger/1', 'targets': {'tic:101': entries[1]}, 'active': None}
    (local / 't2_triage_ledger.json').write_text(json.dumps(ledger))
    sync = cells[3]['sync_triage_to_drive']
    sync(local, remote, cygnus)
    rel = Path('reports/t2-triage-v7-b01/tic-101/TRIAGE.json')
    assert (remote / rel).read_bytes() == (local / rel).read_bytes()
    (local / rel).unlink()
    (remote / rel).write_text(json.dumps({'target': entries[0]['target'], 'note': 'modified'}))
    with pytest.raises(OSError, match='cannot verify'):
        sync(local, remote, cygnus)


def test_restore_first_drive_batch_discards_stale_uncommitted_progress(cells, tmp_path):
    repo, cygnus = tmp_path / 'repo', tmp_path / 'Cygnus'
    cfg = cells[1]['CONFIG']
    remote = cygnus / cfg['TRIAGE_STATE_REL']
    remote.mkdir(parents=True)
    local = repo / 'state/t2_triage'
    local.mkdir(parents=True)
    (local / 't2_triage_progress.json').write_text('{"batches": [{"cycle": "old-vm"}]}')
    ledger = {'schema': 'cygnus.t2_triage_ledger/1', 'targets': {}, 'active': None, 'checkpoint_progress': None}
    (remote / 't2_triage_ledger.json').write_text(json.dumps(ledger))
    cells[2]['restore_triage_state'](repo, cygnus, cfg)
    assert not (local / 't2_triage_progress.json').exists()


def test_spool_deliver_config_validation_and_argv_forwarding(cells, tmp_path):
    base = cells[1]['CONFIG']
    assert base['SPOOL_DELIVER'] is False
    argv_default = cells[3]['build_sweep_argv'](tmp_path, base, tmp_path / 'progress.json')
    assert '--spool-deliver' not in argv_default
    assert '--purge-handbacks' in argv_default

    spooled = cells[1]['validate_config'](base | {'SPOOL_DELIVER': True, 'PURGE_HANDBACKS': False})
    argv_spooled = cells[3]['build_sweep_argv'](tmp_path, spooled, tmp_path / 'progress.json')
    assert '--spool-deliver' in argv_spooled
    assert '--purge-handbacks' not in argv_spooled

    with pytest.raises(ValueError, match='SPOOL_DELIVER'):
        cells[1]['validate_config'](base | {'SPOOL_DELIVER': 'yes'})
    with pytest.raises(ValueError, match='SPOOL_DELIVER cannot be combined with PURGE_HANDBACKS'):
        cells[1]['validate_config'](base | {'SPOOL_DELIVER': True, 'PURGE_HANDBACKS': True})
