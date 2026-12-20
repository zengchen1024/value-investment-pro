"""Unified CLI for Value Investing Pro.

All entry points (new ``vip`` command and legacy scripts) dispatch to the same
application functions and the same shared tool registry. stdout carries JSON only;
diagnostic logging goes to stderr.
"""
import argparse
import json
import sys
from pathlib import Path

from . import API_VERSION, __version__
from .config import default_db, resolve_config
from .doctor import run_doctor
from .logging_setup import configure_logging, get_logger
from .v3.pipeline import evaluate, register_review
from .v3 import workflow as workflow_module
from .v3.providers import ingest
from .v3.store import Store
from .v3.tools import TOOLS, invoke

log = get_logger('cli')
COMMANDS = ('tools', 'call', 'import-vendor', 'import-local-facts', 'register-review',
            'export-raw', 'doctor', 'run', 'build-case', 'demo', 'db', 'workflow', 'research')


def _read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _error_payload(message, include_version=False):
    payload = {'status': 'ERROR', 'error': str(message), 'decision': {'action': 'DEFER', 'automatic_trade': False}}
    if include_version:
        payload = {'version': API_VERSION, 'error': str(message),
                   'decision': {'action': 'DEFER', 'automatic_trade': False}}
    return payload


def _evaluate_case(db_path, case_path, alternative_run_ids=()):
    with Store(db_path) as db:
        return evaluate(db, _read(case_path), list(alternative_run_ids))


def build_parser():
    p = argparse.ArgumentParser(prog='vip', description=f'Value Investing Pro {__version__} unified CLI')
    p.add_argument('--db', default=None, help='research database path (overrides VIP_DB/config/default)')
    p.add_argument('--config', default=None, help='local JSON config file path (overrides VIP_CONFIG)')
    p.add_argument('--log-level', default=None, help='DEBUG/INFO/WARNING/ERROR/CRITICAL')
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('tools', help='print the registered tool schemas as JSON')
    q = sub.add_parser('call', help='call one registered tool with a JSON arguments file')
    q.add_argument('tool', choices=sorted(TOOLS)); q.add_argument('args_json')
    q.add_argument('--refresh', action='store_true', help='force a fresh provider request for provider tools')
    q.add_argument('--offline', action='store_true', help='serve archived bytes only for provider tools (no network)')
    q = sub.add_parser('import-vendor', help='import an Eastmoney response file as local data')
    q.add_argument('symbol'); q.add_argument('kind', choices=['income', 'balance', 'cashflow', 'price']); q.add_argument('file')
    q = sub.add_parser('import-local-facts', help='import explicit-unit local CSV facts')
    q.add_argument('symbol'); q.add_argument('file')
    q = sub.add_parser('register-review', help='register a separately completed human review')
    q.add_argument('case'); q.add_argument('review')
    q.add_argument('--snapshot-id', default=None, help='pin a frozen persisted snapshot (e.g. workflow snapshot_id)')
    q = sub.add_parser('export-raw', help='export archived raw bytes to a new file')
    q.add_argument('raw_id'); q.add_argument('file')
    q = sub.add_parser('doctor', help='environment self-check (never touches the formal database)')
    q.add_argument('--online', action='store_true')
    q = sub.add_parser('run', help='run a V3 case and print the saved research result')
    q.add_argument('case'); q.add_argument('--alternative-run-id', action='append', default=[])
    q.add_argument('--db', dest='run_db', default=None); q.add_argument('--config', dest='run_config', default=None)
    q.add_argument('--log-level', dest='run_log_level', default=None)
    q = sub.add_parser('build-case', help='build a case scaffold from a compact assumption spec')
    q.add_argument('spec'); q.add_argument('--out', required=True)
    q.add_argument('--db', dest='build_db', default=None); q.add_argument('--config', dest='build_config', default=None)
    q.add_argument('--log-level', dest='build_log_level', default=None)
    q.add_argument('--offline', action='store_true', help='build without opening any research database (ignores db config)')
    sub.add_parser('demo', help='run the offline synthetic end-to-end demo')
    dbp = sub.add_parser('db', help='database lifecycle management (human operator only; not exposed via MCP)')
    dbp.add_argument('--db', dest='db_group', default=None)
    dbp.add_argument('--config', dest='config_group', default=None)
    dbp.add_argument('--log-level', dest='log_group', default=None)
    dbsub = dbp.add_subparsers(dest='db_command', required=True)

    def add_db_leaf(parser):
        parser.add_argument('--db', dest='db_leaf', default=None)
        parser.add_argument('--config', dest='config_leaf', default=None)
        parser.add_argument('--log-level', dest='log_level_leaf', default=None)
        return parser

    add_db_leaf(dbsub.add_parser('status', help='report database schema/state (read-only)'))
    add_db_leaf(dbsub.add_parser('check', help='integrity, schema and record-hash check (read-only)'))
    q = add_db_leaf(dbsub.add_parser('backup', help='create a consistent SQLite online backup with manifest'))
    q.add_argument('--out', required=True, help='new backup file path (must not exist)')
    q = add_db_leaf(dbsub.add_parser('migrate', help='transactionally migrate schema; creates a verified backup first'))
    q.add_argument('--dry-run', action='store_true', help='show migration plan without modifying the database')
    q.add_argument('--backup-out', default=None, help='optional explicit pre-migration backup path')
    q = dbsub.add_parser('restore', help='restore a verified backup to a new database path')
    q.add_argument('backup_file'); q.add_argument('--out', required=True)
    q.add_argument('--manifest', default=None)
    q.add_argument('--log-level', dest='log_level_leaf', default=None)

    def add_workflow_parser(name):
        wp = sub.add_parser(name, help='persistent resumable research workflow' if name == 'workflow' else 'single-command research workflow aliases')
        wsub = wp.add_subparsers(dest='workflow_command', required=True)
        q = wsub.add_parser('start', help='start, replay or update a workflow from a JSON request')
        q.add_argument('request'); q.add_argument('--stop-after', default=None, choices=workflow_module.STAGES)
        q = wsub.add_parser('status', help='show workflow stages, attempts and artifact verification')
        q.add_argument('workflow_id'); q.add_argument('--no-verify', action='store_true')
        q = wsub.add_parser('resume', help='resume a paused/failed workflow, optionally with a request JSON')
        q.add_argument('workflow_id'); q.add_argument('--request', default=None)
        q.add_argument('--stop-after', default=None, choices=workflow_module.STAGES)
        wsub.add_parser('list', help='list workflows')
        q = wsub.add_parser('verify', help='verify workflow artifact hashes and references')
        q.add_argument('workflow_id')
        q = wsub.add_parser('submit-assumptions', help='submit structured AI assumptions/case and advance workflow')
        q.add_argument('workflow_id'); q.add_argument('file')
        q = wsub.add_parser('artifact', help='read a content-addressed artifact by ID')
        q.add_argument('artifact_id'); q.add_argument('--out', default=None)
        q = wsub.add_parser('report', help='read verified program report data/markdown/manifest')
        q.add_argument('workflow_id')
        q = wsub.add_parser('verify-report', help='verify report fields/units/tables/manifest against frozen result')
        q.add_argument('workflow_id')
        return wp

    add_workflow_parser('workflow')
    add_workflow_parser('research')
    return p


