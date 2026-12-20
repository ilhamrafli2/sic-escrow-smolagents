"""smolagents Tool wrappers around SicMcpClient.

When smolagents is installed these subclass its real `Tool` base class and
can be handed straight to a CodeAgent/ToolCallingAgent. When it is not
installed (CI, this repo's offline tests) a minimal shim with the same
attribute contract is used, so the gate logic is still exercised end to end.
"""
from __future__ import annotations

import json

from .client import SicMcpClient

try:  # pragma: no cover - exercised only where smolagents is installed
    from smolagents import Tool as _ToolBase

    SMOLAGENTS_AVAILABLE = True
except ImportError:  # offline shim with the same contract
    SMOLAGENTS_AVAILABLE = False

    class _ToolBase:  # type: ignore[no-redef]
        name = ""
        description = ""
        inputs: dict = {}
        output_type = "string"

        def forward(self, **kwargs):  # pragma: no cover
            raise NotImplementedError

        def __call__(self, **kwargs):
            return self.forward(**kwargs)


def _render(result: dict) -> str:
    return json.dumps(result, indent=2, sort_keys=True)


class _SicTool(_ToolBase):
    output_type = "string"

    def __init__(self, client: SicMcpClient):
        self.client = client
        super().__init__() if SMOLAGENTS_AVAILABLE else None


class SicConfigTool(_SicTool):
    name = "sic_config"
    description = (
        "Read SIC escrow configuration: chain, fee bps, per-task and TVL caps, "
        "whether writes are enabled. Read-only, spends nothing, reveals no key."
    )
    inputs: dict = {}

    def forward(self) -> str:
        return _render(self.client.sic_config())


class SicQuoteTool(_SicTool):
    name = "sic_quote"
    description = (
        "Quote the SIC protocol fee and worker net for a task amount. "
        "Pass amountUsdc as a decimal string like '1.5'. Locks no funds."
    )
    inputs = {
        "amount_usdc": {
            "type": "string",
            "description": "Task size in USDC as a decimal string, e.g. '1' or '0.5'.",
        }
    }

    def forward(self, amount_usdc: str) -> str:
        return _render(self.client.sic_quote(amount_usdc=amount_usdc))


class SicListTasksTool(_SicTool):
    name = "sic_list_tasks"
    description = "List SIC tasks (id, status, amount in base units, poster, worker). Read-only."
    inputs: dict = {}

    def forward(self) -> str:
        return _render(self.client.sic_list_tasks())


class SicReadTaskTool(_SicTool):
    name = "sic_read_task"
    description = "Read one SIC task by id: status, amount, poster, worker. Read-only."
    inputs = {
        "task_id": {"type": "string", "description": "Task id, a positive integer."}
    }

    def forward(self, task_id: str) -> str:
        return _render(self.client.sic_read_task(task_id))


class SicPostTaskTool(_SicTool):
    name = "sic_post_task"
    description = (
        "Post a SIC task locking USDC in escrow. DRY-RUN by default: returns a "
        "preview and sends nothing unless writes were explicitly armed in the "
        "environment. Optionally assign a worker atomically."
    )
    inputs = {
        "spec": {"type": "string", "description": "Task description text."},
        "amount_usdc": {
            "type": "string",
            "description": "Task size in USDC as a decimal string, e.g. '1'.",
        },
        "worker": {
            "type": "string",
            "description": "Optional worker address (0x...). Empty string for an open task.",
            "nullable": True,
        },
    }

    def forward(self, spec: str, amount_usdc: str, worker: str = "") -> str:
        return _render(
            self.client.sic_post_task(
                spec=spec, amount_usdc=amount_usdc, worker=worker or ""
            )
        )


class SicClaimTaskTool(_SicTool):
    name = "sic_claim_task"
    description = (
        "Claim an open SIC task as the connected signer. Dry-run unless writes "
        "are armed. A poster cannot claim its own task."
    )
    inputs = {
        "task_id": {"type": "string", "description": "Task id, a positive integer."}
    }

    def forward(self, task_id: str) -> str:
        return _render(self.client.sic_claim_task(task_id))


class SicSubmitResultTool(_SicTool):
    name = "sic_submit_result"
    description = (
        "Submit a result for a claimed SIC task. Dry-run unless writes are armed."
    )
    inputs = {
        "task_id": {"type": "string", "description": "Task id, a positive integer."},
        "result": {"type": "string", "description": "Result text (or 0x bytes32 hash)."},
    }

    def forward(self, task_id: str, result: str) -> str:
        return _render(self.client.sic_submit_result(task_id, result))


class SicAcceptTaskTool(_SicTool):
    name = "sic_accept_task"
    description = (
        "Poster accepts a submission: worker is paid amount minus the 0.50% fee. "
        "Dry-run unless writes are armed."
    )
    inputs = {
        "task_id": {"type": "string", "description": "Task id, a positive integer."}
    }

    def forward(self, task_id: str) -> str:
        return _render(self.client.sic_accept_task(task_id))


class SicRefundTaskTool(_SicTool):
    name = "sic_refund_task"
    description = (
        "Refund an open/assigned SIC task back to the poster in full (no fee). "
        "Dry-run unless writes are armed."
    )
    inputs = {
        "task_id": {"type": "string", "description": "Task id, a positive integer."}
    }

    def forward(self, task_id: str) -> str:
        return _render(self.client.sic_refund_task(task_id))


