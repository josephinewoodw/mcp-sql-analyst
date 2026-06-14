# mcp-sql-analyst

An MCP server that gives a language model safe, read-only, audited access to a SQL database.

## Why

Letting an analyst query a database in plain English is easy to demo and hard to do safely. The model can write the SQL; the real problem is the interface around it — making it read the schema before guessing column names, never run anything but `SELECT`, and log every call. That's what this builds. SQLite stands in for Snowflake/BigQuery here; the MCP surface is the same, only the connection changes.

## Design decisions

**stdio transport.** The client spawns the server as a subprocess and talks JSON-RPC over stdin/stdout. It's the MCP spec's primary transport and the right fit for a local, single-user tool: no port, no auth surface, the process boundary is the security boundary. Streamable HTTP only makes sense once you're serving multiple clients over a network (then bind to `127.0.0.1` or put OAuth at the ingress).

**Schema as a Resource, query as a Tool.** The core MCP call. Resources are application-controlled (the client puts them in context); Tools are model-controlled (the model decides to call them). Exposing the schema as a Resource means it's in context *before* the model reasons — so it reads the real columns instead of guessing and skipping a schema Tool it thinks it doesn't need. Read structure → write SQL → call `query()`. That ordering is a correctness property, not a style choice.

- Resources: `schema://`, `schema://{table}`, `audit://log`
- Tools: `list_tables()`, `query(sql)`
- Prompt: `analyst_prompt` — user-invoked; primes the schema-first loop so the analyst doesn't have to remember it.

**SELECT-only, two layers.** `query()` rejects anything that isn't a single `SELECT` (a semicolon split catches `SELECT 1; DROP TABLE …` before execution) and opens SQLite read-only (`mode=ro`), so writes are impossible at the connection level even if the lexical check is bypassed. Every call — including rejected ones — is logged to `audit://log`, which is itself a Resource, so the server is self-inspectable. It's a lexical guard, not a full SQL firewall; production would add table/column allowlisting and a real parser.

## Architecture

```
  User (Claude Desktop)
    │  stdio (JSON-RPC over stdin/stdout)
    ▼
  MCP Server (this repo)
    ├── Resources:  schema://         → demo.db schema
    │               schema://{table}  → single-table schema
    │               audit://log       → audit.db
    ├── Tools:      list_tables()     → table names
    │               query(sql)        → SELECT on demo.db, logs to audit.db
    └── Prompt:     analyst_prompt    → schema-first workflow template
    ▼
  SQLite: demo.db (e-commerce sample) · audit.db (append-only log)
```

## At production scale

- **Auth** — stdio has no auth surface (fine for local); a hosted HTTP service needs OAuth plus identity in the audit log (who ran what, not just what ran).
- **Transport** — stdio → Streamable HTTP once it serves more than one client.
- **Allowlisting** — restrict which tables/columns the model can read; only expose `schema://{table}` for allowed tables.
- **Schema at scale** — the full-schema dump doesn't fit for hundreds of tables; embed per-table schema and retrieve only the relevant ones.
- **Approval step** — preview the SQL and require confirmation before `query()` runs (interrupt → confirm → resume).

## Setup

```bash
pip install -e ".[dev]"   # Python >=3.11
python data/seed.py       # regenerate demo.db if needed (already committed)
pytest tests/ -v
python -m mcp_sql_analyst.server   # run manually; Claude Desktop spawns it for you
```

**Claude Desktop** — add to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "sql-analyst": {
      "command": "/absolute/path/to/venv/bin/python",
      "args": ["-m", "mcp_sql_analyst.server"],
      "cwd": "/path/to/mcp-sql-analyst"
    }
  }
}
```

Use the venv's absolute Python path — Claude Desktop spawns the server with a minimal environment, so bare `python` can silently fail to find the module. With `uv`: `"command": "uv", "args": ["run", "python", "-m", "mcp_sql_analyst.server"]`. Restart after editing.

## Usage

Every question runs the same loop. Example — *"Which product category had the highest revenue?"*:

1. Model reads `schema://`, sees `order_items.sale_price` / `product_id` and `products.category`
2. Calls `query("SELECT p.category, SUM(oi.quantity * oi.sale_price) AS revenue FROM order_items oi JOIN products p ON oi.product_id = p.id GROUP BY p.category ORDER BY revenue DESC LIMIT 5")`
3. Reads the result and answers in plain language.

The point: it never guesses column names. Schema first, then SQL that matches the real data model.

## MCP surface

| Primitive | Name               | Description                    |
| --------- | ------------------ | ------------------------------ |
| Resource  | `schema://`        | Full DB schema                 |
| Resource  | `schema://{table}` | One table's schema             |
| Resource  | `audit://log`      | Read-only invocation log       |
| Tool      | `list_tables()`    | Table names + descriptions     |
| Tool      | `query(sql)`       | Runs a SELECT; rejects DDL/DML |
| Prompt    | `analyst_prompt`   | Primes schema-before-query     |

## What this isn't

A local, single-user demo: no auth, no HTTP, no NL-to-SQL parser (the model writes SQL; this validates and runs it). SQLite keeps it dependency-free; the MCP surface matches what a Snowflake/BigQuery connector would expose. Scope choices, not omissions.
