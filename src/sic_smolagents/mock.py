"""In-memory fake of the sic-escrow-mcp tool surface.

Used by the unit tests and by `scripts/demo.py` when Anvil/Foundry is not
available. It mirrors the published server's shapes (JSON dicts, amounts as
base-unit strings, 50 bps fee rounded down) and tracks balances so the
hire-and-pay loop can assert exact settlement deltas offline.

This is a mock. Nothing here touches a chain, and the demo says so out loud.
"""
from __future__ import annotations

import hashlib

FEE_BPS = 50  # 0.50%, matches the published SIC deployment


class MockSicTransport:
    """Drop-in replacement for StdioMcpTransport.call_tool."""

    def __init__(self, poster_balance: int = 10_000_000):
        self.balances = {"poster": poster_balance, "worker": 0, "treasury": 0}
        self.escrow_locked = 0
        self.tasks: dict[str, dict] = {}
        self._next_task_id = 1
        self.calls: list[tuple[str, dict]] = []
        self._tx_counter = 0

    # -- helpers ----------------------------------------------------------
    def _tx(self) -> str:
        self._tx_counter += 1
        digest = hashlib.sha256(f"mock-tx-{self._tx_counter}".encode()).hexdigest()
        # Deliberately not 0x-shaped: a mock hash must never be mistaken
        # for a real transaction hash in a transcript.
        return "mock-tx-" + digest[:16]

    @staticmethod
    def _fee(amount: int) -> int:
        return amount * FEE_BPS // 10_000

    def _task(self, task_id: str) -> dict:
        task = self.tasks.get(str(task_id))
        if task is None:
            raise RuntimeError(f"task {task_id} not found")
        return task

    # -- tool surface -----------------------------------------------------
    def call_tool(self, name: str, arguments: dict) -> dict:
        self.calls.append((name, dict(arguments)))
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            raise RuntimeError(f"unknown tool {name}")
        return handler(arguments)

    def _tool_sic_config(self, _args: dict) -> dict:
        return {
            "chainId": 31337,
            "feeBps": FEE_BPS,
            "maxTaskAmount": "100000000",
            "maxTotalEscrowed": "1000000000",
            "totalEscrowed": str(self.escrow_locked),
            "symbol": "USDC",
            "decimals": 6,
            "writesEnabled": True,
            "audited": False,
            "mock": True,
        }

    def _tool_sic_quote(self, args: dict) -> dict:
        amount = int(args["amount"])
        fee = self._fee(amount)
        return {
            "amount": str(amount),
            "feeBps": FEE_BPS,
            "fee": str(fee),
            "workerNet": str(amount - fee),
            "mock": True,
        }

    def _tool_sic_list_tasks(self, _args: dict) -> dict:
        return {
            "result": [
                {
                    "id": task["id"],
                    "status": task["status"],
                    "amount": str(task["amount"]),
                    "poster": task["poster"],
                    "worker": task["worker"],
                }
                for task in self.tasks.values()
            ],
            "mock": True,
        }

    def _tool_sic_read_task(self, args: dict) -> dict:
        task = self._task(args["taskId"])
        return {
            "id": task["id"],
            "status": task["status"],
            "amount": str(task["amount"]),
            "poster": task["poster"],
            "worker": task["worker"],
            "mock": True,
        }

    def _tool_sic_post_task(self, args: dict) -> dict:
        amount = int(args["amount"])
        if self.balances["poster"] < amount:
            raise RuntimeError("Insufficient USDC balance.")
        self.balances["poster"] -= amount
        self.escrow_locked += amount
        task_id = str(self._next_task_id)
        self._next_task_id += 1
        worker = args.get("worker")
        self.tasks[task_id] = {
            "id": task_id,
            "status": "Assigned" if worker else "Open",
            "amount": amount,
            "poster": "poster",
            "worker": worker,
            "spec": args.get("spec", ""),
            "result": None,
        }
        return {
            "dryRun": False,
            "taskId": task_id,
            "tx": self._tx(),
            "amount": str(amount),
            "mock": True,
        }

    def _tool_sic_claim(self, args: dict) -> dict:
        task = self._task(args["taskId"])
        if task["status"] != "Open":
            raise RuntimeError(f"task is {task['status']}, not Open")
        task["status"] = "Claimed"
        task["worker"] = "worker"
        return {"dryRun": False, "tx": self._tx(), "status": "Claimed", "mock": True}

    def _tool_sic_submit(self, args: dict) -> dict:
        task = self._task(args["taskId"])
        if task["status"] not in ("Claimed", "Assigned"):
            raise RuntimeError(f"task is {task['status']}, cannot submit")
        task["status"] = "Submitted"
        task["result"] = args.get("result", "")
        return {"dryRun": False, "tx": self._tx(), "status": "Submitted", "mock": True}

    def _tool_sic_accept(self, args: dict) -> dict:
        task = self._task(args["taskId"])
        if task["status"] != "Submitted":
            raise RuntimeError(f"task is {task['status']}, not Submitted")
        amount = task["amount"]
        fee = self._fee(amount)
        self.escrow_locked -= amount
        self.balances["worker"] += amount - fee
        self.balances["treasury"] += fee
        task["status"] = "Paid"
        return {
            "dryRun": False,
            "tx": self._tx(),
            "status": "Paid",
            "amount": str(amount),
            "fee": str(fee),
            "workerNet": str(amount - fee),
            "mock": True,
        }

    def _tool_sic_refund(self, args: dict) -> dict:
        task = self._task(args["taskId"])
        if task["status"] not in ("Open", "Assigned"):
            raise RuntimeError(f"task is {task['status']}, cannot refund")
        self.escrow_locked -= task["amount"]
        self.balances["poster"] += task["amount"]
        task["status"] = "Refunded"
        return {"dryRun": False, "tx": self._tx(), "status": "Refunded", "mock": True}
