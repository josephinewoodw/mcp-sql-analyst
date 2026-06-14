"""
MCP SQL Analyst — server entry point.

Transport: stdio (spawned as a subprocess by a Claude Desktop / MCP client).
SDK: mcp~=1.27 via FastMCP.

MCP surface area
----------------
TOOLS (model-controlled):
  list_tables()   — returns table names + descriptions so the model knows
                    what's available before reading schema resources.
  query(sql)      — executes a validated SELECT against demo.db.
                    SELECT-only enforced; every call is written to the audit log.

RESOURCES (application-controlled, read-only):
  schema://       — full database schema: all tables, columns, types, FKs.
  schema://<tbl>  — schema for a single named table.
  audit://log     — audit log of all query-tool invocations (observability
                    as a first-class Resource, not an afterthought).

PROMPTS (user-controlled, parameterized templates):
  analyst_prompt  — primes the model to inspect schema resources before
                    calling query(). Takes a {question} parameter.

Architecture notes
------------------
Schema is a Resource, not a Tool: the model reads it for context before
deciding what SQL to generate. Resources are application-controlled and
have no side effects.

Query is a Tool: it takes an action (executing SQL) and returns a computed
result. Tools are model-controlled.

analyst_prompt is a server-side Prompt: user-triggered, sets up the
Resource → Tool → interpret loop.

SELECT-only enforcement uses a two-layer approach:
  1. Parse the normalized SQL to confirm it starts with SELECT.
  2. Split on semicolons and reject any multi-statement input — this blocks
     "SELECT 1; DROP TABLE customers" injection patterns.
  The tradeoff: this is a lexical check, not a full parse tree. A production
  system would use sqlglot or similar. For the demo, the two-layer check is
  sufficient and the approach is documented.

Audit log stored in data/audit.db (separate from demo.db), exposed as a
Resource. Shows observability-by-design: the same primitive used for schema
is used to make the server self-inspectable.
"""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from mcp.server.fastmcp import FastMCP

# ---------------------------------------------------------------------------
# Server init
# ---------------------------------------------------------------------------

mcp = FastMCP(
    name="mcp-sql-analyst",
    instructions=(
        "You are a data analysis assistant with access to a sample e-commerce "
        "SQLite database. Use the schema resources to understand the data model "
        "before writing queries. Use list_tables to discover available tables. "
        "Only SELECT queries are permitted."
    ),
)

# Path to the demo database (relative to this file's package root).
# Resolves correctly whether running from source or pip install -e.
_DB_PATH = Path(__file__).parent.parent.parent / "data" / "demo.db"

# Audit log: separate SQLite file in the data/ directory.
# Not committed to git (excluded by .gitignore *.db / !data/demo.db).
# Lives alongside demo.db for easy inspection.
_AUDIT_LOG_PATH = Path(__file__).parent.parent.parent / "data" / "audit.db"

# Tables with hardcoded one-sentence descriptions — these are part of the
# server design, not derived from DB metadata.
_TABLE_DESCRIPTIONS: dict[str, str] = {
    "customers": (
        "100 accounts with region, signup date, and tier (Standard/Premium/Enterprise)."
    ),
    "products": (
        "50 SKUs across Hardware, Software, Services, Accessories, and Support"
        " categories."
    ),
    "orders": (
        "200 purchase orders linking customers to order dates, status, and"
        " shipping region."
    ),
    "order_items": (
        "400 line items joining orders to products with quantity and sale price."
    ),
}

# Row cap: prevents token-flooding the model with enormous result sets.
_MAX_ROWS = 500


# ---------------------------------------------------------------------------
# Audit log initialization (runs at import time — idempotent)
# ---------------------------------------------------------------------------


