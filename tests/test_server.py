"""
Test suite for mcp-sql-analyst.

All tests are active — the full server implementation is in place.

test_server_boots              SMOKE  — verifies import + FastMCP init.
test_list_tables               TOOL   — list_tables() returns expected table names.
test_query_select              TOOL   — query() executes valid SELECTs.
test_query_rejects_dml         TOOL   — query() rejects DML/DDL (SELECT-only).
test_query_rejects_multi_stmt  TOOL   — query() rejects multi-statement injection.
test_schema_resource           RES    — schema:// returns content for all tables.
test_schema_table_resource     RES    — schema://<table> returns column info.
test_audit_log_resource        RES    — audit://log populates after a query.
test_analyst_prompt            PROMPT — analyst_prompt() includes the question.
"""

import pytest  # noqa: F401

# ---------------------------------------------------------------------------
# Smoke test
# ---------------------------------------------------------------------------


def test_server_boots():
    """
    Verify the server module imports and the FastMCP instance initializes
    without error.
    """
    from mcp_sql_analyst.server import mcp

    assert mcp is not None, "FastMCP server object should not be None"
    assert mcp.name == "mcp-sql-analyst", (
        f"Expected server name 'mcp-sql-analyst', got '{mcp.name}'"
    )


# ---------------------------------------------------------------------------
# Tool: list_tables
# ---------------------------------------------------------------------------


def test_list_tables():
    """
    Verify list_tables() returns a non-empty string containing at least
    the four expected table names: customers, products, orders, order_items.
    """
    from mcp_sql_analyst.server import list_tables

    result = list_tables()
    assert isinstance(result, str), "list_tables() should return a string"
    assert len(result) > 0, "list_tables() should not be empty"
    for table in ["customers", "products", "orders", "order_items"]:
        assert table in result, f"Expected '{table}' in list_tables() output"


# ---------------------------------------------------------------------------
# Tool: query — happy path
# ---------------------------------------------------------------------------


def test_query_select():
    """
    Verify query() executes a valid SELECT and returns results.
    """
    from mcp_sql_analyst.server import query

    result = query("SELECT id, name FROM customers LIMIT 5")
    assert isinstance(result, str), "query() should return a string"
    assert len(result) > 0, "query() result should not be empty"
    # The synthetic dataset uses names like "Customer 0001"
    assert "Customer" in result or "customer" in result.lower(), (
        "Expected customer rows in result"
    )


def test_query_no_rows():
    """
    Verify query() returns a graceful message when no rows match.
    """
    from mcp_sql_analyst.server import query

    result = query("SELECT id FROM customers WHERE id = -9999")
    assert isinstance(result, str)
    # Either returns markdown table header (empty) or the no-rows sentinel
    assert "No rows returned" in result or "---" in result


# ---------------------------------------------------------------------------
# Tool: query — SELECT-only enforcement (core safety property)
# ---------------------------------------------------------------------------


def test_query_rejects_dml():
    """
    Verify query() rejects DML and DDL statements without executing them.

    The function returns an error string rather than raising — this keeps
    the MCP tool interface clean (no unhandled exceptions surfaced to the
    client). The returned string must contain "Error" to signal rejection.
    """
    from mcp_sql_analyst.server import query

    disallowed = [
        "DROP TABLE customers",
        "DELETE FROM orders",
        (
            "INSERT INTO customers VALUES "
            "(999, 'x', 'x@x.com', 'West', '2026-01-01', 'Standard')"
        ),
        "UPDATE products SET unit_price = 0",
        "CREATE TABLE pwned (id INTEGER)",
        "ALTER TABLE customers ADD COLUMN hack TEXT",
        "PRAGMA writable_schema = ON",
    ]
    for sql in disallowed:
        result = query(sql)
        assert isinstance(result, str), f"query({sql!r}) should return a string"
        assert "Error" in result or "error" in result.lower(), (
            f"Expected error message for disallowed SQL: {sql!r}\nGot: {result!r}"
        )


def test_query_rejects_multi_stmt():
    """
    Verify query() rejects multi-statement SQL (injection pattern).

    "SELECT 1; DROP TABLE customers" should be caught before any statement
    is executed.
    """
    from mcp_sql_analyst.server import query

    result = query("SELECT 1; DROP TABLE customers")
    assert isinstance(result, str)
    assert "Error" in result or "error" in result.lower(), (
        f"Expected error for multi-statement SQL, got: {result!r}"
    )


