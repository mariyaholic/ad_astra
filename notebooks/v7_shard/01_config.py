import re
from collections.abc import Mapping
from pathlib import Path

MODE = "sweep"  # Set to "t2_triage" to follow up completed handbacks.
TRIAGE_BATCH_SIZE = 20
TRIAGE_MAX_BATCHES = 0  # 0 drains the available inventory once.
TRIAGE_WORKERS = 6
TRIAGE_RUN_PRF = True  # Download and purge an event TPF when a calibrated fit is warranted.
TRIAGE_EXHAUSTIVE = True  # Consider every unresolved defining dip for Stage B. Stage C checks eligible discovery pixels and Gaia neighbors.
TRIAGE_USE_HLSP = True  # Search MAST for FFI light curves when the local index has no unused sector.
TRIAGE_MAX_HELD_OUT_SECTORS = 12
TRIAGE_STATE_REL = "colab_runs/t2_triage_state"
TRIAGE_HANDBACKS_RELS = ["batches", "handbacks", "colab_runs/shard1_state/handbacks", "colab_runs/swarm2_state/handbacks"]
TRIAGE_SPOC_LAST_SECTOR = 108  # Build the local index through this sector only if a reusable DB is unavailable.
TRIAGE_LIVE_INGEST = False  # Also write peer snapshots under Cygnus/live_ingest/ when enabled.
TRIAGE_REVET_DISCOVERY = True
TRIAGE_USE_TESSCUT = True
TRIAGE_USE_EXTERNAL_ARCHIVES = True

REPO_URL = 'https://github.com/mariyaholic/ad_astra.git'
GIT_REF = 'main'
RECIPE = 'cloud/sweep_2000_batch.yaml'  # Swarm 2 queue: campaigns/tess-sweep-2000 (swarm 1 used cloud/sweep_1000_batch.yaml)
PREFIX = 'sweep-1000-v7-b'  # The live relay accepts only this cycle form; swarm 2 is told apart by its batch range
SHARD = '0/1'  # Colab runs the whole swarm 2 queue
START_BATCH = 501  # Swarm 2 batches b501 onward; swarm 1 used b01-b25 (cloud) and b101-b170 (Colab)
TARGET_GOAL = 2000
MAX_BATCHES_PER_SESSION = 0  # 0 = run until shard queue is exhausted or Colab disconnects
WORKERS = 2
DELIVER = 'drive'
SPOOL_DELIVER = False  # Set True (with PURGE_HANDBACKS = False) to queue capsules locally for a separate spool-drain worker
PURGE_HANDBACKS = True
OUTAGE_BACKOFF_S = 120
MAX_CONSECUTIVE_OUTAGES = 5
DRIVE_STATE_REL = 'colab_runs/swarm2_state'  # Fresh progress for the 2,000 quota; swarm 1 state stays in colab_runs/shard1_state
PEER_PLANS_REL = 'batches/cloud_v7_plans'  # Optional read-only peer PLAN.json folder under Cygnus/ (empty to disable)
CYGNUS_FOLDER_ID = 'CYGNUS_SHARED_FOLDER_ID'
LIVE_RELAY_URL = 'https://d6c4b80a4762861813d7.agent37.app/ingest'
LIVE_RELAY_PEER = 'colab-shard1'
LIVE_RELAY_TOKEN = ''  # Optional; leave blank to read Colab Secret CYGNUS_LIVE_INGEST_TOKEN or Drive live_ingest_token.txt
LIVE_RELAY_INTERVAL_S = 5
NOTEBOOK_REVISION = 'V7_SHARD_WORKFLOW_REVISION'


def _is_relative_posix(value):
    return (
        isinstance(value, str)
        and not re.search(r'[:\\\x00-\x1f\x7f]', value)
        and all(part not in ('', '.', '..') for part in value.split('/'))
    )


