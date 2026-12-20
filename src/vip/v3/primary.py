"""Conservative source checks: file identity, publication index and page-level numeric matches.
A matching token does NOT establish the financial column, reporting period or accounting scope.
"""
import re, json, io
from .store import need, day, numeric
from .providers import extract_pdf
from ..engine import normalize, close
# Explicit permitted row labels; avoid substring matching e.g. total cost vs cost of sales.
LABELS = {
    'revenue': ('营业总收入', '营业收入'),
    'cost': ('营业成本',),
    'net_income_parent': ('归属于母公司股东的净利润', '归属于上市公司股东的净利润', '归属于母公司所有者的净利润'),
    'ocf': ('经营活动产生的现金流量净额',),
    'capex': ('购建固定资产、无形资产和其他长期资产支付的现金',),
    'assets': ('资产总计',),
    'liabilities': ('负债合计',),
    'equity': ('所有者权益合计', '股东权益合计'),
    'eps': ('基本每股收益',),
    'shares': ('总股本', '股份总数'),
    'eps_basis_shares': ('发行在外普通股加权平均数', '普通股加权平均数'),
    'cash': ('货币资金',),
    'minority_equity': ('少数股东权益',),
}
UNITS = {'元': 'CNY', '千元': 'CNY_thousand', '万元': 'CNY_10000', '百万元': 'CNY_million', '亿元': 'CNY_100m',
         '股': 'shares', '万股': 'shares_10000', '亿股': 'shares_100m', '元/股': 'CNY/share'}
# Unit declarations such as "单位：千元" normally appear once per statement, on its first page;
# continuation pages inherit the last declaration in reading order (page order, then line order).
UNIT_DECL = re.compile(r'单位\s*[:：]\s*(?:人民币\s*)?(' +
                       '|'.join(re.escape(u) for u in sorted(UNITS, key=len, reverse=True)) +
                       r')(?=[\s（(）)，,。;；]|$)')


def declared_unit(line):
    m = UNIT_DECL.search(line)
    return UNITS.get(m.group(1)) if m else None


def ending_unit(text, prior_unit=None):
    state = prior_unit
    for line in text.splitlines():
        u = declared_unit(line)
        if u:
            state = u
    return state


def page_contexts(pages):
    """Unit declared on or before each page, in reading order."""
    out, state = [], None
    for p in pages:
        out.append(state)
        state = ending_unit(p['text'], state)
    return out


def normalize_local(x, u):
    if u == 'CNY_10000':
        return numeric(x) * 1e-5
    if u == 'shares_10000':
        return numeric(x) * 1e-5
    return normalize(numeric(x), u)


def row_candidates(text, metric, raw_unit, prior_unit=None):
    need(metric in LABELS, 'unsupported primary row label')
    need(raw_unit in UNITS.values(), 'unsupported primary unit')
    # Require an explicit printed unit: declared on this page before the row, or inherited
    # from the statement header on an earlier page via prior_unit. Per-share rows are
    # normally within monetary tables; also accept an explicit row-level per-share unit.
    clean = text.replace('\u00a0', ' ')
    lines = clean.splitlines()
    hits = []
    unit_names = [k for k, v in UNITS.items() if v == raw_unit]
    state = prior_unit
    for i, line in enumerate(lines):
        decl = declared_unit(line)
        if decl:
            state = decl
        compact = re.sub(r'\s+', '', line)
        for lab in LABELS[metric]:
            # A line may start with an enumerator, but must then contain the exact label.
            pattern = (r'^(?:(?:[一二三四五六七八九十]+[、.]|\d+[、.]|[（(][一二三四五六七八九十\d]+[）)]))?'
                       + re.escape(lab) + r'(?=[（(：:+\-\d]|$)')
            match = re.match(pattern, compact)
            if not match:
                continue
            # Only match numbers AFTER label in original line; do not guess across wrapped rows.
            labelmatch = re.search(r'\s*'.join(map(re.escape, lab)), line)
            if not labelmatch:
                continue
            tail = line[labelmatch.end():]
            nums = re.findall(r'(?<![\d.])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\d.])', tail)
            explicit = (state == raw_unit)
            if raw_unit == 'CNY/share':
                explicit = explicit or any(u in compact for u in unit_names)
            if explicit and nums:
                hits.append({'line': i + 1, 'label': lab, 'raw_numbers': nums, 'raw_unit': raw_unit, 'text': line.strip()})
    return hits


