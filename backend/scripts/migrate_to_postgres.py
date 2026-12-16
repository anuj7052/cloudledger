"""
Copy the live SQLite database into Postgres.

Run it, check the counts it prints, run it again if you like -- it truncates
each table before loading it, so a second run produces the same result as the
first rather than doubling every row. That matters more than speed here,
because the realistic way a migration goes wrong is not failing, it is
half-finishing and being run again by someone hoping it will finish.

It reports row counts read and written per table and refuses to declare
success if they differ. A migration that says "done" without counting is
saying "no exception was raised", which is not the same claim.

    python -m scripts.migrate_to_postgres \
        --sqlite /home/data/azure_cost.db \
        --postgres "postgresql://...

Nothing is deleted from SQLite. The old file remains the fallback.
"""
import argparse
import asyncio
import sys

import aiosqlite

# Parents before children, so foreign keys are satisfiable as we go. Postgres
# enforces them on every insert; SQLite only does when asked, which is why the
# existing file can contain orders that SQLite never had to care about.
TABLE_ORDER = [
    "users",
    "user_sessions",
    "team_invitations",
    "service_principals",
    "session_tokens",
    "cost_reader_tenants",
    "user_integrations",
    "integration_usage",
    "provision_deployments",
    "scans",
    "scan_resources",
    "price_snapshots",
    "price_changes",
    "fx_rates",
    "posture_snapshots",
    "vm_resize_operations",
    "security_audit",
    "anomaly_tracking",
    "anomaly_events",
]

# Written in batches rather than one statement per row. Large enough to keep
# the round trips down, small enough that a failure reports a useful position.
BATCH = 500


async def _sqlite_columns(db, table: str) -> list[str]:
    async with db.execute(f"PRAGMA table_info({table})") as cursor:
        return [row[1] for row in await cursor.fetchall()]


async def _pg_columns(conn, table: str) -> set[str]:
    return set(await _pg_types(conn, table))


async def _pg_types(conn, table: str) -> dict[str, str]:
    rows = await conn.fetch(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = $1",
        table,
    )
    return {row["column_name"]: row["data_type"] for row in rows}


def _coerce(value, pg_type: str):
    """A SQLite value as the exact type Postgres declares. SQLite keeps whatever it was
    given ('12' in an INTEGER column, 3 in a TEXT one); Postgres's COPY does not."""
    if value is None:
        return None
    if pg_type in ("bigint", "integer", "smallint"):
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, str):
            text = value.strip()
            if text == "":
                return None
            return int(float(text)) if "." in text else int(text)
        return value
    if pg_type in ("double precision", "real", "numeric"):
        if isinstance(value, str):
            text = value.strip()
            return float(text) if text else None
        return float(value)
    if pg_type == "boolean":
        return bool(int(value)) if not isinstance(value, str) else value.strip().lower() in ("1", "true", "t", "yes")
    if pg_type in ("text", "character varying"):
        if isinstance(value, bytes):
            return value.decode("utf-8", "replace")
        return value if isinstance(value, str) else str(value)
    return value


async def tables_in_order(sqlite_db, pg_conn) -> list[str]:
    """Every table both databases have, parents before children (by Postgres's foreign keys)."""
    async with sqlite_db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ) as cursor:
        source = {row[0] for row in await cursor.fetchall()}
    rows = await pg_conn.fetch(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema() AND table_type='BASE TABLE'"
    )
    tables = sorted(source & {r["table_name"] for r in rows})
    edges = await pg_conn.fetch(
        """SELECT tc.table_name AS child, ccu.table_name AS parent
           FROM information_schema.table_constraints tc
           JOIN information_schema.constraint_column_usage ccu
             ON tc.constraint_name = ccu.constraint_name AND tc.table_schema = ccu.table_schema
           WHERE tc.constraint_type = 'FOREIGN KEY' AND tc.table_schema = current_schema()"""
    )
    parents = {t: set() for t in tables}
    for e in edges:
        if e["child"] in parents and e["parent"] in parents and e["child"] != e["parent"]:
            parents[e["child"]].add(e["parent"])
    ordered, placed = [], set()
    # Known order first (it encodes the oldest links), then everything else as its parents land.
    pending = [t for t in TABLE_ORDER if t in parents] + [t for t in tables if t not in TABLE_ORDER]
    while pending:
        progress = False
        for t in list(pending):
            if parents[t] <= placed:
                ordered.append(t)
                placed.add(t)
                pending.remove(t)
                progress = True
        if not progress:  # a cycle: keep the remaining order, Postgres will say if it matters
            ordered.extend(pending)
            break
    return ordered


