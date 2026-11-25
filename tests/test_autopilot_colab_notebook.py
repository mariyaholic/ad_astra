"""Offline tests for the generated tier-auto launcher and its cell helpers."""
from __future__ import annotations

import hashlib
import json
import os
import re
import runpy
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock, call

import pytest

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = ROOT / 'notebooks/cygnus_autopilot_colab.ipynb'
PARTS = ROOT / 'notebooks/autopilot'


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
    build = runpy.run_path(str(ROOT / 'tools/build_autopilot_colab_notebook.py'))['build']
    output = tmp_path / NOTEBOOK.name
    build(output)
    assert output.read_bytes() == NOTEBOOK.read_bytes()

    parts = sorted(PARTS.glob('*.py'))
    assert len(parts) == 4
    payloads = [part.read_bytes().replace(b'\r\n', b'\n').replace(b'\r', b'\n') for part in parts]
    revision = notebook['metadata']['cygnus']['revision']
    assert re.fullmatch(r'autopilot-v1-[0-9a-f]{12}', revision)
    assert revision == 'autopilot-v1-' + hashlib.sha256(b''.join(payloads)).hexdigest()[:12]
    assert notebook['metadata']['cygnus']['kind'] == 'autopilot'
    for number, payload in enumerate(payloads, 1):
        assert cell_source(notebook, number) == payload.decode().replace('AUTOPILOT_WORKFLOW_REVISION', revision)


def test_every_code_cell_compiles(notebook):
    code_cells = [cell for cell in notebook['cells'] if cell['cell_type'] == 'code']
    assert len(code_cells) == 4
    for cell in code_cells:
        compile(''.join(cell['source']), cell['id'], 'exec')


def test_validate_config_accepts_defaults(cells):
    config = cells[1]
    assert config['validate_config'](config) == {
        'REPO_URL': 'https://github.com/mariyaholic/ad_astra.git',
        'GIT_REF': 'main', 'RECIPE': 'cloud/autopilot.yaml', 'SCOUT': 'cloud/scout_pilot.yaml',
        'RUN_NAME': None, 'CACHE_PATH': 'colab_runs/cache/default', 'WORKERS': 'auto', 'DELIVER': 'drive',
        'CLEANUP': False,
    }
    overrides = {'GIT_REF': 'refs/tags/v1.0', 'RECIPE': 'cloud/nested/example.yml', 'SCOUT': None,
                 'RUN_NAME': 'run_1.2', 'CACHE_PATH': None, 'WORKERS': 8, 'DELIVER': 'auto', 'CLEANUP': True}
    assert config['validate_config'](config['CONFIG'] | overrides) == config['CONFIG'] | overrides


@pytest.mark.parametrize(('key', 'value'), [
    ('REPO_URL', 'http://github.com/example/repo.git'),
    ('REPO_URL', 'https://github.com.evil.test/example/repo.git'),
    ('REPO_URL', 'https://github.com@evil.test/example/repo.git'),
    ('REPO_URL', 'https://github.com/example/my repo.git'),
    ('REPO_URL', 'https://github.com/example/repo;echo'),
    ('REPO_URL', 'https://github.com/example/$(echo).git'),
    ('GIT_REF', '-main'), ('GIT_REF', 'feature/../main'), ('GIT_REF', 'main\n'), ('GIT_REF', 'a' * 81),
    ('RECIPE', 'cloud/../outside.yaml'), ('RECIPE', '/cloud/main.yaml'),
    ('RECIPE', 'other/main.yaml'), ('RECIPE', 'cloud/main.toml'), ('RECIPE', 'cloud/a\\b.yaml'),
    ('RECIPE', 'cloud/_bad.yaml'), ('RECIPE', f"cloud/{'a' * 102}.yaml"),
    ('SCOUT', 'cloud/../outside.yml'), ('SCOUT', '/cloud/main.yml'), ('SCOUT', 'cloud/a:b.yaml'),
    ('CACHE_PATH', 'cache/../outside'), ('CACHE_PATH', '/cache/default'),
    ('CACHE_PATH', 'cache\\default'), ('CACHE_PATH', 'C:cache'), ('CACHE_PATH', 'cache/with spaces'),
    ('CACHE_PATH', '--help'), ('CACHE_PATH', '-x'), ('CACHE_PATH', 'colab_runs/-cache/default'),
    ('WORKERS', True), ('WORKERS', False), ('WORKERS', 0), ('WORKERS', 9),
    ('WORKERS', '4'), ('WORKERS', 2.0), ('DELIVER', 'upload'),
    ('RUN_NAME', '-run'), ('RUN_NAME', 'a/b'), ('RUN_NAME', 'a' * 65), ('CLEANUP', 1),
])
def test_validate_config_rejects_invalid_values(cells, key, value):
    with pytest.raises(ValueError, match=key):
        cells[1]['validate_config'](cells[1]['CONFIG'] | {key: value})


