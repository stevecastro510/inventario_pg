"""Sustituto de psycopg SOLO para pruebas locales: ejecuta el SQL de la app sobre SQLite."""
import os, re, sqlite3, unicodedata
from datetime import datetime
from . import errors, rows

sqlite3.register_adapter(datetime, lambda d: d.isoformat(" "))
_TS = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(\.\d+)?\+00:00$")

def _tr(sql):
    sql = sql.replace("%s", "?")
    sql = re.sub(r"\s+FOR UPDATE", "", sql)
    return sql

class Cursor:
    def __init__(self, con): self.con = con; self.cur = con.raw.cursor(); self.rowcount = -1
    def __enter__(self): return self
    def __exit__(self, *a): self.cur.close()
    def execute(self, sql, params=None):
        try:
            self.cur.execute(_tr(sql), params or ())
        except sqlite3.IntegrityError as e:
            if "UNIQUE" in str(e): raise errors.UniqueViolation(str(e))
            raise errors.CheckViolation(str(e))
        self.rowcount = self.cur.rowcount
        return self
    def _row(self, r):
        if r is None: return None
        d = {}
        for k in r.keys():
            v = r[k]
            if isinstance(v, str) and _TS.match(v): v = datetime.fromisoformat(v)   # como entrega PostgreSQL
            d[k] = v
        return d
    def fetchall(self): return [self._row(r) for r in self.cur.fetchall()]
    def fetchone(self): return self._row(self.cur.fetchone())

class Connection:
    def __init__(self):
        self.raw = sqlite3.connect(os.environ["SHIM_DB"]); self.raw.row_factory = sqlite3.Row
        self.raw.execute("PRAGMA foreign_keys=ON")
        def norm(t):
            t = unicodedata.normalize("NFD", str(t or "").lower()); return "".join(c for c in t if unicodedata.category(c) != "Mn")
        self.raw.create_function("norm", 1, norm)
    def cursor(self): return Cursor(self)
    def execute(self, sql, params=None): return Cursor(self).execute(sql, params)
    def commit(self): self.raw.commit()
    def rollback(self): self.raw.rollback()
    def close(self): self.raw.close()
    def __enter__(self): return self
    def __exit__(self, exc, *a):
        (self.raw.rollback if exc else self.raw.commit)(); self.raw.close()

def connect(conninfo="", **kw): return Connection()
