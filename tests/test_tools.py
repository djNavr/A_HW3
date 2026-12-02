"""Testy samotných nástrojů MCP serveru (bez LLM a bez sítě)."""

from mcp_server import server


def test_sql_schema_lists_tables():
    schema = server.sql_schema()
    for table in ("authors", "books", "customers", "orders"):
        assert f"CREATE TABLE {table}" in schema


def test_sql_query_select():
    result = server.sql_query("SELECT title FROM books WHERE author_id = 1 ORDER BY id")
    assert result.splitlines() == ["title", "R.U.R.", "Válka s mloky", "Bílá nemoc"]


def test_sql_query_rejects_writes():
    assert server.sql_query("DELETE FROM books").startswith("CHYBA")
    assert server.sql_query("SELECT 1; DROP TABLE books").startswith("CHYBA")
    assert "R.U.R." in server.sql_query("SELECT title FROM books WHERE id = 1")


def test_sql_query_reports_sql_errors():
    assert server.sql_query("SELECT nope FROM books").startswith("CHYBA SQL")


def test_calculator():
    assert server.calculator("(249 * 3) * 1.21") == "903.87"
    assert server.calculator("2 ** 10") == "1024"
    assert server.calculator("max(3, 7) + sqrt(16)") == "11"
    assert server.calculator("__import__('os')").startswith("CHYBA")
    assert server.calculator("1 / 0").startswith("CHYBA")


def test_current_datetime():
    assert "Europe/Prague" in server.current_datetime()
    assert server.current_datetime("Mars/Olympus").startswith("CHYBA")
