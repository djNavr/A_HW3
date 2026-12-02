"""
MCP server s nástroji pro agenta.

Nástroje nejsou napsané jako „framework-specific“ tooly (např. @tool z LangChainu),
ale jako samostatný MCP server (Model Context Protocol). Agent se k němu připojí
přes stdio a nástroje si načte dynamicky – stejný server by šlo použít i z Claude
Desktop, Claude Code, Cursoru nebo jiného MCP klienta.

Nástroje:
  - sql_schema        – popis tabulek databáze knihkupectví
  - sql_query         – read-only SQL dotaz (SELECT) nad SQLite databází
  - wikipedia_search  – vyhledání na Wikipedii + úvodní odstavce článků
  - calculator        – bezpečná kalkulačka (bez eval)
  - current_datetime  – aktuální datum a čas v zadané časové zóně
  - web_search        – vyhledávání na webu přes Tavily (jen když je nastaven TAVILY_API_KEY)

Samostatné spuštění (pro ladění, např. přes MCP Inspector):
    python -m mcp_server.server
"""

from __future__ import annotations

import ast
import math
import operator
import os
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from mcp.server.fastmcp import FastMCP

from mcp_server.database import DB_PATH, ensure_database

mcp = FastMCP("bookshop-tools", log_level="WARNING")

HTTP_HEADERS = {"User-Agent": "A_HW3-tool-agent/1.0 (educational project)"}
MAX_ROWS = 200


# ---------------------------------------------------------------------------
# Databáze (SQL)
# ---------------------------------------------------------------------------

def _connect_readonly() -> sqlite3.Connection:
    ensure_database()
    # mode=ro → databázi nelze změnit ani omylem (INSERT/UPDATE/DROP selžou)
    return sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)


@mcp.tool()
def sql_schema() -> str:
    """Vrátí schéma databáze knihkupectví (tabulky, sloupce a jejich význam).

    Zavolej vždy předtím, než napíšeš SQL dotaz, pokud schéma ještě neznáš.
    """
    with _connect_readonly() as conn:
        rows = conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table' ORDER BY name"
        ).fetchall()
    return "\n\n".join(sql for _, sql in rows)


@mcp.tool()
def sql_query(query: str) -> str:
    """Spustí read-only SQL dotaz (SQLite dialekt) nad databází knihkupectví.

    Povolený je jen jeden příkaz SELECT (případně WITH ... SELECT).
    Tabulky: authors, books, customers, orders. Ceny jsou v Kč.
    Vrací výsledek jako tabulku oddělenou znakem '|' (max. 200 řádků).
    """
    statement = query.strip().rstrip(";").strip()
    first_word = statement.split(None, 1)[0].upper() if statement else ""
    if first_word not in {"SELECT", "WITH"}:
        return "CHYBA: povolené jsou pouze dotazy SELECT."
    if ";" in statement:
        return "CHYBA: povolený je jen jeden SQL příkaz."

    try:
        with _connect_readonly() as conn:
            cursor = conn.execute(statement)
            columns = [c[0] for c in cursor.description or []]
            rows = cursor.fetchmany(MAX_ROWS + 1)
    except sqlite3.Error as exc:
        return f"CHYBA SQL: {exc}"

    if not rows:
        return "Dotaz nevrátil žádné řádky."
    truncated = len(rows) > MAX_ROWS
    rows = rows[:MAX_ROWS]
    lines = [" | ".join(columns)]
    lines += [" | ".join("NULL" if v is None else str(v) for v in row) for row in rows]
    if truncated:
        lines.append(f"... (zobrazeno prvních {MAX_ROWS} řádků)")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Wikipedia
# ---------------------------------------------------------------------------

