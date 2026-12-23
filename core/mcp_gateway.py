"""Synchronous gateway to the two MCP servers.

stdio mode spawns each server as a real MCP subprocess (default). inprocess mode connects to the
FastMCP objects directly (used by fast unit tests). A dedicated event-loop thread keeps connections
open so Streamlit/LangGraph code can stay synchronous.
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading
from typing import Any

from fastmcp import Client
from fastmcp.client.transports import StdioTransport

from config.settings import ROOT, get_settings

SERVERS = {"db": "mcp_db_server.py", "policy": "mcp_policy_server.py"}

# Tools the agent graph is allowed to call. Everything else (e.g. reset_demo_data) is refused here.
AGENT_TOOL_WHITELIST = {
    "db": {"get_customer_history", "get_order_details", "check_fraud_status", "verify_order_eligibility", "prepare_refund",
           "decide_refund", "execute_refund", "get_transaction_history", "get_approval", "log_event", "upsert_ticket"},
    "policy": {"search_policies", "get_policy", "list_policies"},
}


class McpGateway:
    def __init__(self, mode: str | None = None) -> None:
        self.mode = mode or get_settings().mcp_mode
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True, name="mcp-gateway")
        self._thread.start()
        self._clients: dict[str, Client] = {}
        self._lock = threading.Lock()
        self._run(self._open())

    def _run(self, coro, timeout: float = 120):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    def _make_client(self, name: str) -> Client:
        if self.mode == "inprocess":
            if name == "db":
                import mcp_db_server as mod
            else:
                import mcp_policy_server as mod
            return Client(mod.mcp)
        env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONUNBUFFERED": "1"}
        return Client(StdioTransport(command=sys.executable, args=[str(ROOT / SERVERS[name])], env=env, cwd=str(ROOT)))

    async def _open(self) -> None:
        for name in SERVERS:
            client = self._make_client(name)
            await client.__aenter__()
            self._clients[name] = client

    def call(self, server: str, tool: str, args: dict[str, Any] | None = None, *, agent: bool = True) -> dict[str, Any]:
        if agent and tool not in AGENT_TOOL_WHITELIST[server]:
            return {"ok": False, "error": "TOOL_NOT_ALLOWED", "message": f"{tool} is not in the agent tool whitelist"}
        async def _go():
            res = await self._clients[server].call_tool(tool, args or {}, raise_on_error=False)
            if res.is_error:
                text = " ".join(getattr(c, "text", "") for c in res.content)
                return {"ok": False, "error": "TOOL_ERROR", "message": text[:500]}
            data = res.data if res.data is not None else res.structured_content
            return data if isinstance(data, dict) else {"ok": True, "result": data}
        with self._lock:
            return self._run(_go())

    def list_tools(self, server: str) -> list[str]:
        async def _go():
            return sorted(t.name for t in await self._clients[server].list_tools())
        with self._lock:
            return self._run(_go())

    def close(self) -> None:
        async def _close():
            for c in self._clients.values():
                try:
                    await c.__aexit__(None, None, None)
                except Exception:  # noqa: BLE001
                    pass
        try:
            self._run(_close(), timeout=15)
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)

    # convenience
    def db(self, tool: str, **args: Any) -> dict[str, Any]:
        return self.call("db", tool, args)

    def policy(self, tool: str, **args: Any) -> dict[str, Any]:
        return self.call("policy", tool, args)
