"""
Test ReAct grafu bez placeného volání LLM.

Místo Claude se použije falešný chat model se scénářem odpovědí: nejdřív požádá
o nástroj sql_query, pak o calculator a nakonec odpoví textem. Nástroje přitom
běží doopravdy – přes stdio spojení s MCP serverem.
"""

import asyncio
from contextlib import AsyncExitStack

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage

import agent


class FakeToolModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def test_react_loop_with_mcp_tools():
    script = iter([
        AIMessage("", tool_calls=[{
            "name": "sql_query", "id": "c1",
            "args": {"query": "SELECT SUM(b.price * o.quantity) FROM orders o "
                              "JOIN books b ON b.id = o.book_id WHERE o.status != 'zrušená'"},
        }]),
        AIMessage("", tool_calls=[{"name": "calculator", "id": "c2", "args": {"expression": "6718 * 1.21"}}]),
        AIMessage("Tržby bez zrušených objednávek jsou 6718 Kč, s DPH 8128.78 Kč."),
    ])

    async def run():
        async with AsyncExitStack() as stack:
            tools = await agent.open_mcp_tools(stack, agent.load_mcp_connections())
            graph = agent.build_graph(FakeToolModel(messages=script), tools)
            answer = await agent.ask(graph, "Jaké jsou tržby s DPH?", verbose=False)
            state = await graph.aget_state({"configurable": {"thread_id": "cli"}})
            return answer, state.values["messages"]

    answer, messages = asyncio.run(run())
    tool_results = [m.content for m in messages if isinstance(m, ToolMessage)]

    assert "6718" in str(tool_results[0])      # výsledek SQL z databáze
    assert "8128.78" in str(tool_results[1])    # výsledek kalkulačky
    assert answer.startswith("Tržby")
