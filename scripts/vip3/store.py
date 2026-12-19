"""Append-only raw snapshots + derived facts, with byte-level provenance."""
import sqlite3, hashlib, json, math
from datetime import date, datetime, timezone
from pathlib import Path

def need(ok,msg):
    if not ok: raise ValueError(msg)
def day(s): return date.fromisoformat(s).isoformat()
def sha(b): return hashlib.sha256(b).hexdigest()
def canonical(x): return json.dumps(x,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
def numeric(x):
    need(type(x) in (int,float,str),'invalid numeric type')
    y=float(x);need(math.isfinite(y),'nonfinite value');return y
class Store:
    def __init__(self,path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(self.path);self.db.row_factory=sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS raw(id TEXT PRIMARY KEY, provider TEXT NOT NULL, kind TEXT NOT NULL, symbol TEXT NOT NULL, url TEXT NOT NULL, retrieved TEXT NOT NULL, origin TEXT NOT NULL, digest TEXT NOT NULL, body BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS facts(id TEXT PRIMARY KEY, raw_id TEXT NOT NULL REFERENCES raw(id), symbol TEXT NOT NULL, metric TEXT NOT NULL, period TEXT NOT NULL, published TEXT NOT NULL, scope TEXT NOT NULL, unit TEXT NOT NULL, value REAL NOT NULL, raw_value TEXT NOT NULL, raw_unit TEXT NOT NULL, locator TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS fact_lookup ON facts(symbol,metric,period,published);
        CREATE TABLE IF NOT EXISTS filings(id TEXT PRIMARY KEY, raw_id TEXT NOT NULL REFERENCES raw(id), symbol TEXT NOT NULL, published TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, symbol TEXT NOT NULL, cutoff TEXT NOT NULL, body BLOB NOT NULL, created TEXT NOT NULL);
        ''')
    def close(self): self.db.close()
    def __enter__(self): return self
    def __exit__(self,*args): self.close()
    def save(self,provider,kind,symbol,url,body,origin='fixture'):
        need(origin in ('network','fixture','local'),'invalid origin');need(isinstance(body,bytes) and 0<len(body)<=50_000_000,'raw size limit')
        digest=sha(body); ident=sha(canonical([provider,kind,symbol,url,origin,digest])); now=datetime.now(timezone.utc).isoformat()
        with self.db:self.db.execute('INSERT OR IGNORE INTO raw VALUES(?,?,?,?,?,?,?,?,?)',(ident,provider,kind,symbol,url,now,origin,digest,body))
        return ident
    def raw(self,i):
        r=self.db.execute('SELECT * FROM raw WHERE id=?',(i,)).fetchone();need(r is not None,'raw snapshot missing');r=dict(r);need(sha(r['body'])==r['digest'],'raw hash mismatch');need(sha(canonical([r[k] for k in ('provider','kind','symbol','url','origin','digest')]))==i,'raw identity mismatch');return r
    def add(self,raw_id,rows):
        r=self.raw(raw_id)
        with self.db:
            for f in rows:
                need(f['symbol']==r['symbol'],'symbol mismatch');day(f['period']);day(f['published']);need(f['period']<=f['published'],'publication precedes period')
                ident=sha(canonical([raw_id,f]));self.db.execute('INSERT OR IGNORE INTO facts VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(ident,raw_id,f['symbol'],f['metric'],f['period'],f['published'],f['scope'],f['unit'],numeric(f['value']),str(f['raw_value']),f['raw_unit'],f['locator']))
    def facts(self,symbol,cutoff,metric=None):
        day(cutoff);q='SELECT f.*,r.provider,r.origin,r.url,r.digest,r.retrieved FROM facts f JOIN raw r ON r.id=f.raw_id WHERE f.symbol=? AND f.period<=? AND f.published<=?';args=[symbol,cutoff,cutoff]
        if metric:q+=' AND f.metric=?';args.append(metric)
        return [dict(r) for r in self.db.execute(q+' ORDER BY f.period,f.published,f.id',args)]
    def save_run(self,symbol,cutoff,case,result):
        body=canonical({'case':case,'result':result});i=sha(body)
        with self.db:self.db.execute('INSERT OR IGNORE INTO runs VALUES(?,?,?,?,?)',(i,symbol,day(cutoff),body,datetime.now(timezone.utc).isoformat()))
        return i
    def load_run(self,i):
        r=self.db.execute('SELECT * FROM runs WHERE id=?',(i,)).fetchone();need(r is not None,'run missing');need(sha(r['body'])==i,'run hash mismatch');return json.loads(r['body'])
