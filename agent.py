"""
A_HW3 – ReAct agent v LangGraphu, který používá nástroje přes MCP.

Architektura:
    uživatel ─▶ [agent]  ──(tool_calls?)──▶ [tools] ──┐
                  ▲  LLM: Claude (Anthropic)           │
                  └────────────────────────────────────┘
                  └─(žádné tool_calls)─▶ END → odpověď

  - Graf je postavený ručně z uzlů StateGraph (agent ⇄ tools), tedy klasický
    ReAct cyklus: model přemýšlí → zavolá nástroj → vidí výsledek → … → odpoví.
  - Nástroje nejsou definované v LangChainu, ale načítají se z MCP serverů
    uvedených v `mcp_config.json` (výchozí je vlastní server `mcp_server/server.py`).
  - Paměť konverzace drží checkpointer (MemorySaver), takže v interaktivním
    režimu agent zná předchozí otázky.

Spuštění:
    python agent.py                      # interaktivní chat
    python agent.py "Kolik knih od Čapka máme skladem?"
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from contextlib import AsyncExitStack
from pathlib import Path

from dotenv import load_dotenv
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

PROJECT_DIR = Path(__file__).resolve().parent
MCP_CONFIG = PROJECT_DIR / "mcp_config.json"
DEFAULT_MODEL = "claude-opus-5-5"

SYSTEM_PROMPT = """Jsi asistent knihkupectví. Odpovídáš česky, věcně a stručně.

K dispozici máš nástroje (přes MCP):
- sql_schema / sql_query: databáze knihkupectví (autoři, knihy, zákazníci, objednávky).
  Než napíšeš první SQL dotaz, zjisti schéma. Píšeš jen SELECT (SQLite).
  Zrušené objednávky (status 'zrušená') nepočítej do tržeb ani prodejů, pokud uživatel neřekne jinak.
- wikipedia_search: obecné a encyklopedické informace (autoři, díla, historie).
- calculator: všechny výpočty (DPH, součty, průměry, procenta) – nepočítej z hlavy.
- current_datetime: dnešní datum a čas (např. pro „tento měsíc“, „před kolika lety“).
- web_search (je-li k dispozici): aktuální informace z webu.

Pravidla:
- Čísla o obchodě ber výhradně z databáze, nic si nevymýšlej.
- Když nástroj vrátí chybu, oprav dotaz a zkus to znovu.
- U informací z Wikipedie nebo webu uveď zdroj (odkaz).
"""


# ---------------------------------------------------------------------------
# MCP – načtení nástrojů
# ---------------------------------------------------------------------------

def load_mcp_connections(path: Path = MCP_CONFIG) -> dict:
    """Načte konfiguraci MCP serverů a doplní zástupné hodnoty {python} a {project_dir}."""
    config = json.loads(path.read_text(encoding="utf-8"))
    connections = {}
    for name, server in config.items():
        server = dict(server)
        pass_env = server.pop("pass_env", [])
        if server.get("transport") == "stdio":
            server["command"] = server["command"].replace("{python}", sys.executable)
            if "cwd" in server:
                server["cwd"] = server["cwd"].replace("{project_dir}", str(PROJECT_DIR))
            # stdio server dostane jen bezpečnou podmnožinu prostředí + vyjmenované klíče
            env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}
            env.update({k: os.environ[k] for k in pass_env if os.environ.get(k)})
            server["env"] = env
        connections[name] = server
    return connections


async def open_mcp_tools(stack: AsyncExitStack, connections: dict) -> list[BaseTool]:
    """Otevře trvalé spojení s každým MCP serverem a vrátí jeho nástroje jako LangChain tooly."""
    client = MultiServerMCPClient(connections)
    tools: list[BaseTool] = []
    for name in connections:
        session = await stack.enter_async_context(client.session(name))
        tools.extend(await load_mcp_tools(session))
    return tools


# ---------------------------------------------------------------------------
# LangGraph – ReAct graf
# ---------------------------------------------------------------------------

def build_llm(model: str) -> ChatAnthropic:
    return ChatAnthropic(
        model=model,
        max_tokens=16000,
        # Kdyby bezpečnostní klasifikátor požadavek odmítl, API ho samo zopakuje
        # na záložním modelu (server-side fallback).
        betas=["server-side-fallback-2026-07-01"],
        model_kwargs={"fallbacks": "default"},
    )


def build_graph(llm, tools: list[BaseTool]):
    """Sestaví ReAct graf: agent ⇄ tools, s pamětí konverzace."""
    llm_with_tools = llm.bind_tools(tools)

    async def agent_node(state: MessagesState) -> dict:
        messages = [SystemMessage(SYSTEM_PROMPT), *state["messages"]]
        response = await llm_with_tools.ainvoke(messages)
        return {"messages": [response]}

    graph = StateGraph(MessagesState)
    graph.add_node("agent", agent_node)
    graph.add_node("tools", ToolNode(tools, handle_tool_errors=True))
    graph.add_edge(START, "agent")
    # tools_condition: má-li poslední zpráva tool_calls → "tools", jinak → END
    graph.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
    graph.add_edge("tools", "agent")
    return graph.compile(checkpointer=MemorySaver())


# ---------------------------------------------------------------------------
# Běh agenta
# ---------------------------------------------------------------------------

def _text(message: AIMessage) -> str:
    """Vytáhne z odpovědi modelu jen textové bloky (bez thinking / tool_use)."""
    content = message.content
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


async def ask(graph, question: str, thread_id: str = "cli", verbose: bool = True) -> str:
    """Pošle dotaz agentovi; průběžně vypisuje volání nástrojů a vrátí finální odpověď."""
    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 30}
    answer = ""
    async for update in graph.astream(
        {"messages": [HumanMessage(question)]}, config, stream_mode="updates"
    ):
        for node, data in update.items():
            for msg in data.get("messages", []):
                if isinstance(msg, AIMessage):
                    for call in msg.tool_calls:
                        if verbose:
                            args = json.dumps(call["args"], ensure_ascii=False)
                            print(f"  🔧 {call['name']}({args})")
                    if not msg.tool_calls:
                        answer = _text(msg)
                elif isinstance(msg, ToolMessage) and verbose:
                    preview = str(msg.content).replace("\n", " ⏎ ")
                    print(f"     ↳ {preview[:160]}{'…' if len(preview) > 160 else ''}")
    return answer


async def main() -> None:
    load_dotenv(PROJECT_DIR / ".env")
    parser = argparse.ArgumentParser(description="ReAct agent (LangGraph + MCP + Claude)")
    parser.add_argument("question", nargs="*", help="dotaz; bez něj se spustí interaktivní chat")
    parser.add_argument("--model", default=os.environ.get("AGENT_MODEL", DEFAULT_MODEL))
    parser.add_argument("-q", "--quiet", action="store_true", help="nevypisovat volání nástrojů")
    args = parser.parse_args()

    async with AsyncExitStack() as stack:
        tools = await open_mcp_tools(stack, load_mcp_connections())
        graph = build_graph(build_llm(args.model), tools)
        print(f"Model: {args.model} | MCP nástroje: {', '.join(t.name for t in tools)}\n")

        if args.question:
            print(await ask(graph, " ".join(args.question), verbose=not args.quiet))
            return

        print("Interaktivní režim – napiš dotaz (konec: 'exit').")
        while True:
            try:
                question = input("\n🧑 > ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if question.lower() in {"exit", "quit", "konec"}:
                break
            if question:
                answer = await ask(graph, question, verbose=not args.quiet)
                print(f"\n🤖 {answer}")


if __name__ == "__main__":
    asyncio.run(main())