def test_full_tier_argv(cells, tmp_path):
    config = cells[1]['CONFIG'] | {'RUN_NAME': 'pilot-1', 'WORKERS': 4, 'CLEANUP': True}
    assert cells[3]['build_tier_auto_argv'](tmp_path, config) == [
        str(tmp_path / '.venv/bin/python'), '-m', 'cygnus.tier', 'auto', 'cloud/autopilot.yaml',
        '--env', 'colab', '--deliver', 'drive', '--workers', '4', '--scout', 'cloud/scout_pilot.yaml',
        '--name', 'pilot-1', '--pull-cache', 'colab_runs/cache/default',
        '--push-cache', 'colab_runs/cache/default', '--cleanup',
    ]


def test_minimal_tier_argv(cells, tmp_path):
    config = cells[1]['CONFIG'] | {'SCOUT': None, 'CACHE_PATH': None, 'DELIVER': 'git'}
    repo = tmp_path / 'checkout with spaces'
    assert cells[3]['build_tier_auto_argv'](repo, config) == [
        str(repo / '.venv/bin/python'), '-m', 'cygnus.tier', 'auto', 'cloud/autopilot.yaml',
        '--env', 'colab', '--deliver', 'git', '--workers', 'auto', '--no-cleanup',
    ]


def test_check_drive_cygnus_uses_existing_directory(cells, tmp_path):
    check = cells[2]['check_drive_cygnus']
    with pytest.raises(FileNotFoundError, match='Cygnus/'):
        check(tmp_path)
    cygnus = tmp_path / 'Cygnus'
    assert not cygnus.exists()
    cygnus.mkdir()
    assert check(tmp_path) == cygnus


def test_check_drive_cygnus_rejects_escaped_directory(cells, tmp_path):
    my_drive = tmp_path / 'MyDrive'
    my_drive.mkdir()
    outside = tmp_path / 'outside'
    outside.mkdir()
    (my_drive / 'Cygnus').symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match='Cygnus/'):
        cells[2]['check_drive_cygnus'](my_drive)


def test_ensure_checkout_clones_or_refreshes(cells, tmp_path):
    checkout = cells[2]['ensure_checkout']
    url = cells[1]['REPO_URL']
    commands = [call(['git', 'fetch', '--no-tags', '--', 'origin', 'main'], cwd=tmp_path, check=False),
                call(['git', 'checkout', '--detach', 'FETCH_HEAD'], cwd=tmp_path, check=True)]
    run = Mock(return_value=subprocess.CompletedProcess([], 0, stdout=url + '\n'))
    assert checkout(tmp_path, url, 'main', run=run) == tmp_path
    assert run.call_args_list == [call(['git', 'clone', '--no-checkout', '--', url, str(tmp_path)], check=True),
                                  *commands]

    (tmp_path / '.git').mkdir()
    run.reset_mock()
    run.side_effect = [subprocess.CompletedProcess([], 0, stdout=url + '\n'),
                       subprocess.CompletedProcess([], 0, stdout=''),
                       subprocess.CompletedProcess([], 0), subprocess.CompletedProcess([], 0)]
    origin_call = call(['git', 'remote', 'get-url', 'origin'], cwd=tmp_path, check=True,
                       capture_output=True, text=True)
    status_call = call(['git', 'status', '--porcelain', '--untracked-files=no'], cwd=tmp_path, check=True,
                       capture_output=True, text=True)
    assert checkout(tmp_path, url, 'main', run=run) == tmp_path
    assert run.call_args_list == [origin_call, status_call, *commands]

    run.reset_mock()
    run.side_effect = None
    with pytest.raises(ValueError, match='different origin'):
        checkout(tmp_path, 'https://github.com/example/other.git', 'main', run=run)
    assert run.call_args_list == [origin_call]


