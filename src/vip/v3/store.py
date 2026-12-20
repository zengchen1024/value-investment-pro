"""Append-only raw snapshots + derived facts, with byte-level provenance."""
import sqlite3, hashlib, json, math
from datetime import date, datetime, timezone
from pathlib import Path
from ..schema import classify_connection, create_current_schema

class ArchiveIntegrityError(ValueError):
    """Stored archive bytes/metadata failed integrity verification."""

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
        try:
            self.db.execute('PRAGMA foreign_keys=ON')
            self.db.execute('PRAGMA busy_timeout=5000')
            info=classify_connection(self.db)
            state=info['state']
            if state=='blank':
                try:
                    self.db.execute('BEGIN IMMEDIATE')
                    create_current_schema(self.db)
                    info=classify_connection(self.db)
                    if info['state']!='current_v1':
                        raise ValueError(f'failed to initialize database schema: {info["problems"]}')
                    fk=list(self.db.execute('PRAGMA foreign_key_check'))
                    if fk:raise ValueError('failed to initialize database schema: foreign key violations')
                    integrity=[str(r[0]) for r in self.db.execute('PRAGMA integrity_check')]
                    if integrity!=['ok']:raise ValueError('failed to initialize database schema: integrity_check '+str(integrity))
                    self.db.execute('COMMIT')
                except Exception:
                    try:self.db.execute('ROLLBACK')
                    except sqlite3.Error:pass
                    raise
            elif state in ('legacy_v0','current_v1'):
                # Known legacy v0 databases remain readable/writable without automatic
                # migration; explicit migration is performed by `vip db migrate`.
                pass
            else:
                raise ValueError(f"database schema state '{state}' (user_version={info['user_version']}) is not supported; refusing to modify: {self.path}: {info['problems']}")
            self.schema_state=info['state']
            self.schema_version=info['user_version']
        except sqlite3.DatabaseError as exc:
            self.db.close()
            raise ValueError(f'database unreadable or corrupt: {self.path}: {exc}') from None
        except Exception:
            self.db.close()
            raise
    def close(self): self.db.close()
    def __enter__(self): return self
    def __exit__(self,*args): self.close()
    def save(self,provider,kind,symbol,url,body,origin='fixture'):
        need(origin in ('network','fixture','local'),'invalid origin');need(isinstance(body,bytes) and 0<len(body)<=50_000_000,'raw size limit')
        digest=sha(body); ident=sha(canonical([provider,kind,symbol,url,origin,digest])); now=datetime.now(timezone.utc).isoformat()
        with self.db:self.db.execute('INSERT INTO raw VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET retrieved=excluded.retrieved',(ident,provider,kind,symbol,url,now,origin,digest,body))
        return ident
    def raw(self,i):
        r=self.db.execute('SELECT * FROM raw WHERE id=?',(i,)).fetchone()
        if r is None:raise ArchiveIntegrityError('raw snapshot missing')
        r=dict(r)
        if sha(r['body'])!=r['digest']:raise ArchiveIntegrityError('raw hash mismatch')
        if sha(canonical([r[k] for k in ('provider','kind','symbol','url','origin','digest')]))!=i:raise ArchiveIntegrityError('raw identity mismatch')
        return r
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
