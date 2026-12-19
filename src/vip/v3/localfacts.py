"""Explicit-unit local CSV import; never upgrade an uploaded spreadsheet to verified primary evidence."""
import csv,io
from .store import need,day,numeric
from ..engine import normalize,close
FIELDS={'symbol','metric','period','published','scope','raw_value','raw_unit','normalized_value','unit','source_url','locator'}
UNITS={'CNY_bn':('CNY','CNY_thousand','CNY_million','CNY_100m','CNY_bn'),'shares_bn':('shares','shares_100m','shares_bn'),'ratio':('ratio','percent'),'CNY/share':('CNY/share',),'GWh':('GWh',)}
def parse(r):
    data=csv.DictReader(io.StringIO(r['body'].decode('utf-8-sig')));need(data.fieldnames is not None and FIELDS<=set(data.fieldnames),'explicit raw-unit and normalized-value CSV schema required');out=[]
    for i,x in enumerate(data,2):
        need(x['symbol']==r['symbol'],'CSV symbol mismatch');need(x['unit'] in UNITS and x['raw_unit'] in UNITS[x['unit']],'CSV unit dimension mismatch');v=normalize(numeric(x['raw_value']),x['raw_unit']);need(close(v,numeric(x['normalized_value']),1e-9),'CSV source conversion mismatch (possible 10x error)');need(x['source_url'].startswith('https://') and x['locator'] and x['scope'] and x['metric'],'CSV provenance missing');out.append(dict(symbol=x['symbol'],metric=x['metric'],period=day(x['period']),published=day(x['published']),scope=x['scope'],unit=x['unit'],value=v,raw_value=x['raw_value'],raw_unit=x['raw_unit'],locator=f'CSV row {i}; {x["source_url"]}; {x["locator"]}'))
    need(out,'empty CSV');return out
