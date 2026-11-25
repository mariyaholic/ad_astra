import re
from collections.abc import Mapping
from pathlib import Path

REPO_URL = 'https://github.com/mariyaholic/ad_astra.git'
GIT_REF = 'main'
RECIPE = 'cloud/autopilot.yaml'
SCOUT = 'cloud/scout_pilot.yaml'
RUN_NAME = None
CACHE_PATH = 'colab_runs/cache/default'
WORKERS = 'auto'
DELIVER = 'drive'
CLEANUP = False
NOTEBOOK_REVISION = 'AUTOPILOT_WORKFLOW_REVISION'


def _is_relative_posix(value):
    return (
        isinstance(value, str)
        and not re.search(r'[:\\\x00-\x1f\x7f]', value)
        and all(part not in ('', '.', '..') for part in value.split('/'))
    )


def validate_config(cfg):
    """Return the validated options in a new dictionary."""
    if not isinstance(cfg, Mapping):
        raise ValueError('Configuration must be a mapping')  # noqa: TRY004
    config = {key: cfg.get(key) for key in (
        'REPO_URL', 'GIT_REF', 'RECIPE', 'SCOUT', 'RUN_NAME', 'CACHE_PATH',
        'WORKERS', 'DELIVER', 'CLEANUP',
    )}

    url = config['REPO_URL']
    if (not isinstance(url, str)
            or not re.fullmatch(r'https://github\.com/[A-Za-z0-9_-]+/[A-Za-z0-9._-]+/?', url)
            or url.rstrip('/').rsplit('/', 1)[-1] in ('.', '..')):
        raise ValueError('REPO_URL must be an HTTPS repository URL on github.com')

    ref = config['GIT_REF']
    if (not isinstance(ref, str) or not re.fullmatch(r'[A-Za-z0-9._/-]{1,80}', ref)
            or ref.startswith('-') or '..' in ref):
        raise ValueError('GIT_REF must be a safe Git branch, tag or commit')

    for key in ('RECIPE', 'SCOUT'):
        path = config[key]
        if key == 'SCOUT' and path is None:
            continue
        if not (_is_relative_posix(path) and path.startswith('cloud/') and path.endswith(('.yaml', '.yml'))):
            raise ValueError(f'{key} must be a relative YAML path under cloud/')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,100}', Path(config['RECIPE']).stem):
        raise ValueError('RECIPE filename stem must be a slug of up to 101 characters starting with a letter or digit')

    name = config['RUN_NAME']
    if name is not None and (not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', name)):
        raise ValueError('RUN_NAME must be None or a slug of up to 64 characters')

    cache = config['CACHE_PATH']
    if cache is not None and (not _is_relative_posix(cache) or re.search(r'\s', cache) or cache == 'Cygnus'
                              or any(part.startswith('-') for part in cache.split('/'))):
        raise ValueError('CACHE_PATH must be None or a relative path inside Cygnus/ without whitespace or dash-prefixed segments')

    workers = config['WORKERS']
    if workers != 'auto' and not (type(workers) is int and 1 <= workers <= 8):
        raise ValueError('WORKERS must be auto or an integer from 1 to 8')
    if config['DELIVER'] not in ('drive', 'auto', 'git'):
        raise ValueError('DELIVER must be drive, auto or git')
    if not isinstance(config['CLEANUP'], bool):
        raise ValueError('CLEANUP must be a boolean')  # noqa: TRY004
    return config


CONFIG = validate_config(globals())
