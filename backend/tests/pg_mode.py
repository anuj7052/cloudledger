"""
Run the whole test suite against Postgres instead of SQLite.

    TEST_ON_POSTGRES=1 pytest

Every `aiosqlite.connect(path)` in the code and the tests is answered by a
Postgres connection whose search_path is a schema named after that path, so
each test's database file becomes its own empty schema. The application's SQL
runs unchanged through core.pg, exactly as it does in production; only the
handful of SQLite housekeeping statements the tests themselves issue (PRAGMA,
sqlite_master) are answered here.
"""
import asyncio
import hashlib
import os
import re
import uuid

import aiosqlite
import asyncpg

from core import pg

DSN = os.environ.get("TEST_PG_SUITE_DSN", "postgresql:///cloudledger_suite")
ADMIN_DSN = os.environ.get("TEST_PG_ADMIN_DSN", "postgresql:///postgres")


def reset_database():
    async def go():
        admin = await asyncpg.connect(ADMIN_DSN)
        await admin.execute("DROP DATABASE IF EXISTS cloudledger_suite WITH (FORCE)")
        await admin.execute("CREATE DATABASE cloudledger_suite")
        await admin.close()
    asyncio.run(go())


class _Done:
    def __init__(self, rows=()):
        self._cursor = pg.Cursor(list(rows), len(rows))

    def __await__(self):
        async def r():
            return self._cursor
        return r().__await__()

    async def __aenter__(self):
        return self._cursor

    async def __aexit__(self, *exc):
        return False


class Conn(pg.Connection):
    def __init__(self, raw, schema):
        super().__init__(raw)
        self.schema = schema
        self.row_factory = None
        self.isolation_level = None

    def execute(self, sql, params=()):
        head = sql.strip().upper()
        if head.startswith("PRAGMA TABLE_INFO"):
            table = re.search(r"\(\s*['\"]?(\w+)", sql).group(1)

            async def info():
                rows = await self._conn.fetch(
                    "SELECT ordinal_position-1 AS cid, column_name AS name, data_type AS type, "
                    "(is_nullable='NO')::int AS notnull, column_default AS dflt_value, 0 AS pk "
                    "FROM information_schema.columns WHERE table_schema=current_schema() AND table_name=$1 ORDER BY ordinal_position", table)
                return pg.Cursor(list(rows), len(rows))
            return pg._Execution(info)
        if head.startswith("PRAGMA") or head.startswith("VACUUM"):
            return _Done()
        if "SQLITE_MASTER" in head:
            name = re.search(r"name\s*=\s*'(\w+)'", sql)

            async def master():
                if name:
                    rows = await self._conn.fetch("SELECT table_name AS name, '' AS sql FROM information_schema.tables WHERE table_schema=current_schema() AND table_name=$1", name.group(1))
                elif params:
                    rows = await self._conn.fetch("SELECT table_name AS name, '' AS sql FROM information_schema.tables WHERE table_schema=current_schema() AND table_name=$1", params[0])
                else:
                    rows = await self._conn.fetch("SELECT table_name AS name, '' AS sql FROM information_schema.tables WHERE table_schema=current_schema() ORDER BY 1")
                return pg.Cursor(list(rows), len(rows))
            return pg._Execution(master)
        return super().execute(sql, params)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.close()
        return False


class Connect:
    def __init__(self, path, *args, **kwargs):
        self.path = str(path)
        self.conn = None

    async def _open(self):
        key = self.path if self.path != ":memory:" else uuid.uuid4().hex
        schema = "s_" + hashlib.sha1(os.path.abspath(key).encode()).hexdigest()[:24]
        raw = await asyncpg.connect(DSN)
        try:
            await raw.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
        except asyncpg.UniqueViolationError:
            pass
        await raw.execute(f"SET search_path TO {schema}")
        self.conn = Conn(raw, schema)
        return self.conn

    def __await__(self):
        return self._open().__await__()

    async def __aenter__(self):
        return await self._open()

    async def __aexit__(self, *exc):
        await self.conn.close()
        return False


def install():
    aiosqlite.connect = Connect