def _first(*values):
    for value in values:
        if value is not None:
            return value
    return None


def _handle_db(args, cfg):
    from . import database
    try:
        command = args.db_command
        if command == 'status':
            out = database.status(cfg.db_path)
            print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
            return 0 if out.get('ok') else 1
        if command == 'check':
            out = database.check(cfg.db_path)
            print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
            return 0 if out.get('ok') else 1
        if command == 'backup':
            out = database.backup(cfg.db_path, args.out)
            print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
            return 0
        if command == 'migrate':
            out = database.migrate(cfg.db_path, dry_run=args.dry_run, backup_out=args.backup_out)
            print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
            return 0 if out.get('status') == 'OK' else 1
        if command == 'restore':
            out = database.restore(args.backup_file, args.out, manifest_path=args.manifest)
            print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
            return 0
        raise ValueError('unknown db command: ' + str(command))
    except database.SchemaRefusedError as exc:
        payload = {'status': 'REFUSED', 'error': str(exc), 'state': exc.state, 'user_version': exc.user_version}
        print(json.dumps(payload, ensure_ascii=False))
        return 1
    except Exception as exc:
        print(json.dumps({'status': 'ERROR', 'error': str(exc)}, ensure_ascii=False))
        return 1


def _handle_workflow(cfg, args):
    cmd = args.workflow_command
    try:
        if cmd == 'start':
            req = _read(args.request)
            with Store(cfg.db_path) as db:
                out = workflow_module.start(db, req, stop_after=getattr(args, 'stop_after', None))
            print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
            return 0
        if cmd == 'list':
            with Store(cfg.db_path) as db:
                out = {'workflows': workflow_module.list_workflows(db)}
            print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
            return 0
        if cmd in ('status', 'resume', 'verify', 'submit-assumptions', 'report', 'verify-report'):
            with Store(cfg.db_path) as db:
                if cmd == 'status':
                    out = workflow_module.status(db, args.workflow_id, verify=not args.no_verify)
                elif cmd == 'resume':
                    req = _read(args.request) if args.request else None
                    out = workflow_module.resume(db, args.workflow_id, request=req,
                                                 stop_after=getattr(args, 'stop_after', None))
                elif cmd == 'verify':
                    out = workflow_module.verify_workflow(db, args.workflow_id)
                    print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
                    return 0 if out.get('ok') else 1
                elif cmd == 'report':
                    out = workflow_module.get_workflow_report(db, args.workflow_id)
                elif cmd == 'verify-report':
                    out = workflow_module.verify_workflow_report(db, args.workflow_id)
                    print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
                    return 0 if out.get('ok') else 1
                else:
                    payload = _read(args.file)
                    if not isinstance(payload, dict):
                        raise ValueError('submit-assumptions file must contain a JSON object')
                    if 'case' in payload and 'assumptions' not in payload and set(payload).issubset({'case', 'narrative'}):
                        out = workflow_module.submit_assumptions(db, args.workflow_id,
                                                                 case=payload.get('case'),
                                                                 narrative=payload.get('narrative'))
                    elif 'assumptions' in payload and 'model' not in payload and 'scenarios' not in payload and \
                            set(payload).issubset({'assumptions', 'case', 'narrative', 'schema', 'role',
                                                   'research_questions', 'unknowns', 'qualitative',
                                                   'business_analysis', 'industry_analysis', 'capital_allocation',
                                                   'counterarguments', 'monitoring', 'key_evidence'}):
                        if 'assumptions' not in payload:
                            out = workflow_module.submit_assumptions(db, args.workflow_id,
                                                                     case=payload.get('case'),
                                                                     narrative=payload.get('narrative'))
                        else:
                            out = workflow_module.submit_assumptions(db, args.workflow_id,
                                                                     assumptions={k: v for k, v in payload.items()
                                                                                  if k not in ('case', 'narrative')},
                                                                     narrative=payload.get('narrative'))
                    elif isinstance(payload.get('scenarios'), dict) and 'model' not in payload and 'symbol' in payload:
                        out = workflow_module.submit_assumptions(db, args.workflow_id, case=payload)
                    else:
                        out = workflow_module.submit_assumptions(db, args.workflow_id, assumptions=payload)
            print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
            return 0
        if cmd == 'artifact':
            with Store(cfg.db_path) as db:
                art = workflow_module.load_artifact(db, args.artifact_id, verify=True)
            if args.out:
                p = Path(args.out); p.parent.mkdir(parents=True, exist_ok=True)
                with p.open('xb') as f:
                    f.write(art['body'])
                out = {k: v for k, v in art.items() if k != 'body'}
                out['out'] = args.out
            else:
                out = {k: v for k, v in art.items() if k != 'body'}
                if art['media_type'] == 'application/json':
                    try:
                        out['data'] = json.loads(art['body'].decode('utf-8'))
                    except Exception:
                        out['body_text'] = art['body'].decode('utf-8', errors='replace')
                else:
                    out['body_text'] = art['body'].decode('utf-8', errors='replace')
            print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
            return 0
        raise ValueError('unknown workflow command: ' + str(cmd))
    except Exception as exc:
        print(json.dumps(_error_payload(exc), ensure_ascii=False))
        return 2


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.command == 'db':
            db_arg = _first(getattr(args, 'db_leaf', None), getattr(args, 'db_group', None), args.db)
            config_arg = _first(getattr(args, 'config_leaf', None), getattr(args, 'config_group', None), args.config)
            log_arg = _first(getattr(args, 'log_level_leaf', None), getattr(args, 'log_group', None), args.log_level)
        else:
            db_arg = _first(getattr(args, 'run_db', None), getattr(args, 'build_db', None), args.db)
            config_arg = _first(getattr(args, 'run_config', None), getattr(args, 'build_config', None), args.config)
            log_arg = _first(getattr(args, 'run_log_level', None), getattr(args, 'build_log_level', None), args.log_level)
        cfg = resolve_config(db=db_arg, log_level=log_arg, config_path=config_arg)
        configure_logging(cfg.log_level)
    except Exception as exc:
        print(json.dumps(_error_payload(exc), ensure_ascii=False))
        return 2
    log.debug('command=%s', args.command)
    if args.command == 'db':
        return _handle_db(args, cfg)

    if args.command in ('workflow', 'research'):
        return _handle_workflow(cfg, args)
    if args.command == 'doctor':
        payload, code = run_doctor(online=args.online)
        print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
        return code
    if args.command == 'tools':
        print(json.dumps([x[0] for x in TOOLS.values()], ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    if args.command == 'demo':
        from . import demo_v3
        try:
            demo_v3.main()
            return 0
        except Exception as exc:
            print(json.dumps(_error_payload(exc), ensure_ascii=False))
            return 2
    if args.command == 'run':
        try:
            out = _evaluate_case(cfg.db_path, args.case, args.alternative_run_id)
            print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
            return 0
        except Exception as exc:
            print(json.dumps(_error_payload(exc, include_version=True), ensure_ascii=False))
            return 2
    if args.command == 'build-case':
        from .build_case import build_from_files
        try:
            if args.offline and (args.build_db is not None or args.db is not None):
                raise ValueError('--offline cannot be combined with --db')
            # Standard research mode uses the fully resolved configuration path
            # (CLI > VIP_DB/config/log-level rules already applied by resolve_config).
            db_path = None if args.offline else cfg.db_path
            out = build_from_files(args.spec, args.out, db_path)
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0
        except Exception as exc:
            print(json.dumps({'status': 'ERROR', 'error': str(exc)}, ensure_ascii=False))
            return 2

    try:
        with Store(cfg.db_path) as db:
            if args.command == 'call':
                tool_args = _read(args.args_json)
                if not isinstance(tool_args, dict):
                    raise ValueError('tool arguments JSON must be an object')
                if args.refresh and args.offline:
                    raise ValueError('--refresh and --offline are mutually exclusive')
                if args.refresh:
                    tool_args = dict(tool_args, refresh=True)
                if args.offline:
                    tool_args = dict(tool_args, offline=True)
                out = invoke(db, args.tool, tool_args)
            elif args.command == 'import-vendor':
                out = ingest(db, args.symbol, args.kind, 'local://' + Path(args.file).name, Path(args.file).read_bytes(), 'local')
            elif args.command == 'import-local-facts':
                from .v3.providers import parse, symbol_ok
                raw_id = db.save('local_csv', 'facts', symbol_ok(args.symbol), 'local://' + Path(args.file).name,
                                 Path(args.file).read_bytes(), 'local')
                rows = parse(db.raw(raw_id)); db.add(raw_id, rows)
                out = {'raw_id': raw_id, 'facts': len(rows), 'origin': 'local', 'warning': 'Not independently authenticated'}
            elif args.command == 'register-review':
                out = register_review(db, _read(args.case), _read(args.review), snapshot_id=args.snapshot_id)
            elif args.command == 'export-raw':
                r = db.raw(args.raw_id); p = Path(args.file); p.parent.mkdir(parents=True, exist_ok=True)
                with p.open('xb') as f:
                    f.write(r['body'])
                out = {k: v for k, v in r.items() if k != 'body'}
            else:
                raise ValueError('unknown command: ' + str(args.command))
        print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except Exception as exc:
        print(json.dumps(_error_payload(exc), ensure_ascii=False))
        return 2


def run_main(argv=None):
    """Legacy ``run.py`` CLI surface; shares the same evaluation function as ``vip run``."""
    p = argparse.ArgumentParser(prog='run.py')
    p.add_argument('case'); p.add_argument('--db', default=None)
    p.add_argument('--alternative-run-id', action='append', default=[])
    p.add_argument('--config', default=None); p.add_argument('--log-level', default=None)
    args = p.parse_args(argv)
    try:
        cfg = resolve_config(db=args.db, log_level=args.log_level, config_path=args.config)
        configure_logging(cfg.log_level)
        out = _evaluate_case(cfg.db_path, args.case, args.alternative_run_id)
        print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except Exception as exc:
        print(json.dumps(_error_payload(exc, include_version=True), ensure_ascii=False))
        return 2


__all__ = ['main', 'run_main', 'build_parser', 'default_db', 'COMMANDS']


if __name__ == '__main__':
    sys.exit(main())
