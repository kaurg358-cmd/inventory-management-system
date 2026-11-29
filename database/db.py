import base64
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlparse

import requests

from config import Config

class DatabaseError(Exception):
    """Unified database error preserving constraint context."""

class UniqueConstraintError(DatabaseError):
    """Raised on unique constraint violations."""

class ForeignKeyConstraintError(DatabaseError):
    """Raised on foreign key constraint violations."""

def _classify_error(exc: Exception) -> DatabaseError:
    msg = str(exc)
    lower = msg.lower()
    if "unique" in lower or "duplicate key" in lower or "23505" in lower:
        return UniqueConstraintError(msg)
    if "foreign key" in lower or "23503" in lower:
        return ForeignKeyConstraintError(msg)
    return DatabaseError(msg)

def _translate_qmark_to_pg(sql: str) -> str:
    """Replace ? parameter placeholders outside single-quoted string literals with %s."""
    out: list[str] = []
    in_single = False
    i = 0
    while i < len(sql):
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < len(sql) and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif ch == "?" and not in_single:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)

def _adapt_schema_for_postgres(schema_sql: str) -> list[str]:
    """Convert SQLite schema DDL into PostgreSQL-compatible statements."""
    adapted = schema_sql.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
    adapted = re.sub(r"\bREAL\b", "DOUBLE PRECISION", adapted)
    lines = [ln for ln in adapted.splitlines() if not ln.strip().startswith("--")]
    cleaned = "\n".join(lines)
    return [stmt.strip() for stmt in cleaned.split(";") if stmt.strip()]