# ---------------------------------------------------------------------------
# Resource: schema://
# ---------------------------------------------------------------------------


def test_schema_resource():
    """
    Verify the schema:// resource returns a non-empty string describing
    the database schema, mentioning at least the core tables.
    """
    from mcp_sql_analyst.server import schema_overview

    result = schema_overview()
    assert isinstance(result, str), "schema_overview() should return a string"
    assert len(result) > 0, "schema_overview() should not be empty"
    for table in ["customers", "orders", "products", "order_items"]:
        assert table in result.lower(), (
            f"Expected '{table}' in schema_overview() output"
        )
    # Should include column-level detail
    assert "|" in result, "Expected markdown table formatting in schema_overview()"


# ---------------------------------------------------------------------------
# Resource: schema://{table_name}
# ---------------------------------------------------------------------------


def test_schema_table_resource():
    """
    Verify schema://{table_name} returns column info for a known table,
    and returns an appropriate error message for an unknown table.
    """
    from mcp_sql_analyst.server import schema_table

    # Known table — should contain column info
    result = schema_table("customers")
    assert isinstance(result, str), "schema_table() should return a string"
    assert "id" in result.lower() or "customer_id" in result.lower(), (
        "Expected column info in schema_table('customers') output"
    )
    assert "|" in result, "Expected markdown table in schema_table() output"

    # Unknown table — should return error message, not raise
    bad = schema_table("nonexistent_table")
    assert isinstance(bad, str), "schema_table() should return a string for bad tables"
    assert (
        "not found" in bad.lower()
        or "unknown" in bad.lower()
        or "error" in bad.lower()
    ), f"Expected error message for unknown table, got: {bad!r}"


# ---------------------------------------------------------------------------
# Resource: audit://log
# ---------------------------------------------------------------------------


def test_audit_log_resource():
    """
    Verify the audit://log resource returns a string (may be empty on a
    fresh server). After executing a query, the log should mention it.
    """
    from mcp_sql_analyst.server import audit_log, query

    # Initial state: should return a string without raising
    initial = audit_log()
    assert isinstance(initial, str), "audit_log() should return a string"

    # Execute a query to populate the log
    query("SELECT COUNT(*) FROM customers")

    # After querying: log should contain the SQL we ran
    after = audit_log()
    assert isinstance(after, str), "audit_log() should return a string after queries"
    assert "customers" in after.lower(), (
        "Expected 'customers' in audit log after running a customers query"
    )


# ---------------------------------------------------------------------------
# Prompt: analyst_prompt
# ---------------------------------------------------------------------------


def test_analyst_prompt():
    """
    Verify analyst_prompt() returns a non-empty string that includes the
    user's question verbatim.
    """
    from mcp_sql_analyst.server import analyst_prompt

    question = "Which region had the highest total order value last year?"
    result = analyst_prompt(question=question)
    assert isinstance(result, str), "analyst_prompt() should return a string"
    assert len(result) > 0, "analyst_prompt() should not be empty"
    assert question in result, (
        "The prompt should include the user's question verbatim"
    )
    # Should instruct the model to use schema resources
    assert "schema" in result.lower(), (
        "The prompt should reference schema resources"
    )


# ---------------------------------------------------------------------------
# Validate SELECT-only enforcement unit (direct, not via tool wrapper)
# ---------------------------------------------------------------------------


def test_validate_select_only_passes_for_select():
    """The validator should not raise for valid SELECT statements."""
    from mcp_sql_analyst.server import _validate_select_only

    # These should all pass without raising
    _validate_select_only("SELECT * FROM customers")
    _validate_select_only("  select id FROM orders LIMIT 10  ")
    _validate_select_only("SELECT COUNT(*) FROM order_items")


def test_validate_select_only_rejects_non_select():
    """The validator should raise ValueError for non-SELECT statements."""
    from mcp_sql_analyst.server import _validate_select_only

    with pytest.raises(ValueError):
        _validate_select_only("DROP TABLE customers")

    with pytest.raises(ValueError):
        _validate_select_only("INSERT INTO customers VALUES (1)")

    with pytest.raises(ValueError):
        _validate_select_only("UPDATE products SET unit_price = 0")

    with pytest.raises(ValueError):
        _validate_select_only("SELECT 1; DROP TABLE customers")  # multi-statement