async def copy_table(sqlite_db, pg_conn, table: str) -> tuple[int, int]:
    """
    Copy one table. Returns (rows read, rows present afterwards).

    Columns are matched by name and intersected, so a column that exists in
    only one of the two schemas is skipped rather than crashing the run. That
    is deliberate: the alternative is a migration that stops dead on the first
    table because of a column nobody reads.
    """
    source_columns = await _sqlite_columns(sqlite_db, table)
    if not source_columns:
        return (0, 0)

    target_types = await _pg_types(pg_conn, table)
    target_columns = set(target_types)
    columns = [c for c in source_columns if c in target_columns]
    skipped = [c for c in source_columns if c not in target_columns]
    if skipped:
        print(f"  {table}: skipping columns absent in Postgres: {', '.join(skipped)}")
    if not columns:
        return (0, 0)

    quoted = ", ".join(f'"{c}"' for c in columns)
    async with sqlite_db.execute(f"SELECT {quoted} FROM {table}") as cursor:
        rows = [tuple(_coerce(v, target_types[c]) for v, c in zip(row, columns)) for row in await cursor.fetchall()]

    await pg_conn.execute(f'TRUNCATE TABLE "{table}" CASCADE')
    if rows:
        await pg_conn.copy_records_to_table(table, records=rows, columns=columns)

    written = await pg_conn.fetchval(f'SELECT COUNT(*) FROM "{table}"')
    return (len(rows), written)


async def resync_identities(pg_conn, tables=None) -> None:
    """
    Move each identity sequence past the ids we just inserted.

    Rows arrive with their original ids, which the sequence knows nothing
    about. Without this the next insert claims id 1, collides, and the app
    looks broken in a way that has nothing to do with the data.

    Not every table has an `id`: the usage counters are keyed by what they
    count. Asking Postgres for the sequence of a column that does not exist
    is an error, not an empty answer, so the columns are checked first.
    """
    for table in tables or TABLE_ORDER:
        if "id" not in await _pg_columns(pg_conn, table):
            continue
        sequence = await pg_conn.fetchval(
            "SELECT pg_get_serial_sequence($1, 'id')", table
        )
        if not sequence:
            continue
        highest = await pg_conn.fetchval(f'SELECT COALESCE(MAX(id), 0) FROM "{table}"')
        await pg_conn.execute(
            "SELECT setval($1, $2, true)", sequence, max(int(highest), 1)
        )


async def migrate(sqlite_path: str, postgres_dsn: str, say=print) -> int:
    from core import pg_auth

    results: list[tuple[str, int, int]] = []

    pg_conn = await pg_auth.connect(postgres_dsn)
    try:
        async with aiosqlite.connect(sqlite_path) as sqlite_db:
            tables = await tables_in_order(sqlite_db, pg_conn)
            # One transaction for the whole copy. A migration that leaves half
            # the tables loaded is harder to recover from than one that fails.
            async with pg_conn.transaction():
                for table in tables:
                    read, written = await copy_table(sqlite_db, pg_conn, table)
                    results.append((table, read, written))
                    say(f"  {table}: read {read}, wrote {written}")
                await resync_identities(pg_conn, tables)
            # Fresh statistics so the planner uses the indexes from the first query.
            await pg_conn.execute("ANALYZE")
    finally:
        await pg_conn.close()

    mismatched = [(t, r, w) for t, r, w in results if r != w]
    total = sum(r for _, r, _ in results)

    if mismatched:
        for table, read, written in mismatched:
            say(f"MISMATCH {table}: read {read} but Postgres holds {written}")
        say("Migration did NOT complete cleanly. SQLite is untouched.")
        return 1

    say(f"Copied {total} rows across {len(results)} tables. Counts match.")
    say("SQLite is untouched; it remains the fallback until you switch over.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sqlite", required=True, help="path to the SQLite file")
    parser.add_argument("--postgres", required=True, help="Postgres DSN")
    args = parser.parse_args()
    return asyncio.run(migrate(args.sqlite, args.postgres))


if __name__ == "__main__":
    sys.exit(main())