@pytest.mark.parametrize('switching', [True, False])
def test_ensure_checkout_refuses_to_switch_with_tracked_changes(cells, tmp_path, switching):
    (tmp_path / '.git').mkdir()
    url = cells[1]['REPO_URL']
    current = 'a' * 40
    selected = 'b' * 40 if switching else current
    run = Mock(side_effect=[
        subprocess.CompletedProcess([], 0, stdout=url + '\n'),
        subprocess.CompletedProcess([], 0, stdout=' M docs/STATUS.md\n'),
        subprocess.CompletedProcess([], 0),
        subprocess.CompletedProcess([], 0, stdout=f'{current}\n{selected}\n'),
        subprocess.CompletedProcess([], 0),
    ])
    checkout = cells[2]['ensure_checkout']
    if switching:
        with pytest.raises(RuntimeError, match='Start a fresh Colab runtime or clean the checkout before switching GIT_REF'):
            checkout(tmp_path, url, 'main', run=run)
        assert run.call_count == 4
    else:
        assert checkout(tmp_path, url, 'main', run=run) == tmp_path
        assert run.call_args == call(['git', 'checkout', '--detach', 'FETCH_HEAD'], cwd=tmp_path, check=True)


def test_ensure_checkout_falls_back_to_local_short_sha(cells, tmp_path):
    (tmp_path / '.git').mkdir()
    url = cells[1]['REPO_URL']
    commit = '123abcd' + '0' * 33
    short_sha = commit[:7]
    fetch = ['git', 'fetch', '--no-tags', '--', 'origin', short_sha]
    verify = ['git', 'rev-parse', '--verify', f'{short_sha}^{{commit}}']
    run = Mock(side_effect=[
        subprocess.CompletedProcess([], 0, stdout=url + '\n'),
        subprocess.CompletedProcess([], 0, stdout=''),
        subprocess.CompletedProcess(fetch, 128),
        subprocess.CompletedProcess(verify, 0, stdout=commit + '\n'),
        subprocess.CompletedProcess([], 0),
    ])
    assert cells[2]['ensure_checkout'](tmp_path, url, short_sha, run=run) == tmp_path
    assert run.call_args_list[2:] == [
        call(fetch, cwd=tmp_path, check=False),
        call(verify, cwd=tmp_path, check=False, capture_output=True, text=True),
        call(['git', 'checkout', '--detach', commit], cwd=tmp_path, check=True),
    ]


def test_run_setup_invokes_native_tools(cells, tmp_path):
    run = Mock()
    cells[2]['run_setup'](tmp_path, run=run)
    assert run.call_args_list == [
        call([sys.executable, 'tools/setup_cloud.py', '--ensure'], cwd=tmp_path, check=True),
        call(['.venv/bin/python', '-m', 'cygnus.tier', 'env'], cwd=tmp_path, check=True),
        call(['.venv/bin/python', '-m', 'cygnus.storage', 'where'], cwd=tmp_path, check=True),
    ]


@pytest.mark.parametrize(('code', 'status'), [(0, 'delivered'), (75, 'transient_retryable'), (1, 'blocked')])
def test_interpret_exit_code(cells, code, status):
    assert cells[3]['interpret_exit_code'](code) == {'exit_code': code, 'status': status}


