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

    def __init__(self, poster_balance: int = 10_000_000, actor: str | None = None):
        self.balances = {"poster": poster_balance, "worker": 0, "treasury": 0}
        self.tasks: dict[str, dict] = {}
        self.calls: list[tuple[str, dict]] = []
        self._state = {"escrow": 0, "next_task_id": 1, "tx_counter": 0}
        # actor=None: permissive legacy mode (one client plays every role,
        # as in the offline demo). Set an actor to enforce role separation:
        # a worker view cannot accept its own submission, etc.
        self.actor = actor

    @property
    def escrow_locked(self) -> int:
        return self._state["escrow"]

    @escrow_locked.setter
    def escrow_locked(self, value: int) -> None:
        self._state["escrow"] = value

    def as_actor(self, actor: str) -> "MockSicTransport":
        """A view of the same mock chain acting as poster/worker/arbiter."""
        view = object.__new__(MockSicTransport)
        view.balances = self.balances
        view.tasks = self.tasks
        view.calls = self.calls
        view._state = self._state
        view.actor = actor
        return view

    def _require_actor(self, *allowed: str) -> None:
        if self.actor is not None and self.actor not in allowed:
            raise RuntimeError(
                f"Not{'/'.join(a.capitalize() for a in allowed)}: "
                f"actor {self.actor!r} cannot perform this action"
            )

    # -- helpers ----------------------------------------------------------
    def _tx(self) -> str:
        self._state["tx_counter"] += 1
        digest = hashlib.sha256(f"mock-tx-{self._state['tx_counter']}".encode()).hexdigest()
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
        self._require_actor("poster")
        amount = int(args["amount"])
        if self.balances["poster"] < amount:
            raise RuntimeError("Insufficient USDC balance.")
        self.balances["poster"] -= amount
        self.escrow_locked += amount
        task_id = str(self._state["next_task_id"])
        self._state["next_task_id"] += 1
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
        self._require_actor("worker")
        task = self._task(args["taskId"])
        if task["status"] != "Open":
            raise RuntimeError(f"task is {task['status']}, not Open")
        task["status"] = "Claimed"
        task["worker"] = "worker"
        return {"dryRun": False, "tx": self._tx(), "status": "Claimed", "mock": True}

    def _tool_sic_submit(self, args: dict) -> dict:
        self._require_actor("worker")
        task = self._task(args["taskId"])
        if task["status"] not in ("Claimed", "Assigned"):
            raise RuntimeError(f"task is {task['status']}, cannot submit")
        task["status"] = "Submitted"
        task["result"] = args.get("result", "")
        return {"dryRun": False, "tx": self._tx(), "status": "Submitted", "mock": True}

    def _tool_sic_accept(self, args: dict) -> dict:
        self._require_actor("poster")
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
        self._require_actor("poster")
        task = self._task(args["taskId"])
        if task["status"] not in ("Open", "Assigned"):
            raise RuntimeError(f"task is {task['status']}, cannot refund")
        self.escrow_locked -= task["amount"]
        self.balances["poster"] += task["amount"]
        task["status"] = "Refunded"
        return {"dryRun": False, "tx": self._tx(), "status": "Refunded", "mock": True}

    # -- recovery / lifecycle surface -------------------------------------
    def _payout(self, task: dict, status: str) -> dict:
        amount = task["amount"]
        fee = self._fee(amount)
        self.escrow_locked -= amount
        self.balances["worker"] += amount - fee
        self.balances["treasury"] += fee
        task["status"] = status
        return {
            "dryRun": False,
            "tx": self._tx(),
            "status": status,
            "amount": str(amount),
            "fee": str(fee),
            "workerNet": str(amount - fee),
            "mock": True,
        }

    def _tool_sic_assign_worker(self, args: dict) -> dict:
        self._require_actor("poster")
        task = self._task(args["taskId"])
        if task["status"] != "Open":
            raise RuntimeError(f"task is {task['status']}, not Open")
        task["status"] = "Assigned"
        task["worker"] = args["worker"]
        return {"dryRun": False, "tx": self._tx(), "status": "Assigned",
                "worker": args["worker"], "mock": True}

    def _tool_sic_cancel(self, args: dict) -> dict:
        self._require_actor("poster")
        task = self._task(args["taskId"])
        if task["status"] not in ("Open", "Assigned"):
            raise RuntimeError(f"task is {task['status']}, cannot cancel")
        self.escrow_locked -= task["amount"]
        self.balances["poster"] += task["amount"]
        task["status"] = "Cancelled"
        return {"dryRun": False, "tx": self._tx(), "status": "Cancelled",
                "mock": True}

    def _tool_sic_finalize(self, args: dict) -> dict:
        self._require_actor("poster", "worker")
        task = self._task(args["taskId"])
        if task["status"] != "Submitted":
            raise RuntimeError(f"task is {task['status']}, not Submitted")
        return self._payout(task, "Paid")

    def _tool_sic_dispute(self, args: dict) -> dict:
        self._require_actor("poster")
        task = self._task(args["taskId"])
        if task["status"] != "Submitted":
            raise RuntimeError(f"task is {task['status']}, not Submitted")
        task["status"] = "Disputed"
        task["dispute_reason"] = args.get("reason", "")
        return {"dryRun": False, "tx": self._tx(), "status": "Disputed",
                "mock": True}

    def _resolve_split(self, amount: int, bps: int) -> dict:
        gross_worker = amount * bps // 10_000
        fee = self._fee(gross_worker)
        return {
            "workerShareBps": bps,
            "workerGross": str(gross_worker),
            "fee": str(fee),
            "workerNet": str(gross_worker - fee),
            "posterRefund": str(amount - gross_worker),
        }

    def _tool_sic_preview_resolve(self, args: dict) -> dict:
        task = self._task(args["taskId"])
        return {
            "taskId": task["id"],
            "status": task["status"],
            "amount": str(task["amount"]),
            **self._resolve_split(task["amount"], int(args["workerBps"])),
            "mock": True,
        }

    def _tool_sic_resolve(self, args: dict) -> dict:
        self._require_actor("arbiter")
        task = self._task(args["taskId"])
        if task["status"] != "Disputed":
            raise RuntimeError(f"task is {task['status']}, not Disputed")
        split = self._resolve_split(task["amount"], int(args["workerShareBps"]))
        self.escrow_locked -= task["amount"]
        self.balances["worker"] += int(split["workerNet"])
        self.balances["treasury"] += int(split["fee"])
        self.balances["poster"] += int(split["posterRefund"])
        task["status"] = "Resolved"
        return {"dryRun": False, "tx": self._tx(), "status": "Resolved",
                **split, "mock": True}
