# SPDX-License-Identifier: GPL-3.0-only
# AyuGhost: modified source version, 2026-11-14.
# AyuGhost changes maintained by @internetmodel and @skerbio.
# Original feature basis: re:extera by @bleizix and @shikaatux.
# See LICENSE and NOTICE for licensing and attribution.

"""Local archive. Keeps the previous AyuGhost tables and adds account-scoped snapshots."""
import sqlite3
import threading
import time
import queue

SCHEMA = '''
CREATE TABLE IF NOT EXISTS deleted_keys(did INTEGER NOT NULL,mid INTEGER NOT NULL,ts INTEGER NOT NULL,PRIMARY KEY(did,mid));
CREATE TABLE IF NOT EXISTS message_edits(did INTEGER NOT NULL,mid INTEGER NOT NULL,ver INTEGER NOT NULL,date INTEGER NOT NULL,data BLOB NOT NULL,PRIMARY KEY(did,mid,ver));
CREATE TABLE IF NOT EXISTS exception_users(did INTEGER NOT NULL,exception_reading INTEGER DEFAULT 0 NOT NULL,exception_typing INTEGER DEFAULT 0 NOT NULL,PRIMARY KEY(did));
CREATE TABLE IF NOT EXISTS regex_filters(regex TEXT NOT NULL PRIMARY KEY);
CREATE TABLE IF NOT EXISTS shadowban_users(user_id INTEGER PRIMARY KEY,hide_dialog INTEGER DEFAULT 1,hide_in_groups INTEGER DEFAULT 1,added_ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS source_deleted_keys(account INTEGER NOT NULL,did INTEGER NOT NULL,mid INTEGER NOT NULL,PRIMARY KEY(account,did,mid));
CREATE TABLE IF NOT EXISTS source_snapshots(account INTEGER NOT NULL,did INTEGER NOT NULL,mid INTEGER NOT NULL,date INTEGER NOT NULL,text TEXT NOT NULL,data BLOB,deleted INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(account,did,mid));
CREATE TABLE IF NOT EXISTS source_edits(account INTEGER NOT NULL,did INTEGER NOT NULL,mid INTEGER NOT NULL,ver INTEGER NOT NULL,date INTEGER NOT NULL,text TEXT NOT NULL,data BLOB,PRIMARY KEY(account,did,mid,ver));
CREATE INDEX IF NOT EXISTS source_deleted ON source_snapshots(account,deleted,did);
'''