def test_load_cycle_summary(cells, tmp_path):
    load = cells[4]['load_cycle_summary']
    base = tmp_path / 'state/tier_cycles'
    hid = 'cloud-0123456789abcdef'
    capsule = f'docs/handbacks/{hid}'
    handback = tmp_path / capsule / 'HANDBACK.json'
    handback.parent.mkdir(parents=True)
    handback.write_text(json.dumps({'id': hid, 'targets': {
        'toi-1-01': {'status': 'completed'}, 'toi-2-01': {'status': 'incomplete'},
    }}), encoding='utf-8')
    steps = {'plan': {'state': 'done'}, 'run': {'state': 'partial', 'failure': {'retryable': True}},
             'report': {'state': 'done', 'capsule': capsule},
             'deliver': {'state': 'done', 'location': f'colab_runs/{hid}-partial-a2', 'ingest': {'id': hid}},
             'cleanup': {'state': 'skipped'}}
    # Native runs use CYCLE.json; the reader also accepts the lowercase filename.
    older = base / 'older' / 'cycle.json'
    older.parent.mkdir(parents=True)
    older.write_text(json.dumps({'name': 'older', 'steps': {'preflight': {'state': 'blocked'}}}), encoding='utf-8')
    current = base / 'pilot' / 'CYCLE.json'
    current.parent.mkdir()
    current.write_text(json.dumps({'name': 'pilot', 'steps': steps}), encoding='utf-8')
    os.utime(older, (1, 1))
    os.utime(current, (2, 2))

    assert load(tmp_path) == load(tmp_path, 'pilot') == {
        'cycle_name': 'pilot', 'exit_state': 'transient_retryable',
        'steps_completed': ['plan', 'report', 'deliver'],
        'step_states': {key: row['state'] for key, row in steps.items()},
        'handback_id': hid, 'drive_location': f'colab_runs/{hid}-partial-a2',
        'incomplete_targets': ['toi-2-01'],
        'evidence_reminder': 'Automated runs never promote evidence above Unverified lead.',
    }
    assert load(tmp_path, 'older')['exit_state'] == 'blocked'
    assert load(tmp_path, 'missing') is None


def test_load_cycle_summary_without_directory(cells, tmp_path):
    assert cells[4]['load_cycle_summary'](tmp_path) is None


@pytest.mark.parametrize('previous_delivery', [False, True])
def test_live_readout_keeps_a_blocked_exit_and_uses_the_matching_cycle(
    notebook, cells, tmp_path, monkeypatch, capsys, previous_delivery,
):
    config = cells[1]['CONFIG'] | {'SCOUT': None, 'CACHE_PATH': None}
    recipe = tmp_path / config['RECIPE']
    recipe.parent.mkdir()
    recipe.write_bytes(b'limit: 1\n')
    digest = hashlib.sha256(recipe.read_bytes()).hexdigest()[:10]
    cycle_name = f'autopilot-{digest}'
    base = tmp_path / 'state/tier_cycles'
    location = 'colab_runs/earlier-handback'
    for name in (cycle_name, 'other'):
        receipt = base / name / 'CYCLE.json'
        receipt.parent.mkdir(parents=True)
        steps = {'deliver': {'state': 'done', 'location': location}} if previous_delivery else {}
        receipt.write_text(json.dumps({'name': name, 'steps': steps}), encoding='utf-8')
    run = Mock(return_value=subprocess.CompletedProcess([], 1))
    monkeypatch.setattr(subprocess, 'run', run)
    monkeypatch.setenv('CYGNUS_DRIVE', 'ignored:Cygnus')
    drive = tmp_path / 'Cygnus'
    namespace = {'__name__': '__main__', 'CONFIG': config, 'REPO_DIR': tmp_path,
                 'check_drive_cygnus': lambda: drive}
    exec(cell_source(notebook, 3), namespace)  # noqa: S102
    with pytest.raises(RuntimeError, match='blocked with exit code 1'):
        exec(cell_source(notebook, 4), namespace)  # noqa: S102

    readout = namespace['READOUT']
    assert readout['cycle_name'] == cycle_name
    assert readout['exit_state'] == 'blocked'
    assert readout.get('stale_previous_delivery', False) is previous_delivery
    assert os.environ['CYGNUS_DRIVE'] == str(drive)
    output = capsys.readouterr().out
    assert 'Unverified lead' in output
    assert ('The saved handback belongs to an earlier completed cycle.' in output) is previous_delivery
    if previous_delivery:
        assert readout['drive_location'] == location
        assert '--ingest' not in output
    run.assert_called_once_with(cells[3]['build_tier_auto_argv'](tmp_path, config), cwd=tmp_path, check=False)