def _validate_sweep_config(config):
    recipe = config['RECIPE']
    if not (_is_relative_posix(recipe) and recipe.startswith('cloud/') and recipe.endswith(('.yaml', '.yml'))):
        raise ValueError('RECIPE must be a relative YAML path under cloud/')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,100}', Path(recipe).stem):
        raise ValueError('RECIPE filename stem must be a valid slug')

    prefix = config['PREFIX']
    if not isinstance(prefix, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,48}', prefix):
        raise ValueError('PREFIX must be a slug starting with a letter or digit')

    shard = config['SHARD']
    match = re.fullmatch(r'([0-9]+)/([0-9]+)', shard) if isinstance(shard, str) else None
    if not match:
        raise ValueError('SHARD must be formatted as INDEX/TOTAL (for example 1/2)')
    shard_idx, shard_total = int(match.group(1)), int(match.group(2))
    if not (1 <= shard_total <= 64 and 0 <= shard_idx < shard_total):
        raise ValueError('SHARD requires 1 <= TOTAL <= 64 and 0 <= INDEX < TOTAL')

    if type(config['START_BATCH']) is not int or config['START_BATCH'] < 1:
        raise ValueError('START_BATCH must be an integer >= 1')
    if type(config['TARGET_GOAL']) is not int or config['TARGET_GOAL'] < 1:
        raise ValueError('TARGET_GOAL must be an integer >= 1')
    if type(config['MAX_BATCHES_PER_SESSION']) is not int or config['MAX_BATCHES_PER_SESSION'] < 0:
        raise ValueError('MAX_BATCHES_PER_SESSION must be an integer >= 0')
    if type(config['WORKERS']) is not int or not 1 <= config['WORKERS'] <= 8:
        raise ValueError('WORKERS must be an integer from 1 to 8')
    if config['DELIVER'] not in ('drive', 'auto', 'git'):
        raise ValueError('DELIVER must be drive, auto or git')
    if not isinstance(config['SPOOL_DELIVER'], bool):
        raise ValueError('SPOOL_DELIVER must be a boolean')  # noqa: TRY004
    if not isinstance(config['PURGE_HANDBACKS'], bool):
        raise ValueError('PURGE_HANDBACKS must be a boolean')  # noqa: TRY004
    if config['SPOOL_DELIVER'] and config['PURGE_HANDBACKS']:
        raise ValueError('SPOOL_DELIVER cannot be combined with PURGE_HANDBACKS')
    if type(config['OUTAGE_BACKOFF_S']) is not int or config['OUTAGE_BACKOFF_S'] < 0:
        raise ValueError('OUTAGE_BACKOFF_S must be an integer >= 0')
    if type(config['MAX_CONSECUTIVE_OUTAGES']) is not int or config['MAX_CONSECUTIVE_OUTAGES'] < 1:
        raise ValueError('MAX_CONSECUTIVE_OUTAGES must be an integer >= 1')

    peer_rel = config['PEER_PLANS_REL']
    if peer_rel is None:
        peer_rel = ''
        config['PEER_PLANS_REL'] = ''
    if not isinstance(peer_rel, str):
        raise ValueError('PEER_PLANS_REL must be empty or a relative path under batches/, handbacks/, or colab_runs/')
    if peer_rel and (
            not _is_relative_posix(peer_rel)
            or not peer_rel.startswith(('batches/', 'handbacks/', 'colab_runs/'))
            or re.search(r'\s', peer_rel)
            or any(part.startswith('-') for part in peer_rel.split('/'))):
        raise ValueError('PEER_PLANS_REL must be empty or a relative path under batches/, handbacks/, or colab_runs/')

    relay_peer = config['LIVE_RELAY_PEER']
    if not isinstance(relay_peer, str) or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,23}', relay_peer):
        raise ValueError('LIVE_RELAY_PEER must be a lowercase slug of 1-24 characters')


