"""Environment self-check.

Offline checks never open or create any database. Online checks always use a
temporary database that is removed afterwards, so formal research databases
are never touched. Required data-source failures produce a non-zero exit code;
optional unconfigured providers are reported as UNVERIFIED.
"""
from datetime import date, timedelta
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

from . import API_VERSION, MODEL_VERSION, PACKAGE_VERSION
from .config import resolve_tushare_token
from .logging_setup import get_logger
from .v3.providers import symbol_ok
from .v3.store import Store
from .v3.tools import TOOLS, invoke

log = get_logger('doctor')
SYMBOL = '300750.SZ'


def _required_checks(today):
    end = today
    price_start = end - timedelta(days=14)
    income_start = end.replace(month=1, day=1) - timedelta(days=366)
    return (
        ('cninfo', lambda db: invoke(db, 'get_company_profile', {'symbol': SYMBOL})),
        ('eastmoney_price', lambda db: invoke(db, 'get_stock_price',
                                              {'symbol': SYMBOL, 'start': str(price_start), 'end': str(end)})),
        ('eastmoney_income', lambda db: invoke(db, 'get_financial_statements',
                                               {'symbol': SYMBOL, 'kind': 'income', 'start': str(income_start),
                                                'cutoff': str(end)})),
    )


def optional_status():
    if resolve_tushare_token():
        return {'status': 'NOT_CHECKED',
                'reason': 'TUSHARE_TOKEN is configured; optional Tushare is not called by doctor'}
    return {'status': 'UNVERIFIED', 'reason': 'TUSHARE_TOKEN not configured'}


def run_doctor(online=False, today=None):
    """Return (payload, exit_code). Exit 0 all required pass; 1 required failure."""
    payload = {
        'version': API_VERSION,
        'package_version': PACKAGE_VERSION,
        'model_version': MODEL_VERSION,
        'python': sys.version,
        'pypdf_available': bool(importlib.util.find_spec('pypdf')),
        'tools': len(TOOLS),
        'online': 'NOT_TESTED',
        'optional': {'tushare': optional_status()},
        'database': 'not_opened',
    }
    if not online:
        return payload, 0
    today = date.today() if today is None else today
    checks = {}
    with tempfile.TemporaryDirectory(prefix='vip-doctor-') as tmp:
        with Store(Path(tmp) / 'doctor.sqlite') as db:
            for name, probe in _required_checks(today):
                log.debug('doctor online check: %s', name)
                try:
                    result = probe(db)
                    if name == 'eastmoney_price' and isinstance(result, dict) and result.get('fallback_used'):
                        errs = result.get('fallback_errors') or []
                        detail = errs[0].get('eastmoney_error') if errs and isinstance(errs[0], dict) else 'primary endpoint failed'
                        checks[name] = {'status': 'FAIL', 'error': 'required Eastmoney price endpoint failed; fallback used: ' + str(detail), 'result': result}
                    else:
                        checks[name] = {'status': 'PASS', 'result': result}
                except Exception as exc:  # endpoint failures are reported per provider
                    checks[name] = {'status': 'FAIL', 'error': str(exc)}
                    log.debug('doctor online check failed: %s: %s', name, exc)
    payload['online'] = checks
    payload['database'] = 'temporary (removed)'
    failed = any(v['status'] != 'PASS' for v in checks.values())
    return payload, (1 if failed else 0)


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(prog='vip doctor')
    parser.add_argument('--online', action='store_true')
    args = parser.parse_args(argv)
    payload, code = run_doctor(online=args.online)
    print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
    return code
