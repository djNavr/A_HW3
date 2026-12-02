# A_HW3 – Agent s nástroji (LangGraph + MCP + Claude)

AI agent pro knihkupectví, který odpovídá na dotazy v přirozeném jazyce (česky) přes
LLM **Claude** (Anthropic). Pro odpověď si sám vybírá a volá **nástroje** – ty nejsou
napsané jako „framework-specific“ tooly, ale jsou vystavené přes **MCP** (Model Context
Protocol) z vlastního MCP serveru.

| Volba | Řešení |
|---|---|
| **Typ agenta** | **ReAct** (Reason + Act) – model přemýšlí, volá nástroje, vidí výsledky a opakuje, dokud nemá odpověď |
| **Framework** | **LangGraph** (graf sestavený ručně ze `StateGraph`) |
| **LLM** | Claude Opus 5.5 přes `langchain-anthropic` |
| **Nástroje** | vlastní **MCP server** (`mcp_server/server.py`), připojený přes `langchain-mcp-adapters` |

## Architektura

```
             ┌──────────────────────── LangGraph ────────────────────────┐
 uživatel ──▶│ START ─▶ [agent] ──tool_calls?──▶ [tools] ──┐             │
             │            ▲  Claude                         │             │
             │            └─────────── výsledky ────────────┘             │
             │          [agent] ──bez tool_calls──▶ END ─▶ odpověď        │
             └────────────────────────────────┬──────────────────────────┘
                                              │ MCP (stdio)
                                              ▼
                              MCP server „bookshop-tools“
            ┌──────────────┬───────────────────┬────────────┬──────────────────┬─────────────┐
            │ sql_schema   │ wikipedia_search  │ calculator │ current_datetime │ web_search* │
            │ sql_query    │ (Wikipedia API)   │ (bez eval) │ (časové zóny)    │ (Tavily)    │
            └──────┬───────┴───────────────────┴────────────┴──────────────────┴─────────────┘
                   ▼
           SQLite databáze knihkupectví (read-only)
```
\* `web_search` se zaregistruje jen tehdy, je-li nastaven `TAVILY_API_KEY`.

- **`agent`** – uzel, který zavolá Claude se systémovým promptem a seznamem nástrojů.
- **`tools`** – `ToolNode`, který provede požadovaná volání nástrojů (přes MCP session).
- **`tools_condition`** – podmíněná hrana: když model chce nástroj → `tools`, jinak → `END`.
- **Paměť** – `MemorySaver` checkpointer; v interaktivním režimu agent zná celou konverzaci.

### Proč MCP místo framework-specific toolů

Nástroje žijí v samostatném procesu a mluví standardním protokolem. Agent si je při
startu načte dynamicky (`list_tools`), takže:
- stejný server lze bez úprav připojit do **Claude Desktop, Claude Code, Cursoru** či jiného
  frameworku (OpenAI Agents SDK, MS Agent Framework …),
- další nástroje (např. oficiální MCP servery pro filesystem, GitHub, Gmail…) se přidají jen
  záznamem v [`mcp_config.json`](mcp_config.json) – bez změny kódu agenta,
- server běží izolovaně a dostane jen vyjmenované proměnné prostředí (`pass_env`).

## Nástroje

| Nástroj | Typ | Popis |
|---|---|---|
| `sql_schema` | databáze (SQL) | vrátí `CREATE TABLE` všech tabulek |
| `sql_query` | databáze (SQL) | spustí **jen SELECT**; DB je otevřená v režimu `mode=ro`, takže zápis nejde ani omylem |
| `wikipedia_search` | Wikipedia | vyhledá články (výchozí cs.wikipedia.org) a vrátí úvodní odstavce s odkazy |
| `calculator` | výpočty | bezpečné vyhodnocení výrazu přes AST (žádné `eval`) |
| `current_datetime` | čas | aktuální datum/čas/den v týdnu v libovolné IANA zóně |
| `web_search` | vyhledávač | Tavily – aktuální informace z webu (volitelné) |

### Databáze

[`mcp_server/database.py`](mcp_server/database.py) při prvním spuštění vytvoří
`data/bookshop.db`:

| Tabulka | Sloupce |
|---|---|
| `authors` | id, name, country, birth_year |
| `books` | id, title, author_id, genre, year, price (Kč), stock (ks) |
| `customers` | id, name, email, city |
| `orders` | id, customer_id, book_id, quantity, order_date, status (`nová` / `odeslaná` / `doručená` / `zrušená`) |

## Instalace a spuštění

Vyžaduje Python 3.10+.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # a doplň ANTHROPIC_API_KEY (případně TAVILY_API_KEY)
```

Jednorázový dotaz:

```bash
python agent.py "Který autor má skladem nejvíc knih a kdy se narodil?"
```

Interaktivní chat (s pamětí konverzace):

```bash
python agent.py
```

Přepínače: `--model claude-sonnet-5-5` (jiný model), `-q` (nevypisovat volání nástrojů).

MCP server lze spustit i samostatně, např. v MCP Inspectoru:

```bash
npx @modelcontextprotocol/inspector python -m mcp_server.server
```

## Ukázkové dotazy

| Dotaz | Co agent udělá |
|---|---|
| *Které knihy nejsou skladem?* | `sql_schema` → `sql_query` |
| *Kolik jsme utržili v listopadu 2026 a kolik je to bez DPH 21 %?* | `sql_query` → `calculator` |
| *Kdo je nejlepší zákazník a co si koupil?* | `sql_query` (JOIN přes orders, customers, books) |
| *Od kterého autora prodáváme nejvíc titulů? Řekni mi o něm něco.* | `sql_query` → `wikipedia_search` |
| *Kolik let uplynulo od prvního vydání nejstarší knihy v nabídce?* | `sql_query` → `current_datetime` → `calculator` |

Ilustrační ukázka výstupu (volání nástrojů se vypisují průběžně; text odpovědi se liší běh od běhu):

```
🧑 > Od kterého autora prodáváme nejvíc titulů? Řekni mi o něm něco.
  🔧 sql_schema({})
     ↳ CREATE TABLE authors ( ⏎     id          INTEGER PRIMARY KEY, ⏎ …
  🔧 sql_query({"query": "SELECT a.name, COUNT(*) AS titles FROM books b JOIN authors a ON a.id = b.author_id GROUP BY a.name ORDER BY titles DESC LIMIT 1"})
     ↳ name | titles ⏎ Karel Čapek | 3
  🔧 wikipedia_search({"query": "Karel Čapek", "limit": 1})
     ↳ ## Karel Čapek ⏎ https://cs.wikipedia.org/wiki/Karel_%C4%8Capek ⏎ Karel Čapek … byl český spisovatel …

🤖 Nejvíc titulů (3) máme od Karla Čapka – R.U.R., Válka s mloky a Bílá nemoc. …
```

## Testy

Testy nevolají placené API: nástroje se testují přímo a ReAct smyčka se ověřuje
s falešným chat modelem, přičemž nástroje běží doopravdy přes MCP (stdio).

```bash
pytest
```

## Struktura projektu

```
.
├── agent.py               # LangGraph ReAct agent + CLI
├── mcp_config.json        # seznam MCP serverů, ke kterým se agent připojí
├── mcp_server/
│   ├── server.py          # MCP server s nástroji (FastMCP)
│   └── database.py        # schéma a ukázková data SQLite databáze
├── tests/                 # pytest
├── requirements.txt
└── .env.example
```
