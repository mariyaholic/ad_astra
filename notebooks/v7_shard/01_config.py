import re
from collections.abc import Mapping
from pathlib import Path

REPO_URL = 'https://gitlab.com/mariyaholic-group/ad_astra.git'
GIT_REF = 'main'
RECIPE = 'cloud/sweep_1000_batch.yaml'
PREFIX = 'sweep-1000-v7-b'
SHARD = '1/2'
START_BATCH = 101
TARGET_GOAL = 2000
MAX_BATCHES_PER_SESSION = 0  # 0 = run until shard queue is exhausted or Colab disconnects
WORKERS = 2
DELIVER = 'drive'
PURGE_HANDBACKS = True
OUTAGE_BACKOFF_S = 120
MAX_CONSECUTIVE_OUTAGES = 5
DRIVE_STATE_REL = 'colab_runs/shard1_state'
CYGNUS_FOLDER_ID = 'CYGNUS_SHARED_FOLDER_ID'
NOTEBOOK_REVISION = 'V7_SHARD_WORKFLOW_REVISION'


def _is_relative_posix(value):
    return (
        isinstance(value, str)
        and not re.search(r'[:\\\x00-\x1f\x7f]', value)
        and all(part not in ('', '.', '..') for part in value.split('/'))
    )


def validate_config(cfg):
    """Return the validated shard runner options in a new dictionary."""
    if not isinstance(cfg, Mapping):
        raise ValueError('Configuration must be a mapping')  # noqa: TRY004
    keys = (
        'REPO_URL', 'GIT_REF', 'RECIPE', 'PREFIX', 'SHARD', 'START_BATCH',
        'TARGET_GOAL', 'MAX_BATCHES_PER_SESSION', 'WORKERS', 'DELIVER',
        'PURGE_HANDBACKS', 'OUTAGE_BACKOFF_S', 'MAX_CONSECUTIVE_OUTAGES',
        'DRIVE_STATE_REL', 'CYGNUS_FOLDER_ID',
    )
    config = {key: cfg.get(key) for key in keys}

    url = config['REPO_URL']
    if (not isinstance(url, str)
            or not re.fullmatch(r'https://(?:gitlab|github)\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9._-]+/?', url)
            or url.rstrip('/').rsplit('/', 1)[-1] in ('.', '..')):
        raise ValueError('REPO_URL must be an HTTPS repository URL on gitlab.com or github.com')

    ref = config['GIT_REF']
    if (not isinstance(ref, str) or not re.fullmatch(r'[A-Za-z0-9._/-]{1,80}', ref)
            or ref.startswith('-') or '..' in ref):
        raise ValueError('GIT_REF must be a safe Git branch, tag or commit')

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
    if not isinstance(config['PURGE_HANDBACKS'], bool):
        raise ValueError('PURGE_HANDBACKS must be a boolean')  # noqa: TRY004
    if type(config['OUTAGE_BACKOFF_S']) is not int or config['OUTAGE_BACKOFF_S'] < 0:
        raise ValueError('OUTAGE_BACKOFF_S must be an integer >= 0')
    if type(config['MAX_CONSECUTIVE_OUTAGES']) is not int or config['MAX_CONSECUTIVE_OUTAGES'] < 1:
        raise ValueError('MAX_CONSECUTIVE_OUTAGES must be an integer >= 1')

    state_rel = config['DRIVE_STATE_REL']
    if (not _is_relative_posix(state_rel) or not state_rel.startswith('colab_runs/')
            or re.search(r'\s', state_rel)
            or any(part.startswith('-') for part in state_rel.split('/'))):
        raise ValueError('DRIVE_STATE_REL must be a relative path under colab_runs/')

    folder_id = config['CYGNUS_FOLDER_ID']
    if not isinstance(folder_id, str) or (folder_id and not re.fullmatch(r'[A-Za-z0-9_-]{8,128}', folder_id)):
        raise ValueError('CYGNUS_FOLDER_ID must be empty or a valid Drive folder ID')

    return config


CONFIG = validate_config(globals())
