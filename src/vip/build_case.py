"""Build a validated V3 case scaffold from compact scenario assumptions.

Usage (legacy/offline-capable module): python -m vip.build_case SPEC.json --out CASE.json [--db DB | --offline]
The unified `vip build-case` command uses the resolved config database by default
unless --offline is passed; this module's main keeps the legacy behavior (no --db
means offline, no config database is read).

The builder never invents economics: every base value, driver and rationale
must come from the spec. It only expands linear start/end driver ranges into
the ten annual rows the engine requires, binds archived evidence IDs when --db
is supplied, and validates each scenario through the deterministic forecast
and independent reconstruction. Unresolved provenance is emitted as
placeholders with empty evidence_ids so the audit gate stays blocked.
"""
import argparse, json, sys
from pathlib import Path
from .v3.store import Store, need, day
from .v3.providers import symbol_ok
from .v3 import pipeline
from .v3.independent import reconstruct
from .audit import audit_model
from .engine import forecast, close

DRIVERS = ('volume_growth', 'price_growth', 'ebit_margin', 'tax_rate', 'da', 'capex',
           'nwc_ratio', 'interest_rate', 'investment_income', 'minority_profit',
           'minority_dividend', 'payout', 'buyback', 'buyback_price', 'debt_change')
OPTIONAL_DRIVERS = ('cash_interest_income', 'dividend_received', 'equity_method_income',
                    'fair_value_change', 'disposal_gain', 'disposal_proceeds')
BASE_FIELDS = ('revenue', 'nwc', 'cash', 'debt', 'shares', 'ppe', 'equity', 'minority_equity', 'investments')
BRIDGE_FIELDS = ('restricted_cash', 'operating_cash', 'minority_value', 'other_claims')
BRIDGE_KEYS = ('cash', 'restricted_cash', 'operating_cash', 'investments', 'debt', 'minority_value', 'other_claims')
MODEL_KEYS = {'base_year', 'valuation_date', 'price', 'wacc', 'required_return', 'margin',
              'exit_pe', 'minimum_cash', 'terminal', 'base', 'bridge', 'provenance',
              'cash_policy', 'nwc_policy', 'valuation_policy', 'buyback_policy', 'financing_policy'}
OPTIONAL_MODEL_KEYS = {'provenance', 'bridge', 'price', 'cash_policy', 'nwc_policy',
                       'valuation_policy', 'buyback_policy', 'financing_policy'}
SCENARIOS = ('bear', 'base', 'bull', 'stress')


def _drivers(d, label):
    need(isinstance(d, dict), f'{label}: driver object required')
    allowed = set(DRIVERS) | set(OPTIONAL_DRIVERS) | {'nwc_components'}
    missing = [k for k in DRIVERS if k not in d]
    extra = [k for k in d if k not in allowed]
    need(not missing and not extra, f'{label}: missing={missing} unexpected={extra}')
    for k in DRIVERS:
        need(type(d[k]) in (int, float), f'{label}.{k}: number required')
    out = {k: d[k] for k in DRIVERS}
    for k in OPTIONAL_DRIVERS:
        if k in d:
            need(type(d[k]) in (int, float), f'{label}.{k}: number required')
            out[k] = d[k]
    if 'nwc_components' in d:
        comps = d['nwc_components']
        need(isinstance(comps, dict) and comps, f'{label}.nwc_components: non-empty object required')
        for name, value in comps.items():
            need(isinstance(name, str) and type(value) in (int, float), f'{label}.nwc_components: numeric account values required')
        out['nwc_components'] = dict(comps)
    return out


