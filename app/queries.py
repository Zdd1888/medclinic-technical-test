"""Reads the named SQL queries from sql/analytics.sql.

Each query starts with a line like:  -- name: sms_effect
Everything after it, up to the next "-- name:" line, is that query.
"""
from pathlib import Path

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "analytics.sql"


def finish(lines: list[str]) -> str:
    """Join the lines of one query. Comment lines after the last statement are dropped."""
    while lines and (not lines[-1].strip() or lines[-1].startswith("--")):
        lines = lines[:-1]
    return "\n".join(lines).strip()


def load_queries(path: Path = SQL_FILE) -> dict[str, str]:
    queries: dict[str, str] = {}
    name, lines = None, []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("-- name:"):
            if name:
                queries[name] = finish(lines)
            name, lines = line.removeprefix("-- name:").strip(), []
        elif name:
            lines.append(line)
    if name:
        queries[name] = finish(lines)
    return queries


QUERIES = load_queries()
