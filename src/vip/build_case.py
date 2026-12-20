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
import argparse, json, math, sys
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


BASE_ACTUAL_METRICS={'revenue':'revenue','shares':'shares','equity':'equity','cash':'cash',
                     'minority_equity':'minority_equity','bridge.cash':'cash'}


def _metric_id(metric, facts, origins):
    if metric in facts and isinstance(facts[metric],dict) and facts[metric].get('id'):
        return facts[metric]['id']
    return origins.get(metric)


def _provenance(model_spec, price, bundle, warnings, models=None, base=None, bridge=None, terminal=None):
    raw = model_spec.get('provenance') or {}
    need(isinstance(raw, dict), 'model.provenance must be an object')
    origins = (bundle or {}).get('origins') or {}
    facts = (bundle or {}).get('fact_index') or {}
    archived_price = (bundle or {}).get('price')
    source_ids = set((bundle or {}).get('source_ids') or []) if bundle is not None else None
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

    def model_value(key):
        if isinstance(base, dict) and key in BASE_FIELDS:
            return base.get(key)
        if isinstance(bridge, dict) and key == 'bridge.cash':
            return bridge.get('cash')
        if key == 'price':
            return price
        if key == 'wacc':
            return model_spec.get('wacc')
        if isinstance(terminal, dict) and key == 'terminal.growth':
            return terminal.get('growth')
        if isinstance(terminal, dict) and key == 'terminal.incremental_roic':
            return terminal.get('incremental_roic')
        if key == 'exit_pe':
            return model_spec.get('exit_pe')
        return None

    out = {}
    for key in keys:
        item = raw.get(key)
        if item is None:
            out[key] = {'kind': 'estimate', 'rationale': 'UNRESOLVED: supply rationale and evidence_ids', 'evidence_ids': []}
            warnings.append('provenance unresolved: ' + key)
            continue
        need(isinstance(item, dict), f'provenance.{key} must be an object')
        kind, rationale = item.get('kind'), item.get('rationale')
        need(kind in ('actual', 'derived', 'estimate', 'judgment'),
             f'provenance.{key}.kind must be actual/derived/estimate/judgment')
        need(isinstance(rationale, str) and rationale.strip(), f'provenance.{key}.rationale required')
        raw_ids = item.get('evidence_ids')
        if raw_ids is None:
            ids = []
        else:
            need(isinstance(raw_ids, list) and all(isinstance(x, str) and x for x in raw_ids),
                 f'provenance.{key}.evidence_ids must be a list of strings')
            ids = list(raw_ids)
        raw_metrics = item.get('metrics')
        if raw_metrics is not None:
            need(isinstance(raw_metrics, list) and all(isinstance(x, str) and x for x in raw_metrics),
                 f'provenance.{key}.metrics must be a list of strings')
            for metric in raw_metrics:
                resolved = _metric_id(metric, facts, origins)
                if resolved:
                    ids.append(resolved)
                else:
                    warnings.append(f'provenance.{key}: no archived actual for metric {metric}')
        if item.get('use_price'):
            if archived_price is not None:
                ids.append(archived_price['id'])
            else:
                warnings.append(f'provenance.{key}: no archived price available')
        ids = sorted(set(ids))
        entry_out = {'kind': kind, 'rationale': rationale, 'evidence_ids': ids}
        if kind == 'actual':
            if key == 'price':
                if bundle is not None:
                    if archived_price is None:
                        warnings.append('provenance.price: no archived price available')
                    else:
                        if archived_price['id'] not in ids:
                            ids.append(archived_price['id']); ids.sort()
                        if type(archived_price.get('value')) not in (int, float) or \
                           not close(float(price), archived_price['value'], .0005):
                            raise ValueError('provenance.price: actual price does not match archived price')
                entry_out['evidence_ids'] = ids
            else:
                metric = BASE_ACTUAL_METRICS.get(key)
                if metric is None:
                    warnings.append(f'provenance.{key}: actual kind requires a directly archived metric; use derived/estimate/judgment')
                elif bundle is not None:
                    fact = facts.get(metric)
                    if not isinstance(fact, dict):
                        warnings.append(f'provenance.{key}: no archived actual fact for metric {metric}')
                    else:
                        if fact.get('id'):
                            if fact['id'] not in ids:
                                ids.append(fact['id']); ids.sort()
                            entry_out['evidence_ids'] = ids
                        value = model_value(key)
                        if type(fact.get('value')) not in (int, float) or \
                           not close(float(value), fact['value'], .0005):
                            raise ValueError(f'provenance.{key}: actual value does not match archived fact {metric}')
        if kind == 'derived':
            derivation = item.get('derivation')
            need(isinstance(derivation, str) and derivation.strip(), f'provenance.{key}.derivation required for derived kind')
            inputs = item.get('inputs')
            need(isinstance(inputs, list) and inputs and all(isinstance(x, str) and x for x in inputs),
                 f'provenance.{key}.inputs evidence IDs required for derived kind')
            resolved_inputs = []
            for raw_input in inputs:
                resolved = _metric_id(raw_input, facts, origins)
                resolved_inputs.append(resolved if resolved else raw_input)
            resolved_inputs = sorted(set(resolved_inputs))
            if not set(resolved_inputs) <= set(ids):
                raise ValueError(f'provenance.{key}: derivation inputs must be included in evidence_ids')
            if source_ids is not None and not set(resolved_inputs) <= source_ids:
                warnings.append(f'provenance.{key}: derivation inputs not in source snapshot')
            entry_out['derivation'] = derivation.strip()
            entry_out['inputs'] = resolved_inputs
        entry_out['evidence_ids'] = sorted(set(ids))
        if source_ids is not None:
            unknown = [i for i in entry_out['evidence_ids'] if i not in source_ids]
            if unknown:
                warnings.append(f'provenance.{key}: evidence_ids not in source snapshot: ' + ','.join(unknown))
        if not entry_out['evidence_ids']:
            warnings.append('provenance unresolved: ' + key)
        out[key] = entry_out
    return out


