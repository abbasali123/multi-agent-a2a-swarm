"""An agent's own loop: a small ReAct graph over MCP tools. Tool calls the model emits together run in parallel."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode

from swarm.agents.llm import content_text

MAX_STEPS = 10


def build_react(llm: BaseChatModel, tools: list[BaseTool], system: str):
    bound = llm.bind_tools(tools)

    async def agent(state: MessagesState) -> dict[str, Any]:
        return {
            "messages": [await bound.ainvoke([SystemMessage(content=system), *state["messages"]])]
        }

    def route(state: MessagesState) -> str:
        return "tools" if getattr(state["messages"][-1], "tool_calls", None) else END

    g = StateGraph(MessagesState)
    g.add_node("agent", agent)
    g.add_node("tools", ToolNode(tools, handle_tool_errors=True))
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", route, {"tools": "tools", END: END})
    g.add_edge("tools", "agent")
    return g.compile()


async def run_react(
    graph, user_text: str, on_step: Callable[[str], Awaitable[None]] | None = None
) -> tuple[str, list[dict[str, Any]]]:
    """Run the loop; returns the final answer and a trace of tool calls (name, args, truncated result)."""
    trace: list[dict[str, Any]] = []
    calls: dict[str, dict[str, Any]] = {}
    final = ""
    async for update in graph.astream(
        {"messages": [HumanMessage(content=user_text)]},
        {"recursion_limit": MAX_STEPS * 2},
        stream_mode="updates",
    ):
        for node, out in update.items():
            for msg in out["messages"]:
                msg: AnyMessage
                if node == "agent" and isinstance(msg, AIMessage):
                    if msg.tool_calls:
                        names = ", ".join(c["name"] for c in msg.tool_calls)
                        for c in msg.tool_calls:
                            calls[c["id"]] = {"name": c["name"], "args": c["args"]}
                        if on_step:
                            await on_step(
                                f"Calling {len(msg.tool_calls)} tool(s) in parallel: {names}"
                                if len(msg.tool_calls) > 1
                                else f"Calling {names}"
                            )
                    else:
                        final = content_text(msg.content)
                elif isinstance(msg, ToolMessage):
                    call = calls.get(msg.tool_call_id, {"name": msg.name, "args": {}})
                    trace.append(
                        {
                            **call,
                            "result": content_text(msg.content)[:6000],
                            "error": getattr(msg, "status", "") == "error",
                        }
                    )
    return final, trace
