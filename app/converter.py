import asyncio
import re
from pathlib import Path


MDB_TABLES = "mdb-tables"
MDB_SCHEMA = "mdb-schema"
MDB_EXPORT = "mdb-export"


async def _run(cmd: list[str]) -> str:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command {' '.join(cmd)} failed (rc={proc.returncode}): {stderr.decode()}"
        )
    return stdout.decode()


def _pg_type(mdb_type: str) -> str:
    """Map MDB/Access column types to standard SQL types."""
    t = mdb_type.strip().upper()
    mapping = {
        "LONG INTEGER": "INTEGER",
        "INTEGER": "INTEGER",
        "BYTE": "SMALLINT",
        "SHORT": "SMALLINT",
        "SINGLE": "REAL",
        "DOUBLE": "DOUBLE PRECISION",
        "FLOAT": "DOUBLE PRECISION",
        "CURRENCY": "DECIMAL(19,4)",
        "BOOLEAN": "BOOLEAN",
        "DATETIME": "TIMESTAMP",
        "DATE/TIME": "TIMESTAMP",
        "TEXT": "TEXT",
        "MEMO": "TEXT",
        "OLE": "BYTEA",
        "REPLICATION ID": "UUID",
        "NUMERIC": "NUMERIC",
        "COUNTER": "SERIAL",
        "AUTONUMBER": "SERIAL",
    }
    for key, val in mapping.items():
        if key in t:
            return val
    length_match = re.search(r"\((\d+)\)", mdb_type)
    if length_match:
        return f"VARCHAR({length_match.group(1)})"
    return "TEXT"


def _escape_sql_value(value: str) -> str:
    return value.replace("'", "''")


def _is_system_table(name: str) -> bool:
    upper = name.upper()
    return upper.startswith("MSYS") or upper.startswith("~")


async def get_tables(accdb_path: str) -> list[str]:
    output = await _run([MDB_TABLES, "-1", accdb_path])
    return [
        t.strip() for t in output.strip().splitlines()
        if t.strip() and not _is_system_table(t.strip())
    ]


async def get_schema_sql(accdb_path: str, tables: list[str]) -> str:
    """Generate CREATE TABLE statements for non-system tables."""
    parts = []
    for table in tables:
        ddl = await _run([MDB_SCHEMA, accdb_path, "postgres", "-T", table])
        parts.append(ddl)
    schema = "\n".join(parts)
    schema = re.sub(r'\b[Uu]nknown_[0-9a-fA-F]{4}\b', 'TEXT', schema)
    schema = re.sub(r'\bBOOLEAN\b', 'SMALLINT', schema, flags=re.IGNORECASE)
    schema = re.sub(r'\bNOT\s+NULL\b', '', schema, flags=re.IGNORECASE)
    schema = re.sub(r'(?m)^ALTER TABLE .+(?:PRIMARY KEY|FOREIGN KEY).+;\s*$', '', schema)
    schema = re.sub(r'"([^"]+)"', lambda m: f'"{m.group(1).lower()}"', schema)
    return schema


async def get_table_inserts(accdb_path: str, table: str) -> str:
    """Generate INSERT statements for a table using mdb-export in INSERT mode."""
    inserts = await _run([
        MDB_EXPORT, "-I", "postgres", "-q", "'", "-R", "\n", accdb_path, table
    ])
    inserts = re.sub(
        r'INSERT INTO "([^"]+)"',
        lambda m: f'INSERT INTO "{m.group(1).lower()}"',
        inserts,
    )
    return inserts


async def get_table_row_count(accdb_path: str, table: str) -> int:
    """Get accurate row count by exporting as CSV and counting data lines."""
    csv_output = await _run([MDB_EXPORT, accdb_path, table])
    lines = csv_output.strip().splitlines()
    return max(0, len(lines) - 1)


async def convert_accdb_to_sql(accdb_path: str, output_path: str) -> dict:
    """
    Full conversion pipeline: reads an .accdb file and writes a .sql file
    with CREATE TABLE + INSERT statements for every table.

    Returns metadata about the conversion.
    """
    accdb_path = str(Path(accdb_path).resolve())
    tables = await get_tables(accdb_path)
    if not tables:
        raise ValueError("No tables found in the Access database file.")

    parts: list[str] = []
    parts.append("-- Auto-generated SQL from Access database (.accdb)")
    parts.append(f"-- Source: {Path(accdb_path).name}")
    parts.append(f"-- Tables: {len(tables)}")
    parts.append("")

    parts.append("BEGIN;")
    parts.append("")

    parts.append("-- ======================")
    parts.append("-- DROP EXISTING TABLES")
    parts.append("-- ======================")
    for table in reversed(tables):
        parts.append(f'DROP TABLE IF EXISTS "{table.lower()}" CASCADE;')
    parts.append("")

    schema_sql = await get_schema_sql(accdb_path, tables)
    parts.append("-- ======================")
    parts.append("-- TABLE DEFINITIONS")
    parts.append("-- ======================")
    parts.append(schema_sql.strip())
    parts.append("")

    total_rows = 0
    for table in tables:
        inserts = await get_table_inserts(accdb_path, table)
        inserts = inserts.strip()
        if inserts:
            row_count = await get_table_row_count(accdb_path, table)
            total_rows += row_count
            parts.append(f"-- Data for table: {table} ({row_count} rows)")
            parts.append(inserts)
            parts.append("")

    parts.append("COMMIT;")
    parts.append("")

    sql_content = "\n".join(parts)

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(sql_content, encoding="utf-8")

    return {
        "tables": len(tables),
        "table_names": tables,
        "total_rows": total_rows,
        "output_size_bytes": output.stat().st_size,
    }
