"""Central configuration resolution for Value Investing Pro.

Precedence for every value: explicit CLI argument > environment variable >
local config file > default. Config file path itself resolves as:
explicit ``--config`` > ``VIP_CONFIG`` environment variable > default
``~/.value-investing-pro/config.json``.

The local config file is a small JSON object supporting ``db_path`` and
``log_level``. Secrets such as ``TUSHARE_TOKEN`` are read from the environment
only and are never written to config, outputs or logs. Resolving configuration
never creates directories or files.
"""
from dataclasses import dataclass
import json
import os
from pathlib import Path

DEFAULT_DATA_DIRNAME = '.value-investing-pro'
DEFAULT_DB_FILENAME = 'research.sqlite3'
DEFAULT_CONFIG_FILENAME = 'config.json'
DEFAULT_LOG_LEVEL = 'INFO'
ALLOWED_LOG_LEVELS = ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL')
CONFIG_KEYS = ('db_path', 'log_level')


@dataclass(frozen=True)
class Config:
    db_path: str
    log_level: str
    config_path: str
    config_file_loaded: bool


def default_data_dir():
    return Path.home() / DEFAULT_DATA_DIRNAME


def default_db():
    """Backward-compatible default database path."""
    return str(default_data_dir() / DEFAULT_DB_FILENAME)


def default_config_path():
    return default_data_dir() / DEFAULT_CONFIG_FILENAME


def _expand(path, base=None):
    p = Path(str(path)).expanduser()
    if not p.is_absolute() and base is not None:
        p = Path(base) / p
    return str(p)


def _load_file(path, explicit):
    p = Path(path).expanduser()
    if not p.exists():
        if explicit:
            raise ValueError(f'config file not found: {p}')
        return {}
    if not p.is_file():
        raise ValueError(f'config path is not a file: {p}')
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ValueError(f'config file unreadable or invalid JSON: {p}: {exc}') from None
    if not isinstance(data, dict):
        raise ValueError(f'config file must contain a JSON object: {p}')
    unknown = sorted(set(data) - set(CONFIG_KEYS))
    if unknown:
        raise ValueError(f'config file has unsupported keys {unknown}: {p} (secrets must use environment variables)')
    return data


def resolve_config(db=None, log_level=None, config_path=None, env=None):
    """Resolve configuration using CLI > env > config file > default precedence."""
    env = os.environ if env is None else env
    explicit_config = config_path is not None
    cfg_env = env.get('VIP_CONFIG')
    cfg_path = (config_path if explicit_config else cfg_env) or str(default_config_path())
    file_values = _load_file(cfg_path, explicit=explicit_config or bool(cfg_env))

    if db is not None:
        db_value, db_base = db, None
    elif env.get('VIP_DB'):
        db_value, db_base = env['VIP_DB'], None
    elif file_values.get('db_path') is not None:
        db_value, db_base = file_values['db_path'], Path(cfg_path).expanduser().parent
    else:
        db_value, db_base = default_db(), None
    if not isinstance(db_value, str) or not db_value.strip():
        raise ValueError('database path must be a non-empty string')
    db_path = _expand(db_value.strip(), db_base)

    if log_level is not None:
        level_value = log_level
    elif env.get('VIP_LOG_LEVEL'):
        level_value = env['VIP_LOG_LEVEL']
    elif file_values.get('log_level') is not None:
        level_value = file_values['log_level']
    else:
        level_value = DEFAULT_LOG_LEVEL
    if not isinstance(level_value, str):
        raise ValueError('log level must be a string')
    level = level_value.strip().upper()
    if level not in ALLOWED_LOG_LEVELS:
        raise ValueError(f'log level must be one of {list(ALLOWED_LOG_LEVELS)}')
    return Config(db_path=db_path, log_level=level, config_path=str(Path(cfg_path).expanduser()),
                  config_file_loaded=bool(file_values))


def resolve_tushare_token(env=None):
    """Environment-only optional credential; never read from the config file or logged."""
    env = os.environ if env is None else env
    token = env.get('TUSHARE_TOKEN')
    return token if token else None