def _scenario_years(name, sc, base_year):
    need(isinstance(sc, dict), f'scenario {name}: object required')
    allowed = {'years', 'start', 'end', 'flat'}
    extra = [k for k in sc if k not in allowed]
    need(not extra, f'scenario {name}: unexpected keys {extra}')
    if 'years' in sc:
        need(set(sc) == {'years'}, f'scenario {name}: use either years or start/end/flat')
        rows = sc['years']
        need(isinstance(rows, list) and len(rows) == 10, f'scenario {name}: years must contain exactly 10 rows')
        return [{'year': base_year + i + 1, **_drivers(d, f'{name}.years[{i}]')} for i, d in enumerate(rows)]
    if 'flat' in sc:
        need(set(sc) == {'flat'}, f'scenario {name}: use years, flat, or start+end')
        start = end = _drivers(sc['flat'], f'{name}.flat')
    else:
        need(set(sc) == {'start', 'end'}, f'scenario {name}: use years, flat, or start+end')
        start = _drivers(sc['start'], f'{name}.start')
        end = _drivers(sc['end'], f'{name}.end')
        need('nwc_components' not in start and 'nwc_components' not in end,
             f'scenario {name}: nwc_components is supported only in explicit years or flat scenarios')
    start_opt = set(start) & set(OPTIONAL_DRIVERS); end_opt = set(end) & set(OPTIONAL_DRIVERS)
    need(start_opt == end_opt, f'scenario {name}: optional split drivers must be set for both start and end')
    out = []
    for i in range(10):
        t = i / 9
        row = {k: start[k] + (end[k] - start[k]) * t for k in DRIVERS}
        for k in OPTIONAL_DRIVERS:
            if k in start_opt:
                row[k] = start[k] + (end[k] - start[k]) * t
        if 'nwc_components' in start:
            row['nwc_components'] = dict(start['nwc_components'])
        out.append({'year': base_year + i + 1, **row})
    return out


def _bridge(model_spec, base):
    b = dict(model_spec.get('bridge') or {})
    extra = [k for k in b if k not in BRIDGE_KEYS]
    need(not extra, f'model.bridge: unexpected keys {extra}')
    for k in ('cash', 'debt', 'investments'):
        b.setdefault(k, base[k])
    for k in BRIDGE_FIELDS:
        b.setdefault(k, 0)
    if base.get('minority_equity', 0) > 0 and b.get('minority_value', 0) <= 0:
        raise ValueError('base.minority_equity > 0 requires a justified bridge.minority_value > 0')
    return {k: b[k] for k in BRIDGE_KEYS}


def _provenance(model_spec, price, bundle, warnings, models=None):
    raw = model_spec.get('provenance') or {}
    need(isinstance(raw, dict), 'model.provenance must be an object')
    origins = (bundle or {}).get('origins', {})
    archived_price = (bundle or {}).get('price')
    keys = list(BASE_FIELDS) + ['bridge.' + k for k in BRIDGE_KEYS] + ['price', 'wacc',
                                                                     'terminal.growth', 'terminal.incremental_roic']
    terminal_spec = model_spec.get('terminal') or {}
    if 'convergence_check' in terminal_spec:
        keys.append('terminal.convergence_check')
    vp = model_spec.get('valuation_policy')
    exit_mode = vp.get('mode') if isinstance(vp, dict) else 'parent_eps_pe'
    if exit_mode == 'parent_eps_pe':
        keys.append('exit_pe')
    for policy_key in ('cash_policy', 'nwc_policy', 'valuation_policy', 'buyback_policy', 'financing_policy'):
        if model_spec.get(policy_key) is not None:
            keys.append(policy_key)
    if models is not None:
        base_fp = models['base'].get('financing_policy')
        for name in SCENARIOS:
            if name != 'base' and models[name].get('financing_policy') != base_fp:
                keys.append('financing_policy.' + name)
    keys = list(dict.fromkeys(keys))
    out = {}
    for key in keys:
        item = raw.get(key)
        if item is None:
            out[key] = {'kind': 'estimate', 'rationale': 'UNRESOLVED: supply rationale and evidence_ids', 'evidence_ids': []}
            warnings.append('provenance unresolved: ' + key)
            continue
        need(isinstance(item, dict), f'provenance.{key} must be an object')
        kind, rationale = item.get('kind'), item.get('rationale')
        need(kind in ('actual', 'estimate', 'judgment'), f'provenance.{key}.kind must be actual/estimate/judgment')
        need(isinstance(rationale, str) and rationale.strip(), f'provenance.{key}.rationale required')
        ids = list(item.get('evidence_ids') or [])
        for metric in item.get('metrics') or []:
            if metric in origins:
                ids.append(origins[metric])
            else:
                warnings.append(f'provenance.{key}: no archived actual for metric {metric}')
        if item.get('use_price'):
            if archived_price is not None:
                ids.append(archived_price['id'])
            else:
                warnings.append(f'provenance.{key}: no archived price available')
        ids = sorted(set(ids))
        if not ids:
            warnings.append('provenance unresolved: ' + key)
        out[key] = {'kind': kind, 'rationale': rationale, 'evidence_ids': ids}
    return out