def _forecast_provenance(spec, bundle, warnings):
    raw = spec.get('forecast_provenance')
    if raw is None:
        warnings.append('forecast_provenance unresolved')
        return {}
    need(isinstance(raw, dict), 'forecast_provenance must be an object')
    origins = (bundle or {}).get('origins') or {}
    facts = (bundle or {}).get('fact_index') or {}
    source_ids = set((bundle or {}).get('source_ids') or []) if bundle is not None else None
    out = {}
    for name in SCENARIOS:
        records = raw.get(name)
        if not isinstance(records, list) or not records:
            warnings.append('forecast_provenance unresolved: ' + name)
            out[name] = []
            continue
        resolved = []
        covered = set()
        for idx, rec in enumerate(records):
            label = f'forecast_provenance.{name}[{idx}]'
            need(isinstance(rec, dict), f'{label} must be an object')
            if 'variable' in rec:
                need(isinstance(rec['variable'], str) and rec['variable'].strip(),
                     f'{label}.variable must be a non-empty string')
            if 'variables' in rec:
                need(isinstance(rec['variables'], list) and rec['variables'] and
                     all(isinstance(v, str) and v.strip() for v in rec['variables']),
                     f'{label}.variables must be a non-empty list of strings')
            variables = []
            if 'variable' in rec: variables.append(rec['variable'])
            if 'variables' in rec: variables.extend(rec['variables'])
            need(bool(variables), f'{label} variable(s) required')
            canonical_vars = [pipeline.FORECAST_VARIABLE_ALIASES.get(v, v) for v in variables]
            unknown_vars = [v for v in canonical_vars if v not in pipeline.FORECAST_VARIABLES]
            need(not unknown_vars, f'{label} unknown forecast variable(s): {unknown_vars}')
            path = rec.get('path', rec.get('range'))
            need((isinstance(path, str) and path.strip()) or (type(path) in (int, float) and math.isfinite(path))
                 or (isinstance(path, list) and path) or (isinstance(path, dict) and path),
                 f'{label} path/range required')
            rationale = rec.get('rationale')
            need(isinstance(rationale, str) and rationale.strip(), f'{label}.rationale required')
            for field in ('counterarguments', 'falsification_conditions'):
                value = rec.get(field)
                need(isinstance(value, list) and value and all(isinstance(x, str) and x.strip() for x in value),
                     f'{label}.{field} must be non-empty strings')
            raw_ids = rec.get('evidence_ids')
            if raw_ids is None:
                ids = []
            else:
                need(isinstance(raw_ids, list) and all(isinstance(x, str) and x for x in raw_ids),
                     f'{label}.evidence_ids must be a list of strings')
                ids = list(raw_ids)
            raw_metrics = rec.get('metrics')
            if raw_metrics is not None:
                need(isinstance(raw_metrics, list) and all(isinstance(x, str) and x for x in raw_metrics),
                     f'{label}.metrics must be a list of strings')
                for metric in raw_metrics:
                    resolved_id = _metric_id(metric, facts, origins)
                    if resolved_id:
                        ids.append(resolved_id)
                    else:
                        warnings.append(f'{label}: no archived actual for metric {metric}')
            ids = sorted(set(ids))
            if source_ids is not None and ids and not set(ids) <= source_ids:
                raise ValueError(f'{label}.evidence_ids not in source snapshot')
            if not ids:
                warnings.append(f'{label} unresolved')
            entry = {'evidence_ids': ids, 'rationale': rationale.strip(),
                     'counterarguments': list(rec['counterarguments']),
                     'falsification_conditions': list(rec['falsification_conditions'])}
            if 'variable' in rec:
                entry['variable'] = pipeline.FORECAST_VARIABLE_ALIASES.get(rec['variable'], rec['variable'])
            if 'variables' in rec:
                entry['variables'] = [pipeline.FORECAST_VARIABLE_ALIASES.get(v, v) for v in rec['variables']]
            entry['path' if 'path' in rec else 'range'] = path
            resolved.append(entry)
            covered.update(canonical_vars)
        missing = [v for v in pipeline.FORECAST_VARIABLES if v not in covered]
        if missing:
            warnings.append(f'forecast_provenance.{name} missing variables: ' + ', '.join(missing))
        out[name] = resolved
    return out