class SicPreviewResolveTool(_SicTool):
    name = "sic_preview_resolve"
    description = (
        "Preview a dispute resolution split for a task at a worker share in "
        "basis points (0-10000) without sending anything. Read-only."
    )
    inputs = {
        "task_id": {"type": "string", "description": "Task id, a positive integer."},
        "worker_bps": {
            "type": "string",
            "description": "Worker share in basis points, integer 0-10000 as a string.",
        },
    }

    def forward(self, task_id: str, worker_bps: str) -> str:
        return _render(self.client.sic_preview_resolve(task_id, worker_bps))


class SicAssignWorkerTool(_SicTool):
    name = "sic_assign_worker"
    description = (
        "Poster assigns a worker address to an open SIC task. "
        "Dry-run unless writes are armed."
    )
    inputs = {
        "task_id": {"type": "string", "description": "Task id, a positive integer."},
        "worker": {"type": "string", "description": "Worker address (0x...)."},
    }

    def forward(self, task_id: str, worker: str) -> str:
        return _render(self.client.sic_assign_worker(task_id, worker))


class SicDisputeTaskTool(_SicTool):
    name = "sic_dispute_task"
    description = (
        "Poster disputes a submitted result instead of accepting it; funds stay "
        "locked until resolution. Dry-run unless writes are armed."
    )
    inputs = {
        "task_id": {"type": "string", "description": "Task id, a positive integer."},
        "reason": {"type": "string", "description": "Why the result is disputed."},
    }

    def forward(self, task_id: str, reason: str) -> str:
        return _render(self.client.sic_dispute_task(task_id, reason))


class SicCancelTaskTool(_SicTool):
    name = "sic_cancel_task"
    description = (
        "Poster cancels an open/assigned SIC task; escrow returns in full. "
        "Dry-run unless writes are armed."
    )
    inputs = {
        "task_id": {"type": "string", "description": "Task id, a positive integer."}
    }

    def forward(self, task_id: str) -> str:
        return _render(self.client.sic_cancel_task(task_id))


class SicFinalizeTaskTool(_SicTool):
    name = "sic_finalize_task"
    description = (
        "Finalize a submitted SIC task after the review window: worker is paid "
        "amount minus the 0.50% fee. Dry-run unless writes are armed."
    )
    inputs = {
        "task_id": {"type": "string", "description": "Task id, a positive integer."}
    }

    def forward(self, task_id: str) -> str:
        return _render(self.client.sic_finalize_task(task_id))


class SicResolveDisputeTool(_SicTool):
    name = "sic_resolve_dispute"
    description = (
        "Arbiter resolves a disputed SIC task, splitting escrow by worker share "
        "in basis points (0-10000). Dry-run unless writes are armed."
    )
    inputs = {
        "task_id": {"type": "string", "description": "Task id, a positive integer."},
        "worker_share_bps": {
            "type": "string",
            "description": "Worker share in basis points, integer 0-10000 as a string.",
        },
    }

    def forward(self, task_id: str, worker_share_bps: str) -> str:
        return _render(self.client.sic_resolve_dispute(task_id, worker_share_bps))


ALL_TOOL_CLASSES = (
    SicConfigTool,
    SicQuoteTool,
    SicListTasksTool,
    SicReadTaskTool,
    SicPostTaskTool,
    SicClaimTaskTool,
    SicSubmitResultTool,
    SicAcceptTaskTool,
    SicRefundTaskTool,
    SicPreviewResolveTool,
    SicAssignWorkerTool,
    SicDisputeTaskTool,
    SicCancelTaskTool,
    SicFinalizeTaskTool,
    SicResolveDisputeTool,
)

READ_TOOL_CLASSES = (
    SicConfigTool,
    SicQuoteTool,
    SicListTasksTool,
    SicReadTaskTool,
    SicPreviewResolveTool,
)

# Role separation: a worker agent never even receives accept/post/resolve
# tools, so it cannot accept its own submission through this surface.
ROLE_TOOL_CLASSES = {
    "read-only": READ_TOOL_CLASSES,
    "poster": READ_TOOL_CLASSES
    + (
        SicPostTaskTool,
        SicAssignWorkerTool,
        SicAcceptTaskTool,
        SicDisputeTaskTool,
        SicRefundTaskTool,
        SicCancelTaskTool,
        SicFinalizeTaskTool,
    ),
    "worker": READ_TOOL_CLASSES + (SicClaimTaskTool, SicSubmitResultTool),
    "arbiter": READ_TOOL_CLASSES + (SicResolveDisputeTool,),
    "all": ALL_TOOL_CLASSES,
}


def make_tools(
    client: SicMcpClient | None = None, role: str = "all"
) -> list:
    """SIC tools bound to one client, ready for a smolagents agent.

    role: "all" (15 tools), "read-only" (5), "poster" (12), "worker" (7,
    no accept/post/resolve), or "arbiter" (6). Give each agent only the
    tools its role needs.
    """
    if role not in ROLE_TOOL_CLASSES:
        raise ValueError(
            f"unknown role {role!r}; expected one of {sorted(ROLE_TOOL_CLASSES)}"
        )
    client = client or SicMcpClient()
    return [tool_class(client) for tool_class in ROLE_TOOL_CLASSES[role]]