def verify_claim(store, claim, cutoff):
    day(cutoff)
    r = store.raw(claim['raw_id'])
    need(r['provider'] == 'cninfo' and r['kind'] == 'pdf' and r['origin'] == 'network', 'primary proof requires fetched official PDF')
    need(r['symbol'] == claim['symbol'], 'PDF symbol mismatch')
    f = store.db.execute('SELECT * FROM filings WHERE id=?', (claim['filing_id'],)).fetchone()
    need(f is not None, 'filing index missing')
    f = dict(f)
    need(f['symbol'] == r['symbol'] and f['url'] == r['url'] and f['published'] <= cutoff, 'PDF index/date mismatch')
    idx = store.raw(f['raw_id'])
    need(idx['origin'] == 'network' and idx['provider'] == 'cninfo', 'filing index is not fetched')
    # Validate that the filing row is actually present in archived source JSON.
    from datetime import datetime, timezone, timedelta
    from urllib.parse import urljoin
    items = json.loads(idx['body'])['announcements']
    matched = [x for x in items
               if str(x['announcementId']) == f['id'] and str(x['secCode']) == r['symbol'][:6]
               and urljoin('https://static.cninfo.com.cn/', x['adjunctUrl']) == r['url']
               and datetime.fromtimestamp(int(x['announcementTime']) / 1000, timezone(timedelta(hours=8))).date().isoformat() == f['published']]
    need(len(matched) == 1, 'filing metadata mismatch')
    pages = extract_pdf(store, r['id'])['pages']
    page = claim['page']
    need(type(page) is int and 1 <= page <= len(pages), 'invalid page')
    contexts = page_contexts(pages)
    candidates = row_candidates(pages[page - 1]['text'], claim['metric'], claim['raw_unit'], contexts[page - 1])
    line = claim.get('line')
    if line is not None:
        need(type(line) is int, 'line must be an integer')
        candidates = [c for c in candidates if c['line'] == line]
        need(len(candidates) == 1, f'line {line} does not identify a unique primary row/unit')
    else:
        need(len(candidates) == 1, f'expected exactly one primary row/unit on page, found {len(candidates)}; set line from find_primary_rows or suggest_primary_claims')
    row = candidates[0]
    col = claim['numeric_index']
    need(type(col) is int and 0 <= col < len(row['raw_numbers']), 'invalid numeric index')
    v = normalize_local(row['raw_numbers'][col].replace(',', ''), claim['raw_unit'])
    expected = numeric(claim['expected_value'])
    vendor_fact_id = claim.get('vendor_fact_id')
    vendor_fact = None
    if vendor_fact_id is not None:
        need(isinstance(vendor_fact_id, str) and vendor_fact_id, 'invalid vendor_fact_id')
        fr = store.db.execute('SELECT f.*, r.provider AS provider FROM facts f JOIN raw r ON r.id=f.raw_id WHERE f.id=?', (vendor_fact_id,)).fetchone()
        need(fr is not None, 'vendor fact missing')
        vendor_fact = dict(fr)
        need(vendor_fact['symbol'] == r['symbol'] and vendor_fact['metric'] == claim['metric'], 'vendor fact binding mismatch')
        if 'period' in claim:
            need(vendor_fact['period'] == day(claim['period']), 'vendor fact period mismatch')
        if 'scope' in claim:
            need(claim['scope'] == vendor_fact['scope'], 'vendor fact scope mismatch')
        need(vendor_fact['published'] <= cutoff, 'vendor fact future publication')
        need(close(vendor_fact['value'], expected, 1e-9), 'expected_value not bound to vendor fact')
        expected_source = 'archived_fact'
    else:
        expected_source = 'caller_supplied'
    need(close(v, expected, .0005), 'primary numeric mismatch')
    result = {'metric': claim['metric'], 'value': v, 'symbol': r['symbol'], 'published': f['published'],
              'pdf_sha256': r['digest'], 'raw_id': r['id'], 'page': page, 'line': row['line'],
              'numeric_index': col, 'expected_value': expected, 'expected_value_source': expected_source,
              'vendor_fact_id': vendor_fact_id, 'row': row, 'status': 'NUMERIC_MATCH', 'semantic_status': 'UNKNOWN',
              'warning': 'Column, reporting period, scope and footnote interpretation still require independent review.'}
    if vendor_fact is not None:
        result['vendor_fact'] = {k: vendor_fact[k] for k in ('id', 'metric', 'period', 'published', 'scope', 'unit', 'value', 'provider', 'raw_id')}
    return result