def build(spec, db=None, snapshot_id=None):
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
    operating_status = spec.get('operating_status')
    if operating_status is not None:
        need(isinstance(operating_status, str) and operating_status.strip(), 'operating_status must be a non-empty string')
        operating_status = operating_status.strip()
    industry = spec.get('industry')
    if industry is not None:
        need(isinstance(industry, str) and industry.strip(), 'industry must be a non-empty string')
        industry = industry.strip()
    falsification = pipeline.validate_falsification_conditions(spec.get('falsification_conditions'))
    applicability = pipeline.model_applicability({'company_type': company_type,
                                                  'operating_status': operating_status,
                                                  'industry': industry})
    need(applicability['status'] != 'NOT_APPLICABLE', 'model not applicable: ' + applicability['basis'])
    ms = spec.get('model')
    need(isinstance(ms, dict), 'model object required')
    need(set(ms) <= MODEL_KEYS, f'model: unexpected keys {sorted(set(ms) - MODEL_KEYS)}')
    vp_spec = ms.get('valuation_policy')
    operating_exit = isinstance(vp_spec, dict) and vp_spec.get('mode') == 'operating_ev_bridge'
    required = (MODEL_KEYS - OPTIONAL_MODEL_KEYS) - ({'exit_pe'} if operating_exit else set())
    need(required <= set(ms), f'model: missing keys {sorted(required - set(ms))}')
    warnings, bundle = [], None
    if applicability['status']=='UNKNOWN':
        warnings.append('structured company_type/operating_status not confirmed: model applicability UNKNOWN')
    if not falsification:
        warnings.append('falsification_conditions unresolved')
    if db is not None:
        bundle = pipeline.materialize(db, {'symbol': symbol, 'as_of': as_of, 'actual_period': period,
                                           'primary_claims': spec.get('primary_claims', [])},
                                      snapshot_id=snapshot_id)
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
        if r.get('status') == 'VALUED':
            check[name] = 'PASS'
        else:
            check[name] = r.get('status', 'UNKNOWN')
            risk = r.get('survival_risk') or {}
            warnings.append(f"{name}: survival risk ({risk.get('trigger', 'unknown')}) in {risk.get('year', 'unknown')}; going-concern valuation withheld")
    pipeline.validate_scenario_policies(models, models['base'])
    pipeline.validate_stress(models, results)
    vals = {k: (results[k]['valuation']['per_share'] if results[k].get('status') == 'VALUED' else None)
            for k in SCENARIOS}
    for lower, higher in (('bear', 'base'), ('base', 'bull'), ('stress', 'base')):
        if vals[lower] is not None and vals[higher] is not None:
            need(vals[lower] <= vals[higher], 'scenario ordering invalid: require bear<=base<=bull and stress<=base')
    if any(v is None for v in vals.values()):
        warnings.append('one or more scenarios have survival risk; scenario value ordering is checked only among viable scenarios')
    prov = _provenance(ms, ms['price'], bundle, warnings, models, base=base, bridge=bridge, terminal=terminal)
    forecast_prov = _forecast_provenance(spec, bundle, warnings)
    case = {'symbol': symbol, 'as_of': as_of, 'actual_period': period, 'valuation_date_basis': basis,
            'held': spec['held'], 'primary_claims': spec.get('primary_claims', []),
            'falsification_conditions': falsification,
            'forecast_provenance': forecast_prov,
            'scenarios': models, 'scenario_rationales': {k: rat[k] for k in SCENARIOS},
            'baseline_provenance': prov}
    if company_type is not None:
        case['company_type'] = company_type
    if operating_status is not None:
        case['operating_status'] = operating_status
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