def _init_audit_log() -> None:
    """
    Create the audit log table if it doesn't already exist.

    Called at module import time so the table is available before any
    tool call, resource read, or test imports the module. Idempotent —
    uses CREATE TABLE IF NOT EXISTS.
    """
    conn = sqlite3.connect(_AUDIT_LOG_PATH)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_log (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                ts        TEXT    NOT NULL,
                sql       TEXT    NOT NULL,
                row_count INTEGER,
                error     TEXT
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


# Initialize on import (idempotent — safe to call multiple times)
_init_audit_log()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _log_query(sql: str, row_count: int | None, error: str | None) -> None:
    """Append one row to the audit log. Never raises — log failures are silent."""
    try:
        ts = datetime.now(tz=timezone.utc).isoformat()
        conn = sqlite3.connect(_AUDIT_LOG_PATH)
        try:
            conn.execute(
                "INSERT INTO audit_log (ts, sql, row_count, error) VALUES (?, ?, ?, ?)",
                (ts, sql, row_count, error),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass  # Audit failures must never interrupt query results


def _validate_select_only(sql: str) -> None:
    """
    Reject any SQL that isn't a single SELECT statement.

    Two-layer check:
      1. Confirm the normalized statement starts with SELECT.
      2. Split on semicolons and reject multi-statement input to block
         "SELECT 1; DROP TABLE customers"-style injection.

    Raises ValueError with a descriptive message on rejection.
    """
    normalized = sql.strip()

    # Layer 1: multi-statement check — semicolons that separate statements
    # Split and filter empty fragments (trailing semicolons are common)
    statements = [s.strip() for s in normalized.split(";") if s.strip()]
    if len(statements) > 1:
        raise ValueError(
            "Multi-statement SQL is not permitted. "
            "Submit a single SELECT statement."
        )

    # Layer 2: must start with SELECT (case-insensitive)
    upper = normalized.upper()
    if not upper.startswith("SELECT"):
        first_word = upper.split()[0] if upper.split() else "(empty)"
        raise ValueError(
            f"Only SELECT statements are permitted. Got: {first_word!r}. "
            "INSERT, UPDATE, DELETE, DROP, CREATE, ALTER, and PRAGMA writes "
            "are not allowed."
        )


def _rows_to_markdown(cursor: sqlite3.Cursor, rows: list[tuple]) -> str:
    """Format query results as a markdown table."""
    if not rows:
        return "_No rows returned._"

    columns = [description[0] for description in cursor.description]
    header = "| " + " | ".join(columns) + " |"
    separator = "| " + " | ".join("---" for _ in columns) + " |"
    data_rows = [
        "| " + " | ".join(str(cell) if cell is not None else "" for cell in row) + " |"
        for row in rows
    ]
    return "\n".join([header, separator] + data_rows)


def _get_known_tables(conn: sqlite3.Connection) -> list[str]:
    """Return the list of user table names from sqlite_master."""
    cur = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    )
    return [row[0] for row in cur.fetchall()]


def _pragma_table_info(conn: sqlite3.Connection, table_name: str) -> list[tuple]:
    """Run PRAGMA table_info for a table; returns raw rows."""
    cur = conn.execute(f"PRAGMA table_info({table_name})")  # noqa: S608 — name validated by caller
    return cur.fetchall()


def _format_pragma_as_markdown(table_name: str, rows: list[tuple]) -> str:
    """
    Convert PRAGMA table_info rows into a readable markdown block.

    PRAGMA columns: cid, name, type, notnull, dflt_value, pk
    """
    description = _TABLE_DESCRIPTIONS.get(table_name, "")
    lines = [f"### `{table_name}`"]
    if description:
        lines.append(f"_{description}_")
    lines.append("")
    lines.append("| Column | Type | Not Null | Primary Key |")
    lines.append("| --- | --- | --- | --- |")
    for row in rows:
        _cid, name, col_type, notnull, _dflt, pk = row
        not_null_str = "YES" if notnull else "no"
        pk_str = "YES" if pk else "no"
        lines.append(f"| `{name}` | {col_type} | {not_null_str} | {pk_str} |")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# TOOLS
# ---------------------------------------------------------------------------


@mcp.tool()
def list_tables() -> str:
    """
    Return the names and short descriptions of all tables in the database.

    The model should call this first to discover what data is available,
    then read the schema:// resources for column-level detail before writing
    a query.

    Returns:
        A plain-text listing of table names and one-sentence descriptions.
    """
    conn = sqlite3.connect(f"file:{_DB_PATH}?mode=ro", uri=True)
    try:
        tables = _get_known_tables(conn)
    finally:
        conn.close()

    if not tables:
        return "No tables found in the database."

    lines = ["Available tables:\n"]
    for name in tables:
        desc = _TABLE_DESCRIPTIONS.get(name, "No description available.")
        lines.append(f"- **{name}**: {desc}")

    lines.append(
        "\nRead schema://<table_name> for column-level detail, "
        "or schema:// for the full schema overview."
    )
    return "\n".join(lines)


@mcp.tool()
def query(sql: str) -> str:
    """
    Execute a SQL SELECT statement against the demo database and return results.

    Safety contract:
      - Only SELECT statements are permitted. INSERT, UPDATE, DELETE, DROP,
        CREATE, ALTER, and multi-statement inputs are rejected before execution.
      - Every invocation is written to the audit log (audit://log resource).
      - Results are capped at 500 rows to keep responses token-friendly.
      - The database is opened read-only (SQLite URI mode=ro).

    Args:
        sql: A SQL statement. Must be a single SELECT; anything else is rejected.

    Returns:
        Query results as a markdown table, or an error message.
    """
    # Validate before touching the database
    try:
        _validate_select_only(sql)
    except ValueError as exc:
        _log_query(sql, row_count=None, error=str(exc))
        return f"Error: {exc}"

    # Execute on a read-only connection
    try:
        conn = sqlite3.connect(f"file:{_DB_PATH}?mode=ro", uri=True)
        try:
            cur = conn.execute(sql)
            rows = cur.fetchmany(_MAX_ROWS)
            total_fetched = len(rows)

            result = _rows_to_markdown(cur, rows)

            if total_fetched == _MAX_ROWS:
                result += f"\n\n_Results capped at {_MAX_ROWS} rows._"

            _log_query(sql, row_count=total_fetched, error=None)
            return result
        finally:
            conn.close()
    except sqlite3.Error as exc:
        error_msg = str(exc)
        _log_query(sql, row_count=None, error=error_msg)
        return f"Database error: {error_msg}"


# ---------------------------------------------------------------------------
# RESOURCES
# ---------------------------------------------------------------------------


@mcp.resource("schema://")
def schema_overview() -> str:
    """
    Full database schema overview: all tables, columns, types, and constraints.

    This is a Resource, not a Tool: the model reads it for context before
    deciding what SQL to generate. Resources are application-controlled and
    have no side effects — the correct primitive for schema exposition.

    Returns:
        A markdown document describing every table with column definitions
        and a foreign-key summary.
    """
    conn = sqlite3.connect(f"file:{_DB_PATH}?mode=ro", uri=True)
    try:
        tables = _get_known_tables(conn)
        sections = ["# Database Schema\n"]

        for table in tables:
            rows = _pragma_table_info(conn, table)
            sections.append(_format_pragma_as_markdown(table, rows))
            sections.append("")  # blank line between tables
    finally:
        conn.close()

    sections.append("## Foreign Keys\n")
    sections.append(
        "- `orders.customer_id` → `customers.id`\n"
        "- `order_items.order_id` → `orders.id`\n"
        "- `order_items.product_id` → `products.id`"
    )

    return "\n".join(sections)


@mcp.resource("schema://{table_name}")
def schema_table(table_name: str) -> str:
    """
    Schema for a single named table.

    Args:
        table_name: The table to describe (e.g., "orders", "customers").

    Returns:
        Column definitions, types, constraints, and a short description of
        what the table represents in the demo dataset.
        Returns an error message (not an exception) for unknown tables.
    """
    conn = sqlite3.connect(f"file:{_DB_PATH}?mode=ro", uri=True)
    try:
        known = _get_known_tables(conn)

        # Validate table_name against the allow-list BEFORE interpolating into SQL.
        # This is critical: table names arrive via MCP URI path, not parameterized SQL.
        if table_name not in known:
            return (
                f"Table not found: '{table_name}'. "
                f"Known tables: {', '.join(known)}."
            )

        rows = _pragma_table_info(conn, table_name)
    finally:
        conn.close()

    return _format_pragma_as_markdown(table_name, rows)


@mcp.resource("audit://log")
def audit_log() -> str:
    """
    Audit log of all query-tool invocations on this server instance.

    This is observability as a first-class Resource: the same MCP primitive
    used for schema is used to make the server self-inspectable. An operator
    (or the model itself, if asked) can see what queries have been run, when,
    and whether they succeeded.

    Returns:
        A formatted log of invocations (most-recent first), or a message
        indicating no queries have been run yet.
    """
    conn = sqlite3.connect(_AUDIT_LOG_PATH)
    try:
        try:
            audit_sql = (
                "SELECT ts, sql, row_count, error "
                "FROM audit_log ORDER BY ts DESC LIMIT 100"
            )
            cur = conn.execute(audit_sql)
            rows = cur.fetchall()
        except sqlite3.OperationalError:
            # Table doesn't exist yet (e.g., called before any query has run
            # and the init hasn't completed). Treat as empty.
            rows = []
    finally:
        conn.close()

    if not rows:
        return "Audit log is empty — no queries have been executed yet."

    lines = ["# Query Audit Log\n", "_(most recent first, capped at 100 entries)_\n"]
    for ts, sql_text, row_count, error in rows:
        status = f"error: {error}" if error else f"{row_count} rows returned"
        lines.append(f"**{ts}**")
        lines.append(f"```sql\n{sql_text}\n```")
        lines.append(f"_{status}_\n")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# PROMPTS
# ---------------------------------------------------------------------------


@mcp.prompt()
def analyst_prompt(question: str) -> str:
    """
    User-triggered prompt template for structured data analysis.

    This is a server-side Prompt, not a system prompt:
      - User-controlled: the user (not the model) triggers it.
      - Server-side: the server defines the template; the client renders it.
      - Parameterized: takes a {question} argument from the user.

    The template primes the model to follow the Resource → Tool → interpret
    loop: inspect schema resources to understand the data model, generate a
    SELECT, execute it, and answer in plain language.

    Args:
        question: The natural-language question the user wants answered.

    Returns:
        A formatted prompt string ready for the model to act on.
    """
    return f"""You are a data analyst with access to a sample e-commerce database.

Before answering, follow these steps:

1. Read the `schema://` resource to understand the available tables and columns.
2. Use the `list_tables()` tool if you need a quick overview of what's available.
3. Identify which tables are relevant to the question.
4. Write a SQL SELECT query to retrieve the data you need.
5. Call the `query()` tool with your SQL.
6. Interpret the results and answer the question in plain language.

Important constraints:
- Only SELECT statements are allowed — the server enforces this.
- Results are capped at 500 rows.
- If a query returns no results, explain why and suggest a refined query.

Question: {question}"""


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    """Run the MCP server over stdio."""
    # Confirm the demo database exists before accepting connections
    if not _DB_PATH.exists():
        raise FileNotFoundError(
            f"Demo database not found at {_DB_PATH}. "
            "Run `python data/seed.py` to generate it."
        )

    # Initialize the audit log table (idempotent)
    _init_audit_log()

    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