@mcp.tool()
def wikipedia_search(query: str, lang: str = "cs", limit: int = 3) -> str:
    """Vyhledá články na Wikipedii a vrátí jejich úvodní odstavce a odkazy.

    Args:
        query: hledaný výraz (např. "Karel Čapek").
        lang: jazyková verze Wikipedie ("cs", "en", ...). Výchozí je čeština.
        limit: počet vrácených článků (1–5).
    """
    limit = max(1, min(int(limit), 5))
    params = {
        "action": "query",
        "format": "json",
        "formatversion": 2,
        "generator": "search",
        "gsrsearch": query,
        "gsrlimit": limit,
        "prop": "extracts|info",
        "exintro": 1,
        "explaintext": 1,
        "exlimit": limit,
        "exchars": 1200,
        "inprop": "url",
    }
    try:
        resp = httpx.get(
            f"https://{lang}.wikipedia.org/w/api.php",
            params=params,
            headers=HTTP_HEADERS,
            timeout=15,
        )
        resp.raise_for_status()
        pages = resp.json().get("query", {}).get("pages", [])
    except (httpx.HTTPError, ValueError) as exc:
        return f"CHYBA: Wikipedii se nepodařilo dotázat ({exc})."

    if not pages:
        return f"Na {lang}.wikipedia.org nebylo pro '{query}' nic nalezeno."
    pages.sort(key=lambda p: p.get("index", 0))
    parts = [
        f"## {p['title']}\n{p.get('fullurl', '')}\n{p.get('extract', '').strip()}"
        for p in pages
    ]
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# Kalkulačka
# ---------------------------------------------------------------------------

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS = {
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "log": math.log,
    "log10": math.log10,
    "exp": math.exp,
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
}
_CONSTS = {"pi": math.pi, "e": math.e}


def _eval_node(node: ast.AST) -> float:
    """Bezpečné vyhodnocení AST – žádné eval(), povolené jsou jen matematické operace."""
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left, right = _eval_node(node.left), _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("příliš velký exponent")
        return _BIN_OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand))
    if isinstance(node, ast.Name) and node.id in _CONSTS:
        return _CONSTS[node.id]
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in _FUNCS
        and not node.keywords
    ):
        return _FUNCS[node.func.id](*(_eval_node(a) for a in node.args))
    raise ValueError(f"nepodporovaný výraz: {ast.dump(node)[:60]}")


@mcp.tool()
def calculator(expression: str) -> str:
    """Spočítá matematický výraz, např. "(249 * 3) * 1.21" nebo "sqrt(2) * pi".

    Podporuje + - * / // % **, závorky, funkce sqrt, sin, cos, tan, log, log10,
    exp, abs, round, min, max a konstanty pi, e.
    """
    try:
        result = _eval_node(ast.parse(expression, mode="eval"))
    except (SyntaxError, ValueError, TypeError, ZeroDivisionError, OverflowError) as exc:
        return f"CHYBA: {exc}"
    if isinstance(result, float) and result.is_integer():
        result = int(result)
    return str(result)


# ---------------------------------------------------------------------------
# Datum a čas
# ---------------------------------------------------------------------------

@mcp.tool()
def current_datetime(timezone: str = "Europe/Prague") -> str:
    """Vrátí aktuální datum, čas a den v týdnu v zadané časové zóně (IANA, např. "Europe/Prague")."""
    try:
        now = datetime.now(ZoneInfo(timezone))
    except ZoneInfoNotFoundError:
        return f"CHYBA: neznámá časová zóna '{timezone}'."
    days = ["pondělí", "úterý", "středa", "čtvrtek", "pátek", "sobota", "neděle"]
    return f"{now.isoformat(timespec='seconds')} ({days[now.weekday()]}, {timezone})"


# ---------------------------------------------------------------------------
# Webové vyhledávání (Tavily) – volitelné
# ---------------------------------------------------------------------------

def web_search(query: str, max_results: int = 5) -> str:
    """Vyhledá aktuální informace na webu (Tavily). Vrátí stručnou odpověď a seznam zdrojů.

    Použij pro aktuální události a informace, které nejsou v databázi ani na Wikipedii.
    """
    try:
        resp = httpx.post(
            "https://api.tavily.com/search",
            headers={**HTTP_HEADERS, "Authorization": f"Bearer {os.environ['TAVILY_API_KEY']}"},
            json={
                "query": query,
                "max_results": max(1, min(int(max_results), 10)),
                "include_answer": True,
            },
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        return f"CHYBA: webové vyhledávání selhalo ({exc})."

    parts = []
    if data.get("answer"):
        parts.append(f"Shrnutí: {data['answer']}")
    for r in data.get("results", []):
        parts.append(f"- {r.get('title')} ({r.get('url')})\n  {r.get('content', '')[:500]}")
    return "\n".join(parts) or "Nic nenalezeno."


# Nástroj se zaregistruje jen tehdy, když je k dispozici API klíč –
# agent tak nevidí nástroj, který by stejně nefungoval.
if os.environ.get("TAVILY_API_KEY"):
    mcp.tool()(web_search)


if __name__ == "__main__":
    ensure_database()
    mcp.run(transport="stdio")
