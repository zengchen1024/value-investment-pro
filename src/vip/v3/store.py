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

def snapshot_content_id(snapshot):
    """Recompute the deterministic content ID from a persisted snapshot object."""
    need(isinstance(snapshot,dict) and isinstance(snapshot.get('facts'),list),'invalid snapshot payload')
    facts=sorted(snapshot['facts'],key=lambda f:(f['metric'],f['period'],f['scope'],f['unit'],f['id']))
    payload={'symbol':snapshot['symbol'],'cutoff':snapshot['cutoff'],
             'selection_policy_version':snapshot['selection_policy_version'],
             'facts':[{'id':f['id'],'value':f['value']} for f in facts],
             'conflicts':snapshot.get('conflicts',[]),'revisions':snapshot.get('revisions',[])}
    return sha(canonical(payload))

class Store:
    def __init__(self,path):
        # Capture one absolute resolved path at open time so path-based locks and
        # SQLite itself refer to the same file even if the process cwd changes later.
        self.path=Path(path).expanduser().resolve();self.path.parent.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(self.path);self.db.row_factory=sqlite3.Row
        try:
            self.db.execute('PRAGMA foreign_keys=ON')
            self.db.execute('PRAGMA busy_timeout=5000')
            info=classify_connection(self.db)
            state=info['state']
            if state=='blank':
                try:
                    self.db.execute('BEGIN IMMEDIATE')
                    # Another opener may have initialized the blank file while we
                    # waited for the write lock; re-classify before running DDL.
                    info=classify_connection(self.db)
                    if info['state']=='blank':
                        create_current_schema(self.db)
                        info=classify_connection(self.db)
                    if info['state']!='current_v3':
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
            elif state in ('legacy_v0','legacy_v1','legacy_v2','current_v3'):
                # Known older schemas remain readable without automatic migration;
                # explicit migration is performed by `vip db migrate`. Persistence
                # features that require v2/v3 fail clearly on older schemas.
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
        if self.schema_version>=2:
            with self.db:
                row=self.db.execute('SELECT id, retrieved FROM raw WHERE id=?',(ident,)).fetchone()
                if row is None:
                    self.db.execute('INSERT INTO raw VALUES(?,?,?,?,?,?,?,?,?)',(ident,provider,kind,symbol,url,now,origin,digest,body))
                    self.db.execute('INSERT INTO raw_observations VALUES(?,?,?,?)',(ident,now,now,'exact'))
                else:
                    # Content-addressed raw bytes are immutable; first_retrieved/quality stay fixed
                    # while raw.retrieved/last_retrieved track the latest observation time.
                    obs=self.db.execute('SELECT first_retrieved, first_retrieved_quality FROM raw_observations WHERE raw_id=?',(ident,)).fetchone()
                    if obs is not None:
                        first=obs['first_retrieved'];quality=obs['first_retrieved_quality']
                    else:
                        first=row['retrieved'];quality='inferred_from_last_retrieved'
                    self.db.execute('UPDATE raw SET retrieved=? WHERE id=?',(now,ident))
                    self.db.execute('INSERT INTO raw_observations VALUES(?,?,?,?) ON CONFLICT(raw_id) DO UPDATE SET last_retrieved=excluded.last_retrieved',(ident,first,now,quality))
        else:
            with self.db:self.db.execute('INSERT INTO raw VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET retrieved=excluded.retrieved',(ident,provider,kind,symbol,url,now,origin,digest,body))
        return ident
    def raw(self,i):
        if self.schema_version>=2:
            r=self.db.execute('SELECT r.*, o.first_retrieved, o.last_retrieved, o.first_retrieved_quality FROM raw r LEFT JOIN raw_observations o ON o.raw_id=r.id WHERE r.id=?',(i,)).fetchone()
        else:
            r=self.db.execute('SELECT * FROM raw WHERE id=?',(i,)).fetchone()
        if r is None:raise ArchiveIntegrityError('raw snapshot missing')
        r=dict(r)
        if sha(r['body'])!=r['digest']:raise ArchiveIntegrityError('raw hash mismatch')
        if sha(canonical([r[k] for k in ('provider','kind','symbol','url','origin','digest')]))!=i:raise ArchiveIntegrityError('raw identity mismatch')
        if self.schema_version>=2:
            if r.get('first_retrieved') is None or r.get('last_retrieved') is None or r.get('first_retrieved_quality') is None:
                raise ArchiveIntegrityError('raw observation timestamps missing')
        else:
            r['first_retrieved']=r['retrieved'];r['last_retrieved']=r['retrieved'];r['first_retrieved_quality']='legacy_unavailable'
        return r
    def add(self,raw_id,rows):
        r=self.raw(raw_id)
        with self.db:
            for f in rows:
                need(f['symbol']==r['symbol'],'symbol mismatch');day(f['period']);day(f['published']);need(f['period']<=f['published'],'publication precedes period')
                ident=sha(canonical([raw_id,f]));self.db.execute('INSERT OR IGNORE INTO facts VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(ident,raw_id,f['symbol'],f['metric'],f['period'],f['published'],f['scope'],f['unit'],numeric(f['value']),str(f['raw_value']),f['raw_unit'],f['locator']))
    def facts(self,symbol,cutoff,metric=None):
        day(cutoff)
        if self.schema_version>=2:
            q='SELECT f.*,r.provider,r.origin,r.url,r.digest,r.retrieved,o.first_retrieved,o.last_retrieved,o.first_retrieved_quality FROM facts f JOIN raw r ON r.id=f.raw_id LEFT JOIN raw_observations o ON o.raw_id=r.id WHERE f.symbol=? AND f.period<=? AND f.published<=?'
        else:
            q="SELECT f.*,r.provider,r.origin,r.url,r.digest,r.retrieved,r.retrieved AS first_retrieved,r.retrieved AS last_retrieved,'legacy_unavailable' AS first_retrieved_quality FROM facts f JOIN raw r ON r.id=f.raw_id WHERE f.symbol=? AND f.period<=? AND f.published<=?"
        args=[symbol,cutoff,cutoff]
        if metric:q+=' AND f.metric=?';args.append(metric)
        rows=[dict(r) for r in self.db.execute(q+' ORDER BY f.period,f.published,f.id',args)]
        if self.schema_version>=2:
            for row in rows:
                if row.get('first_retrieved') is None or row.get('last_retrieved') is None:
                    raise ArchiveIntegrityError('raw observation timestamps missing for raw '+str(row.get('raw_id')))
        return rows
    def save_run(self,symbol,cutoff,case,result):
        body=canonical({'case':case,'result':result});i=sha(body)
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO runs VALUES(?,?,?,?,?)',(i,symbol,day(cutoff),body,datetime.now(timezone.utc).isoformat()))
            if self.schema_version>=2:
                sid=(result.get('data') or {}).get('snapshot_id') if isinstance(result,dict) else None
                if sid:
                    self.db.execute('INSERT OR IGNORE INTO run_snapshots(run_id,snapshot_id) VALUES(?,?)',(i,sid))
        return i
    def load_run(self,i):
        r=self.db.execute('SELECT * FROM runs WHERE id=?',(i,)).fetchone();need(r is not None,'run missing');need(sha(r['body'])==i,'run hash mismatch');return json.loads(r['body'])
    def save_snapshot(self,snapshot):
        need(self.schema_version>=2,'database schema migration required to persist snapshots')
        need(isinstance(snapshot,dict) and isinstance(snapshot.get('snapshot_id'),str),'invalid snapshot')
        sid=snapshot['snapshot_id']
        if snapshot_content_id(snapshot)!=sid:raise ArchiveIntegrityError('snapshot content ID mismatch')
        body=canonical(snapshot);digest=sha(body)
        with self.db:
            row=self.db.execute('SELECT body,digest FROM snapshots WHERE snapshot_id=?',(sid,)).fetchone()
            if row is not None:
                if sha(bytes(row['body']))!=row['digest'] or bytes(row['body'])!=body:
                    raise ArchiveIntegrityError('persisted snapshot conflict: '+sid)
                return sid
            self.db.execute('INSERT INTO snapshots VALUES(?,?,?,?,?,?)',
                            (sid,snapshot['symbol'],snapshot['cutoff'],body,digest,datetime.now(timezone.utc).isoformat()))
            for f in snapshot.get('facts',[]):
                self.db.execute('INSERT INTO snapshot_facts VALUES(?,?,?,?,?,?,?)',
                                (sid,f['id'],f['metric'],f['period'],f['scope'],f['unit'],numeric(f['value'])))
        return sid
    def load_snapshot(self,snapshot_id):
        need(self.schema_version>=2,'database schema migration required to load persisted snapshots')
        row=self.db.execute('SELECT * FROM snapshots WHERE snapshot_id=?',(snapshot_id,)).fetchone()
        if row is None:raise ArchiveIntegrityError('persisted snapshot missing')
        body=bytes(row['body'])
        if sha(body)!=row['digest']:raise ArchiveIntegrityError('persisted snapshot hash mismatch')
        try:snap=json.loads(body)
        except Exception:raise ArchiveIntegrityError('persisted snapshot JSON invalid') from None
        if not isinstance(snap,dict) or snap.get('snapshot_id')!=snapshot_id or snap.get('symbol')!=row['symbol'] or snap.get('cutoff')!=row['cutoff']:
            raise ArchiveIntegrityError('persisted snapshot identity mismatch')
        if snapshot_content_id(snap)!=snapshot_id:raise ArchiveIntegrityError('persisted snapshot content ID mismatch')
        rows={r['fact_id']:dict(r) for r in self.db.execute('SELECT fact_id,metric,period,scope,unit,value FROM snapshot_facts WHERE snapshot_id=?',(snapshot_id,))}
        expected={f['id']:f for f in snap.get('facts',[])}
        if set(rows)!=set(expected):raise ArchiveIntegrityError('persisted snapshot fact IDs mismatch')
        for fid,f in expected.items():
            r=rows[fid]
            if r['metric']!=f['metric'] or r['period']!=f['period'] or r['scope']!=f['scope'] or r['unit']!=f['unit'] or abs(r['value']-numeric(f['value']))>1e-12:
                raise ArchiveIntegrityError('persisted snapshot fact mismatch: '+fid)
            archived=self.db.execute('SELECT metric,period,scope,unit,value FROM facts WHERE id=?',(fid,)).fetchone()
            if archived is None or archived['metric']!=r['metric'] or archived['period']!=r['period'] or archived['scope']!=r['scope'] or archived['unit']!=r['unit'] or abs(archived['value']-r['value'])>1e-12:
                raise ArchiveIntegrityError('persisted snapshot fact does not match archived fact: '+fid)
        return snap
    def run_snapshot(self,run_id):
        if self.schema_version<2:return None
        r=self.db.execute('SELECT snapshot_id FROM run_snapshots WHERE run_id=?',(run_id,)).fetchone()
        return r['snapshot_id'] if r else None