class Archive:
    def __init__(self, path):
        self.lock=threading.RLock()
        self.db=sqlite3.connect(str(path),check_same_thread=False,timeout=5)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=NORMAL')
        with self.db:self.db.executescript(SCHEMA)
        self.deleted=set(self.db.execute('SELECT did,mid FROM deleted_keys'))
        self.scoped_deleted=set(self.db.execute('SELECT account,did,mid FROM source_deleted_keys'))
        # Existing snapshots already contain account-scoped deletion status.
        self.scoped_deleted.update(self.db.execute('SELECT account,did,mid FROM source_snapshots WHERE deleted=1'))
        self.legacy_deleted=self.deleted-{(d,m) for a,d,m in self.scoped_deleted}
        self.exceptions={r[0]:(r[1],r[2]) for r in self.db.execute('SELECT * FROM exception_users')}
        self.hidden={r[0]:(bool(r[1]),bool(r[2])) for r in self.db.execute('SELECT user_id,hide_dialog,hide_in_groups FROM shadowban_users')}
        self.filters=[r[0] for r in self.db.execute('SELECT regex FROM regex_filters ORDER BY regex')]
        self.jobs=queue.Queue();self.closed=False;self.write_error=None
        self.worker=threading.Thread(target=self._run,name='AyuGhostArchive',daemon=True);self.worker.start()
    def close(self):
        if self.closed:return
        self.closed=True
        self.jobs.put(None);self.worker.join()
        with self.lock:self.db.close()
    def _run(self):
        stopping=False
        while not stopping:
            first=self.jobs.get();batch=[first]
            for _ in range(127):
                try:batch.append(self.jobs.get_nowait())
                except queue.Empty:break
            deliveries=[]
            try:
                with self.lock,self.db:
                    for job in batch:
                        if job is None:stopping=True;continue
                        kind,args=job
                        if kind=='snapshot':self._write_snapshot(*args)
                        elif kind=='mark':self._write_mark(*args)
                        elif kind=='read':
                            fn,callback=args
                            try:deliveries.append((callback,fn(),None))
                            except Exception as e:deliveries.append((callback,None,e))
                # UI handoff errors must never roll back archived messages.
                for callback,result,error in deliveries:
                    try:callback(result,error)
                    except Exception:pass
            except Exception as e:self.write_error=str(e)
            finally:
                for job in batch:self.jobs.task_done()
    def flush(self):
        if threading.current_thread() is not self.worker:self.jobs.join()
        if self.write_error:raise RuntimeError('Archive write failed: '+self.write_error)
    def read_async(self,fn,callback):
        if not self.closed:self.jobs.put(('read',(fn,callback)))
    def snapshot(self,*args,**kwargs):
        if self.closed:return
        # Queue immutable Python data, never live Java message objects.
        names=('account','did','mid','date','text','data','edited')
        values=dict(zip(names,args));values.update(kwargs)
        payload=tuple(values.get(n,False if n=='edited' else None) for n in names)
        self.jobs.put(('snapshot',payload))
    def mark(self,account,did,mids):
        fresh=[]
        for mid in mids:
            key=(int(account),int(did),int(mid))
            if key in self.scoped_deleted:continue
            self.scoped_deleted.add(key);self.deleted.add(key[1:]);self.legacy_deleted.discard(key[1:]);fresh.append(int(mid))
        if fresh and not self.closed:self.jobs.put(('mark',(int(account),int(did),tuple(fresh))))

    def _write_snapshot(self, account,did,mid,date,text,data=None,edited=False):
        key=(int(account),int(did),int(mid))
        old=self.db.execute('SELECT date,text,data,deleted FROM source_snapshots WHERE account=? AND did=? AND mid=?',key).fetchone()
        if old and data is None:data=old[2]
        if old and (old[0],old[1],old[2])==(int(date),str(text),data):return
        if edited and old and (old[1]!=text or old[2]!=data):
            seq=self.db.execute('SELECT COALESCE(MAX(ver),-1)+1 FROM source_edits WHERE account=? AND did=? AND mid=?',key).fetchone()[0]
            if seq==0:
                self.db.execute('INSERT INTO source_edits VALUES(?,?,?,?,?,?,?)',key+(0,old[0],old[1],old[2]));seq=1
            self.db.execute('INSERT INTO source_edits VALUES(?,?,?,?,?,?,?)',key+(seq,int(date),str(text),data))
        self.db.execute('INSERT OR REPLACE INTO source_snapshots VALUES(?,?,?,?,?,?,?)',key+(int(date),str(text),data,old[3] if old else int(self.is_deleted(did,mid,account))))
    def _write_mark(self, account,did,mids):
        now=int(time.time())
        for mid in mids:
            self.deleted.add((int(did),int(mid)))
            self.scoped_deleted.add((int(account),int(did),int(mid)))
            self.legacy_deleted.discard((int(did),int(mid)))
            self.db.execute('INSERT OR IGNORE INTO source_deleted_keys VALUES(?,?,?)',(int(account),int(did),int(mid)))
            self.db.execute('INSERT OR IGNORE INTO deleted_keys VALUES(?,?,?)',(int(did),int(mid),now))
            self.db.execute('UPDATE source_snapshots SET deleted=1 WHERE account=? AND did=? AND mid=?',(int(account),int(did),int(mid)))
    def is_deleted(self,did,mid,account=None):
        key=(int(did),int(mid))
        if account is None:return key in self.deleted
        return (int(account),*key) in self.scoped_deleted or key in self.legacy_deleted
    def exception(self,did):return self.exceptions.get(int(did),(0,0))
    def set_exception(self,did,reading,typing):
        with self.lock,self.db:
            self.db.execute('INSERT OR REPLACE INTO exception_users VALUES(?,?,?)',(int(did),int(reading),int(typing)))
            self.exceptions[int(did)]=(int(reading),int(typing))
    def set_hidden(self,uid,dialog=True,groups=True):
        with self.lock,self.db:
            self.db.execute('INSERT OR REPLACE INTO shadowban_users VALUES(?,?,?,?)',(int(uid),int(dialog),int(groups),int(time.time())))
            self.hidden[int(uid)]=(bool(dialog),bool(groups))
    def remove_hidden(self,uid):
        with self.lock,self.db:self.db.execute('DELETE FROM shadowban_users WHERE user_id=?',(int(uid),));self.hidden.pop(int(uid),None)
    def set_filters(self,patterns):
        with self.lock,self.db:
            self.db.execute('DELETE FROM regex_filters')
            self.db.executemany('INSERT OR IGNORE INTO regex_filters VALUES(?)',[(p,) for p in patterns])
            self.filters=list(dict.fromkeys(patterns))
    def list_deleted(self,account,did=None,limit=100):
        self.flush()
        with self.lock:
            if did is None:return self.db.execute('SELECT did,mid,date,text FROM source_snapshots WHERE account=? AND deleted=1 ORDER BY date DESC LIMIT ?',(int(account),limit)).fetchall()
            return self.db.execute('SELECT did,mid,date,text FROM source_snapshots WHERE account=? AND deleted=1 AND did=? ORDER BY date DESC LIMIT ?',(int(account),int(did),limit)).fetchall()
    def history(self,account,did,mid):
        self.flush()
        with self.lock:return self.db.execute('SELECT date,text,data FROM source_edits WHERE account=? AND did=? AND mid=? ORDER BY ver',(int(account),int(did),int(mid))).fetchall()
    def legacy_history(self,did,mid):
        self.flush()
        with self.lock:return self.db.execute('SELECT date,data FROM message_edits WHERE did=? AND mid=? ORDER BY ver',(int(did),int(mid))).fetchall()
    def clear_archive(self):
        self.flush()
        with self.lock,self.db:
            for table in ('deleted_keys','message_edits','source_snapshots','source_edits','source_deleted_keys'):self.db.execute('DELETE FROM '+table)
            self.deleted.clear();self.scoped_deleted.clear();self.legacy_deleted.clear()