def build(spec, db=None):
    need(isinstance(spec, dict), 'spec must be a JSON object')
    symbol = symbol_ok(spec['symbol'])
    as_of = day(spec['as_of'])
    period = day(spec['actual_period'])
    need(isinstance(spec.get('held'), bool), 'held must be boolean')
    basis = spec.get('valuation_date_basis')
    need(basis in ('year_end_actual', 'year_end_approximation'), 'valuation_date_basis must be year_end_actual or year_end_approximation')
    company_type = spec.get('company_type')
    if company_type is not None:
        need(isinstance(company_type, str) and company_type.strip(), 'company_type must be a non-empty string')
        company_type = company_type.strip()
    industry = spec.get('industry')
    if industry is not None:
        need(isinstance(industry, str) and industry.strip(), 'industry must be a non-empty string')
        industry = industry.strip()
    falsification = pipeline.validate_falsification_conditions(spec.get('falsification_conditions'))
    applicability = pipeline.model_applicability({'company_type': company_type, 'industry': industry})
    need(applicability['status'] != 'NOT_APPLICABLE', 'model not applicable: ' + applicability['basis'])
    ms = spec.get('model')
    need(isinstance(ms, dict), 'model object required')
    need(set(ms) <= MODEL_KEYS, f'model: unexpected keys {sorted(set(ms) - MODEL_KEYS)}')
    vp_spec = ms.get('valuation_policy')
    operating_exit = isinstance(vp_spec, dict) and vp_spec.get('mode') == 'operating_ev_bridge'
    required = (MODEL_KEYS - OPTIONAL_MODEL_KEYS) - ({'exit_pe'} if operating_exit else set())
    need(required <= set(ms), f'model: missing keys {sorted(required - set(ms))}')
    warnings, bundle = [], None
    if company_type is None and industry is None:
        warnings.append('company_type/industry not declared: model applicability UNKNOWN')
    if not falsification:
        warnings.append('falsification_conditions unresolved')
    if db is not None:
        bundle = pipeline.materialize(db, {'symbol': symbol, 'as_of': as_of, 'actual_period': period,
                                           'primary_claims': spec.get('primary_claims', [])})
        if bundle['missing']:
            warnings.append('missing actuals: ' + ','.join(bundle['missing']))
        if bundle['errors']:
            warnings.append('bundle errors: ' + '; '.join(bundle['errors']))
        if bundle['price'] is None:
            warnings.append('no archived price; model.price must be supplied')
        elif 'price' not in ms:
            ms = dict(ms, price=bundle['price']['value'])
        elif not close(float(ms['price']), bundle['price']['value'], .0005):
            raise ValueError('model.price does not match archived price')
    need(type(ms.get('price')) in (int, float), 'model.price is required (or archive a price and pass --db)')
    bspec = ms['base']
    need(isinstance(bspec, dict), 'model.base object required')
    need(set(bspec) == set(BASE_FIELDS), f'model.base: missing={sorted(set(BASE_FIELDS) - set(bspec))} unexpected={sorted(set(bspec) - set(BASE_FIELDS))}')
    base = {k: bspec[k] for k in BASE_FIELDS}
    bridge = _bridge(ms, base)
    terminal = ms['terminal']
    need(isinstance(terminal, dict) and {'growth', 'incremental_roic'} <= set(terminal) <= {'growth', 'incremental_roic', 'convergence_check'},
         'model.terminal requires growth and incremental_roic, with optional convergence_check')
    if 'convergence_check' in terminal:
        need(type(terminal['convergence_check']) is bool, 'model.terminal.convergence_check must be boolean')
    terminal = dict(terminal)
    rat = spec.get('scenario_rationales')
    need(isinstance(rat, dict) and set(rat) == set(SCENARIOS), 'scenario_rationales requires bear/base/bull/stress')
    for name in SCENARIOS:
        need(isinstance(rat[name], str) and rat[name].strip(), f'scenario_rationales.{name} must be a non-empty string')
    scs = spec.get('scenarios')
    need(isinstance(scs, dict) and set(scs) == set(SCENARIOS), 'scenarios must contain exactly bear/base/bull/stress')
    shared = dict(unit='CNY_bn', share_unit='shares_bn', base_year=ms['base_year'], valuation_date=ms['valuation_date'],
                  base=base, bridge=bridge, terminal=terminal, wacc=ms['wacc'],
                  price=ms['price'], required_return=ms['required_return'], margin=ms['margin'],
                  minimum_cash=ms['minimum_cash'])
    if 'exit_pe' in ms:
        shared['exit_pe'] = ms['exit_pe']
    for optional_policy in ('cash_policy', 'nwc_policy', 'valuation_policy', 'buyback_policy', 'financing_policy'):
        if optional_policy in ms:
            shared[optional_policy] = ms[optional_policy]
    models, results, check = {}, {}, {}
    for name in SCENARIOS:
        sc = scs[name]
        policy_override = None
        if isinstance(sc, dict) and 'financing_policy' in sc:
            policy_override = sc['financing_policy']
            need(isinstance(policy_override, dict), f'scenario {name}: financing_policy must be an object')
            sc = {k: v for k, v in sc.items() if k != 'financing_policy'}
        m = dict(shared, years=_scenario_years(name, sc, ms['base_year']))
        if policy_override is not None:
            m['financing_policy'] = policy_override
        try:
            r = forecast(m)
            reconstruct(m, r)
            audit_model(m, r)
        except ValueError as e:
            raise ValueError(f'scenario {name}: {e}') from None
        models[name] = m
        results[name] = r
        check[name] = 'PASS'
    pipeline.validate_scenario_policies(models, models['base'])
    pipeline.validate_stress(models, results)
    vals = {k: results[k]['valuation']['per_share'] for k in SCENARIOS}
    need(vals['bear'] <= vals['base'] <= vals['bull'] and vals['stress'] <= vals['base'], 'scenario ordering invalid: require bear<=base<=bull and stress<=base')
    prov = _provenance(ms, ms['price'], bundle, warnings, models)
    case = {'symbol': symbol, 'as_of': as_of, 'actual_period': period, 'valuation_date_basis': basis,
            'held': spec['held'], 'primary_claims': spec.get('primary_claims', []),
            'falsification_conditions': falsification,
            'scenarios': models, 'scenario_rationales': {k: rat[k] for k in SCENARIOS},
            'baseline_provenance': prov}
    if company_type is not None:
        case['company_type'] = company_type
    if industry is not None:
        case['industry'] = industry
    summary = {'forecast_check': check, 'warnings': warnings,
               'model_applicability': applicability['status'],
               'bundle': None if bundle is None else {'missing': bundle['missing'], 'errors': bundle['errors'],
                                                       'price': None if bundle['price'] is None else bundle['price']['value'],
                                                       'proofs': sorted(bundle['proofs']), 'digest': bundle['digest']}}
    return case, summary


def build_from_files(spec_path, out_path, db_path=None):
    spec = json.loads(Path(spec_path).read_text(encoding='utf-8'))
    if db_path:
        with Store(db_path) as db:
            case, info = build(spec, db)
    else:
        case, info = build(spec)
    Path(out_path).write_text(json.dumps(case, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    return {'status': 'WRITTEN', 'out': out_path, 'symbol': case['symbol'], **info}


def main(argv=None):
    p = argparse.ArgumentParser(description='Build a V3 case scaffold from compact assumptions; never invents economics. '
                                             'Legacy behavior: no --db means offline build.')
    p.add_argument('spec'); p.add_argument('--out', required=True)
    g = p.add_mutually_exclusive_group()
    g.add_argument('--db'); g.add_argument('--offline', action='store_true')
    a = p.parse_args(argv)
    try:
        out = build_from_files(a.spec, a.out, None if a.offline else a.db)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    except Exception as e:
        print(json.dumps({'status': 'ERROR', 'error': str(e)}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    sys.exit(main())