class SQLiteSession:
    """Session wrapper around sqlite3 connection."""

    dialect = "sqlite"

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> int:
        try:
            cur = self.conn.execute(sql, tuple(params))
            return cur.rowcount if cur.rowcount is not None else 0
        except sqlite3.IntegrityError as exc:
            raise _classify_error(exc) from exc
        except sqlite3.Error as exc:
            raise DatabaseError(str(exc)) from exc

    def insert(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> int:
        try:
            cur = self.conn.execute(sql, tuple(params))
            return int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise _classify_error(exc) from exc
        except sqlite3.Error as exc:
            raise DatabaseError(str(exc)) from exc

    def fetchone(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> dict[str, Any] | None:
        try:
            cur = self.conn.execute(sql, tuple(params))
            row = cur.fetchone()
            return dict(row) if row is not None else None
        except sqlite3.Error as exc:
            raise DatabaseError(str(exc)) from exc

    def fetchall(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> list[dict[str, Any]]:
        try:
            cur = self.conn.execute(sql, tuple(params))
            return [dict(r) for r in cur.fetchall()]
        except sqlite3.Error as exc:
            raise DatabaseError(str(exc)) from exc

class TursoSession:
    """Session wrapper using Turso Hrana v2 HTTP pipeline API."""

    dialect = "sqlite"

    def __init__(self, base_url: str, auth_token: str, http: requests.Session | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.auth_token = auth_token
        self.http = http or requests.Session()
        self.baton: str | None = None
        self.sticky_base_url: str | None = None

    @staticmethod
    def _encode_arg(val: Any) -> dict[str, Any]:
        if val is None:
            return {"type": "null"}
        if isinstance(val, bool):
            return {"type": "integer", "value": "1" if val else "0"}
        if isinstance(val, int):
            return {"type": "integer", "value": str(val)}
        if isinstance(val, float):
            return {"type": "float", "value": val}
        if isinstance(val, bytes):
            return {"type": "blob", "base64": base64.b64encode(val).decode("ascii")}
        return {"type": "text", "value": str(val)}

    @staticmethod
    def _decode_cell(cell: dict[str, Any]) -> Any:
        ctype = cell.get("type")
        if ctype == "null":
            return None
        if ctype == "integer":
            return int(cell["value"])
        if ctype == "float":
            return float(cell["value"])
        if ctype == "blob":
            return base64.b64decode(cell["base64"])
        return cell.get("value")

    def _pipeline(self, stmts: list[tuple[str, tuple[Any, ...]]], close_after: bool = False) -> list[dict[str, Any]]:
        url = f"{(self.sticky_base_url or self.base_url).rstrip('/')}/v2/pipeline"
        req_items: list[dict[str, Any]] = []
        for sql, params in stmts:
            req_items.append(
                {
                    "type": "execute",
                    "stmt": {
                        "sql": sql,
                        "args": [self._encode_arg(p) for p in params],
                    },
                }
            )
        if close_after:
            req_items.append({"type": "close"})

        payload: dict[str, Any] = {"requests": req_items}
        if self.baton is not None:
            payload["baton"] = self.baton

        try:
            resp = self.http.post(
                url,
                json=payload,
                headers={
                    "Authorization": f"Bearer {self.auth_token}",
                    "Content-Type": "application/json",
                },
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException as exc:
            raise DatabaseError(f"Turso HTTP request failed: {exc}") from exc

        self.baton = data.get("baton")
        if data.get("base_url"):
            self.sticky_base_url = data["base_url"]

        results: list[dict[str, Any]] = []
        for item in data.get("results", []):
            if item.get("type") == "error":
                err = item.get("error", {})
                raise _classify_error(Exception(err.get("message", "Unknown Turso SQL error")))
            response_obj = item.get("response", {})
            if response_obj.get("type") == "execute":
                results.append(response_obj.get("result", {}))
        return results

    def _parse_rows(self, result: dict[str, Any]) -> list[dict[str, Any]]:
        cols = [c["name"] for c in result.get("cols", [])]
        rows: list[dict[str, Any]] = []
        for raw_row in result.get("rows", []):
            rows.append({cols[idx]: self._decode_cell(cell) for idx, cell in enumerate(raw_row)})
        return rows

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> int:
        res = self._pipeline([(sql, tuple(params))], close_after=(self.baton is None))[0]
        return int(res.get("affected_row_count", 0))

    def insert(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> int:
        res = self._pipeline([(sql, tuple(params))], close_after=(self.baton is None))[0]
        rowid = res.get("last_insert_rowid")
        if rowid is None:
            raise DatabaseError("Turso INSERT did not return last_insert_rowid.")
        return int(rowid)

    def fetchone(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> dict[str, Any] | None:
        res = self._pipeline([(sql, tuple(params))], close_after=(self.baton is None))[0]
        rows = self._parse_rows(res)
        return rows[0] if rows else None

    def fetchall(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> list[dict[str, Any]]:
        res = self._pipeline([(sql, tuple(params))], close_after=(self.baton is None))[0]
        return self._parse_rows(res)

    def begin(self) -> None:
        self._pipeline([("PRAGMA foreign_keys = ON", ()), ("BEGIN IMMEDIATE", ())], close_after=False)

    def commit(self) -> None:
        if self.baton is not None:
            self._pipeline([("COMMIT", ())], close_after=True)
            self.baton = None
            self.sticky_base_url = None

    def rollback(self) -> None:
        if self.baton is not None:
            try:
                self._pipeline([("ROLLBACK", ())], close_after=True)
            finally:
                self.baton = None
                self.sticky_base_url = None

class PostgresSession:
    """Session wrapper around pg8000 DB-API connection."""

    dialect = "postgres"

    def __init__(self, conn: Any) -> None:
        self.conn = conn

    def _run(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any:
        pg_sql = _translate_qmark_to_pg(sql)
        cur = self.conn.cursor()
        try:
            cur.execute(pg_sql, tuple(params))
            return cur
        except Exception as exc:
            cur.close()
            raise _classify_error(exc) from exc

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> int:
        cur = self._run(sql, params)
        rc = cur.rowcount if cur.rowcount is not None else 0
        cur.close()
        return rc

    def insert(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> int:
        if "returning" not in sql.lower():
            sql = f"{sql.rstrip().rstrip(';')} RETURNING id"
        cur = self._run(sql, params)
        row = cur.fetchone()
        cur.close()
        if not row:
            raise DatabaseError("PostgreSQL INSERT did not return generated id.")
        return int(row[0])

    def fetchone(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> dict[str, Any] | None:
        cur = self._run(sql, params)
        row = cur.fetchone()
        if row is None:
            cur.close()
            return None
        cols = [d[0] for d in cur.description]
        cur.close()
        return dict(zip(cols, row))

    def fetchall(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> list[dict[str, Any]]:
        cur = self._run(sql, params)
        rows = cur.fetchall()
        cols = [d[0] for d in cur.description]
        cur.close()
        return [dict(zip(cols, r)) for r in rows]

class DatabaseManager:
    """Unified database manager supporting SQLite, Turso, and PostgreSQL."""

    def __init__(self) -> None:
        self._init_lock = threading.Lock()
        self._initialized_key: str | None = None

    def get_backend_name(self) -> str:
        turso_url = os.environ.get("TURSO_DATABASE_URL", Config.TURSO_DATABASE_URL).strip()
        turso_tok = os.environ.get("TURSO_AUTH_TOKEN", Config.TURSO_AUTH_TOKEN).strip()
        pg_url = (
            os.environ.get("POSTGRES_URL")
            or os.environ.get("POSTGRES_PRISMA_URL")
            or os.environ.get("DATABASE_URL")
            or Config.POSTGRES_URL
        ).strip()
        if turso_url and turso_tok:
            return "turso"
        if pg_url:
            return "postgres"
        return "sqlite"

    def is_ephemeral_warning(self) -> bool:
        return (os.environ.get("VERCEL") == "1" or Config.IS_VERCEL) and self.get_backend_name() == "sqlite"

    def _effective_sqlite_path(self) -> str:
        env_path = os.environ.get("SQLITE_DB_PATH", "").strip()
        if env_path:
            return env_path
        if os.environ.get("VERCEL") == "1" or Config.IS_VERCEL:
            return "/tmp/inventory.db"
        return Config.SQLITE_DB_PATH

    def _connect_sqlite(self) -> sqlite3.Connection:
        db_path = self._effective_sqlite_path()
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path, timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _connect_postgres(self) -> Any:
        import ssl
        import pg8000.dbapi

        pg_url = (
            os.environ.get("POSTGRES_URL")
            or os.environ.get("POSTGRES_PRISMA_URL")
            or os.environ.get("DATABASE_URL")
            or Config.POSTGRES_URL
        ).strip()
        parsed = urlparse(pg_url)
        ssl_ctx = ssl.create_default_context() if "sslmode=disable" not in pg_url else None
        conn = pg8000.dbapi.connect(
            user=parsed.username,
            password=parsed.password,
            host=parsed.hostname,
            port=parsed.port or 5432,
            database=(parsed.path or "/postgres").lstrip("/"),
            ssl_context=ssl_ctx,
        )
        conn.autocommit = False
        return conn

    def _turso_http_url(self) -> str:
        url = os.environ.get("TURSO_DATABASE_URL", Config.TURSO_DATABASE_URL).strip()
        if url.startswith("libsql://"):
            return "https://" + url[len("libsql://"):]
        return url

    @contextmanager
    def transaction(self) -> Iterator[SQLiteSession | TursoSession | PostgresSession]:
        backend = self.get_backend_name()
        if backend == "turso":
            session = TursoSession(self._turso_http_url(), Config.TURSO_AUTH_TOKEN)
            session.begin()
            try:
                yield session
                session.commit()
            except Exception:
                session.rollback()
                raise
            return

        if backend == "postgres":
            conn = self._connect_postgres()
            session = PostgresSession(conn)
            try:
                yield session
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
            return

        conn = self._connect_sqlite()
        session = SQLiteSession(conn)
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield session
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @contextmanager
    def connection(self) -> Iterator[SQLiteSession | TursoSession | PostgresSession]:
        backend = self.get_backend_name()
        if backend == "turso":
            session = TursoSession(self._turso_http_url(), Config.TURSO_AUTH_TOKEN)
            yield session
            return

        if backend == "postgres":
            conn = self._connect_postgres()
            try:
                yield PostgresSession(conn)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
            return

        conn = self._connect_sqlite()
        try:
            yield SQLiteSession(conn)
        finally:
            conn.close()

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> int:
        with self.transaction() as tx:
            return tx.execute(sql, params)

    def insert(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> int:
        with self.transaction() as tx:
            return tx.insert(sql, params)

    def fetchone(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> dict[str, Any] | None:
        with self.connection() as conn:
            return conn.fetchone(sql, params)

    def fetchall(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> list[dict[str, Any]]:
        with self.connection() as conn:
            return conn.fetchall(sql, params)

    def init_schema(self, force: bool = False) -> None:
        key = f"{self.get_backend_name()}::{self._effective_sqlite_path()}"
        with self._init_lock:
            if not force and self._initialized_key == key:
                return
            schema_path = Path(__file__).resolve().parent / "schema.sql"
            schema_sql = schema_path.read_text(encoding="utf-8")
            backend = self.get_backend_name()

            if backend == "postgres":
                stmts = _adapt_schema_for_postgres(schema_sql)
                with self.transaction() as tx:
                    for stmt in stmts:
                        tx.execute(stmt)
            elif backend == "turso":
                lines = [ln for ln in schema_sql.splitlines() if not ln.strip().startswith("--")]
                cleaned = "\n".join(lines)
                stmts = [s.strip() for s in cleaned.split(";") if s.strip()]
                session = TursoSession(self._turso_http_url(), Config.TURSO_AUTH_TOKEN)
                session._pipeline([(s, ()) for s in stmts], close_after=True)
            else:
                conn = self._connect_sqlite()
                try:
                    conn.executescript(schema_sql)
                    conn.commit()
                finally:
                    conn.close()

            self._initialized_key = key

db = DatabaseManager()