def validate_config(cfg):
    """Validate the shared settings and the options for the selected mode."""
    if not isinstance(cfg, Mapping):
        raise ValueError('Configuration must be a mapping')  # noqa: TRY004
    keys = (
        'REPO_URL', 'GIT_REF', 'RECIPE', 'PREFIX', 'SHARD', 'START_BATCH',
        'TARGET_GOAL', 'MAX_BATCHES_PER_SESSION', 'WORKERS', 'DELIVER',
        'PURGE_HANDBACKS', 'OUTAGE_BACKOFF_S', 'MAX_CONSECUTIVE_OUTAGES',
        'DRIVE_STATE_REL', 'PEER_PLANS_REL', 'CYGNUS_FOLDER_ID', 'LIVE_RELAY_URL',
        'LIVE_RELAY_PEER', 'LIVE_RELAY_TOKEN', 'LIVE_RELAY_INTERVAL_S',
    )
    config = {key: cfg.get(key) for key in keys}
    config['SPOOL_DELIVER'] = cfg.get('SPOOL_DELIVER', False)

    mode = cfg.get('MODE', 'sweep')
    if mode not in ('sweep', 't2_triage'):
        raise ValueError('MODE must be sweep or t2_triage')
    config['MODE'] = mode

    url = config['REPO_URL']
    if (not isinstance(url, str)
            or not re.fullmatch(r'https://(?:gitlab|github)\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9._-]+/?', url)
            or url.rstrip('/').rsplit('/', 1)[-1] in ('.', '..')):
        raise ValueError('REPO_URL must be an HTTPS repository URL on gitlab.com or github.com')

    ref = config['GIT_REF']
    if (not isinstance(ref, str) or not re.fullmatch(r'[A-Za-z0-9._/-]{1,80}', ref)
            or ref.startswith('-') or '..' in ref):
        raise ValueError('GIT_REF must be a safe Git branch, tag or commit')

    state_rel = config['DRIVE_STATE_REL']
    if (not _is_relative_posix(state_rel) or not state_rel.startswith('colab_runs/')
            or re.search(r'\s', state_rel)
            or any(part.startswith('-') for part in state_rel.split('/'))):
        raise ValueError('DRIVE_STATE_REL must be a relative path under colab_runs/')

    folder_id = config['CYGNUS_FOLDER_ID']
    if not isinstance(folder_id, str) or (folder_id and not re.fullmatch(r'[A-Za-z0-9_-]{8,128}', folder_id)):
        raise ValueError('CYGNUS_FOLDER_ID must be empty or a valid Drive folder ID')

    relay_url = config['LIVE_RELAY_URL']
    if not isinstance(relay_url, str) or (relay_url and not re.fullmatch(r'https://[A-Za-z0-9._-]+(?::[0-9]{1,5})?/[A-Za-z0-9._/-]+', relay_url)):
        raise ValueError('LIVE_RELAY_URL must be empty or an HTTPS URL')

    relay_token = config['LIVE_RELAY_TOKEN']
    if not isinstance(relay_token, str) or (relay_token and (len(relay_token) < 16 or re.search(r'\s', relay_token))):
        raise ValueError('LIVE_RELAY_TOKEN must be empty or >= 16 non-whitespace characters')

    if type(config['LIVE_RELAY_INTERVAL_S']) is not int or not 2 <= config['LIVE_RELAY_INTERVAL_S'] <= 300:
        raise ValueError('LIVE_RELAY_INTERVAL_S must be an integer from 2 to 300')

    triage_keys = (
        'TRIAGE_BATCH_SIZE', 'TRIAGE_MAX_BATCHES', 'TRIAGE_WORKERS', 'TRIAGE_RUN_PRF',
        'TRIAGE_EXHAUSTIVE', 'TRIAGE_USE_HLSP', 'TRIAGE_MAX_HELD_OUT_SECTORS', 'TRIAGE_STATE_REL',
        'TRIAGE_HANDBACKS_RELS', 'TRIAGE_SPOC_LAST_SECTOR', 'TRIAGE_LIVE_INGEST',
        'TRIAGE_REVET_DISCOVERY', 'TRIAGE_USE_TESSCUT', 'TRIAGE_USE_EXTERNAL_ARCHIVES',
    )
    for key in triage_keys:
        config[key] = cfg.get(key, globals()[key])
    if mode == 'sweep':
        _validate_sweep_config(config)
        return config

    for key, low, high in (
        ('TRIAGE_BATCH_SIZE', 1, 10000), ('TRIAGE_MAX_BATCHES', 0, 10000), ('TRIAGE_WORKERS', 1, 16),
        ('TRIAGE_MAX_HELD_OUT_SECTORS', 0, 60), ('TRIAGE_SPOC_LAST_SECTOR', 1, 9999),
    ):
        if type(config[key]) is not int or not low <= config[key] <= high:
            raise ValueError(f'{key} must be an integer from {low} to {high}')
    for key in (
        'TRIAGE_RUN_PRF', 'TRIAGE_EXHAUSTIVE', 'TRIAGE_USE_HLSP', 'TRIAGE_LIVE_INGEST',
        'TRIAGE_REVET_DISCOVERY', 'TRIAGE_USE_TESSCUT', 'TRIAGE_USE_EXTERNAL_ARCHIVES',
    ):
        if type(config[key]) is not bool:
            raise ValueError(f'{key} must be a boolean')
    if not _is_relative_posix(config['TRIAGE_STATE_REL']) or not config['TRIAGE_STATE_REL'].startswith('colab_runs/'):
        raise ValueError('TRIAGE_STATE_REL must be a relative path under colab_runs/')
    handbacks = config['TRIAGE_HANDBACKS_RELS']
    if not isinstance(handbacks, (list, tuple)) or not all(_is_relative_posix(rel) for rel in handbacks):
        raise ValueError('TRIAGE_HANDBACKS_RELS must contain paths relative to Cygnus/')
    config['TRIAGE_HANDBACKS_RELS'] = list(handbacks)

    return config


CONFIG = validate_config(globals())
