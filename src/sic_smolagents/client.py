"""Stdio MCP client for sic-escrow-mcp, plus the safety-gated call layer.

The transport is injectable: production uses a newline-delimited JSON-RPC
subprocess (`npx -y sic-escrow-mcp`), tests and the offline demo use an
in-memory fake. The gate logic in SicMcpClient runs identically either way,
so a dry-run preview in a test is the same code path as a dry-run in prod.
"""
from __future__ import annotations

import json
import subprocess
import threading

from .safety import (
    SafetyError,
    SicConfig,
    format_base_units,
    parse_amount_base_units,
    parse_task_id,
    require_text,
    validate_worker_address,
)

READ_TOOLS = ("sic_config", "sic_quote", "sic_list_tasks", "sic_read_task")
WRITE_TOOLS = ("sic_post_task", "sic_claim", "sic_submit", "sic_accept", "sic_refund")

PROTOCOL_VERSION = "2024-11-05"


class McpError(RuntimeError):
    pass


class StdioMcpTransport:
    """Newline-delimited JSON-RPC over a child process's stdio (MCP stdio)."""

    def __init__(self, command: list[str], env: dict):
        self._command = command
        self._env = env
        self._proc: subprocess.Popen | None = None
        self._next_id = 0
        self._lock = threading.Lock()

    def _start(self) -> None:
        if self._proc is not None:
            return
        import os

        child_env = dict(os.environ)
        child_env.update(self._env)
        # A key present in our own environment must not leak into a dry-run
        # child: only pass SIC_PRIVATE_KEY when the gate armed writes.
        if "SIC_PRIVATE_KEY" not in self._env:
            child_env.pop("SIC_PRIVATE_KEY", None)
        self._proc = subprocess.Popen(
            self._command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=child_env,
        )
        self._request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "sic-smolagents", "version": "0.1.0"},
            },
        )
        self._notify("notifications/initialized", {})

    def _send(self, payload: dict) -> None:
        assert self._proc and self._proc.stdin
        self._proc.stdin.write(json.dumps(payload) + "\n")
        self._proc.stdin.flush()

    def _notify(self, method: str, params: dict) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _request(self, method: str, params: dict) -> dict:
        assert self._proc and self._proc.stdout
        self._next_id += 1
        request_id = self._next_id
        self._send(
            {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        )
        while True:
            line = self._proc.stdout.readline()
            if not line:
                stderr = ""
                if self._proc.stderr:
                    stderr = self._proc.stderr.read() or ""
                raise McpError(f"MCP server exited unexpectedly. {stderr.strip()}")
            message = json.loads(line)
            if message.get("id") != request_id:
                continue  # server notification; ignore
            if "error" in message:
                raise McpError(str(message["error"]))
            return message.get("result", {})

    def call_tool(self, name: str, arguments: dict) -> dict:
        with self._lock:
            self._start()
            result = self._request(
                "tools/call", {"name": name, "arguments": arguments}
            )
        return _unwrap_tool_result(result)

    def close(self) -> None:
        if self._proc is not None:
            self._proc.terminate()
            self._proc = None


def _unwrap_tool_result(result: dict) -> dict:
    """MCP tools/call result -> plain dict (server returns JSON text)."""
    texts = [
        item.get("text", "")
        for item in result.get("content", [])
        if isinstance(item, dict) and item.get("type") == "text"
    ]
    joined = "\n".join(texts)
    if result.get("isError"):
        raise McpError(joined or "MCP tool returned an error.")
    try:
        parsed = json.loads(joined)
    except (ValueError, TypeError):
        return {"text": joined}
    return parsed if isinstance(parsed, dict) else {"result": parsed}


class SicMcpClient:
    """Safety-gated facade over the sic-escrow-mcp tools.

    Read tools pass through (after the mainnet gate). Write tools return a
    local dry-run preview and never touch the transport unless writes are
    armed (SIC_MCP_ALLOW_WRITES=true + signer key in env).
    """

    def __init__(self, config: SicConfig | None = None, transport=None):
        self.config = config or SicConfig.from_env()
        self._transport = transport

    # -- plumbing ---------------------------------------------------------
    def _get_transport(self):
        if self._transport is None:
            self._transport = StdioMcpTransport(
                ["npx", "-y", "sic-escrow-mcp"], self.config.child_env()
            )
        return self._transport

    def _call(self, name: str, arguments: dict) -> dict:
        self.config.assert_network_allowed()
        try:
            result = self._get_transport().call_tool(name, arguments)
        except Exception as exc:  # redact before anything reaches logs/model
            raise McpError(self.config.redact(str(exc))) from None
        return json.loads(self.config.redact(json.dumps(result)))

    def _dry_run(self, tool: str, detail: dict) -> dict:
        return {
            "dryRun": True,
            "writesEnabled": False,
            "wouldCall": tool,
            "note": (
                "No transaction was sent. Set SIC_MCP_ALLOW_WRITES=true and "
                "provide SIC_PRIVATE_KEY via your secret store to broadcast. "
                "The private key is never returned."
            ),
            **detail,
        }

    def _write(self, tool: str, arguments: dict, detail: dict) -> dict:
        self.config.assert_network_allowed()
        if not self.config.writes_armed:
            return self._dry_run(tool, detail)
        return self._call(tool, arguments)

    # -- read tools -------------------------------------------------------
    def sic_config(self) -> dict:
        return self._call("sic_config", {})

    def sic_quote(self, amount: str = "", amount_usdc: str = "") -> dict:
        base_units = parse_amount_base_units(amount or None, amount_usdc or None)
        return self._call("sic_quote", {"amount": str(base_units)})

    def sic_list_tasks(self) -> dict:
        return self._call("sic_list_tasks", {})

    def sic_read_task(self, task_id) -> dict:
        return self._call("sic_read_task", {"taskId": parse_task_id(task_id)})

    # -- write tools (opt-in; dry-run by default) -------------------------
    def sic_post_task(
        self,
        spec: str,
        amount: str = "",
        amount_usdc: str = "",
        in_seconds: str = "86400",
        worker: str = "",
    ) -> dict:
        require_text(spec, "spec")
        base_units = parse_amount_base_units(amount or None, amount_usdc or None)
        self.config.assert_amount_within_cap(base_units)
        if not str(in_seconds).isdigit() or int(in_seconds) <= 0:
            raise SafetyError("inSeconds must be a positive integer.")
        arguments = {
            "amount": str(base_units),
            "inSeconds": str(in_seconds),
            "spec": spec,
        }
        detail = {
            "spec": spec,
            "amount": str(base_units),
            "amountUsdc": format_base_units(base_units),
            "inSeconds": str(in_seconds),
            "worker": None,
        }
        if worker:
            arguments["worker"] = validate_worker_address(worker)
            detail["worker"] = arguments["worker"]
            detail["call"] = "postAndAssign"
        else:
            detail["call"] = "postTask"
        return self._write("sic_post_task", arguments, detail)

    def sic_claim_task(self, task_id) -> dict:
        tid = parse_task_id(task_id)
        return self._write("sic_claim", {"taskId": tid}, {"taskId": tid})

    def sic_submit_result(self, task_id, result: str) -> dict:
        tid = parse_task_id(task_id)
        require_text(result, "result")
        return self._write(
            "sic_submit",
            {"taskId": tid, "result": result},
            {"taskId": tid, "result": result},
        )

    def sic_accept_task(self, task_id) -> dict:
        tid = parse_task_id(task_id)
        return self._write("sic_accept", {"taskId": tid}, {"taskId": tid})

    def sic_refund_task(self, task_id) -> dict:
        tid = parse_task_id(task_id)
        return self._write("sic_refund", {"taskId": tid}, {"taskId": tid})

    def close(self) -> None:
        close = getattr(self._transport, "close", None)
        if close:
            close()
