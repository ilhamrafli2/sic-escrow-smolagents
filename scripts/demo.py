#!/usr/bin/env python3
"""One-command SIC hire-and-pay demo through the smolagents tools.

    python3 scripts/demo.py

Two modes:
- Anvil mode: if `anvil`/`forge` are on PATH *and* SIC_RPC_URL,
  SIC_ESCROW_ADDRESS, SIC_USDC_ADDRESS, SIC_POSTER_KEY, SIC_WORKER_KEY are
  set, the loop runs against that local deployment through the real
  sic-escrow-mcp stdio server (writes armed for the local chain only).
- Mock mode (default when the above is missing): the identical tool calls
  run against an in-memory fake of the MCP surface and assert the exact
  settlement deltas. This proves the integration logic offline; it is NOT
  an on-chain run and the output says so.
"""
from __future__ import annotations

import os
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from sic_smolagents import MockSicTransport, SicConfig, SicMcpClient, make_tools  # noqa: E402
from sic_smolagents.safety import assert_distinct_keys, format_base_units  # noqa: E402

TASK_USDC = "1"
EXPECTED = {"poster": -1_000_000, "worker": 995_000, "treasury": 5_000}  # 50 bps fee


def anvil_ready() -> tuple[bool, list[str]]:
    missing = []
    if not shutil.which("anvil"):
        missing.append("anvil binary")
    if not shutil.which("forge"):
        missing.append("forge binary")
    for name in (
        "SIC_RPC_URL",
        "SIC_ESCROW_ADDRESS",
        "SIC_USDC_ADDRESS",
        "SIC_POSTER_KEY",
        "SIC_WORKER_KEY",
        "SIC_POSTER_ADDRESS",
        "SIC_WORKER_ADDRESS",
        "SIC_TREASURY_ADDRESS",
    ):
        if not os.environ.get(name):
            missing.append(name)
    return (not missing), missing


def run_mock_demo() -> int:
    print("MODE: mock (in-memory MCP fake) — NOT an on-chain run.")
    ready, missing = anvil_ready()
    if not ready:
        print(f"Anvil mode unavailable, missing: {', '.join(missing)}")
    print()

    transport = MockSicTransport(poster_balance=10_000_000)
    # Writes armed against the mock only: local chain id, throwaway label
    # instead of a real key (the mock never signs anything).
    config = SicConfig(chain_id=31337, allow_writes=True, private_key="mock-only")
    client = SicMcpClient(config=config, transport=transport)
    tools = {tool.name: tool for tool in make_tools(client)}

    before = dict(transport.balances)
    print(f"balances before: { {k: format_base_units(v) for k, v in before.items()} }")

    print("\n[1] sic_quote 1 USDC")
    print(tools["sic_quote"].forward(amount_usdc=TASK_USDC))

    print("\n[2] sic_post_task (poster locks 1 USDC, open task)")
    posted = client.sic_post_task(spec="Summarize the SIC escrow flow.", amount_usdc=TASK_USDC)
    print(posted)
    task_id = posted["taskId"]

    print("\n[3] sic_claim_task (worker)")
    print(client.sic_claim_task(task_id))

    print("\n[4] sic_submit_result (worker)")
    print(client.sic_submit_result(task_id, "Done: summary delivered."))

    print("\n[5] sic_accept_task (poster pays worker minus 0.50% fee)")
    print(client.sic_accept_task(task_id))

    print("\n[6] sic_read_task")
    print(client.sic_read_task(task_id))

    after = transport.balances
    deltas = {k: after[k] - before[k] for k in before}
    print(f"\nbalances after:  { {k: format_base_units(v) for k, v in after.items()} }")
    print(f"deltas:          { {k: format_base_units(v) for k, v in deltas.items()} }")
    assert deltas == EXPECTED, f"settlement deltas wrong: {deltas} != {EXPECTED}"
    assert transport.escrow_locked == 0, "escrow still holds funds"
    print(
        "ASSERT OK: poster -1.000000, worker +0.995000, treasury +0.005000 "
        "(50 bps), escrow empty."
    )
    print("Mock demo passed. No chain was touched, no funds moved.")
    return 0


def _usdc_balance(rpc_url: str, token: str, holder: str) -> int:
    """ERC-20 balanceOf via plain JSON-RPC eth_call (stdlib only)."""
    import json as _json
    import urllib.request

    data = "0x70a08231" + holder.lower().removeprefix("0x").rjust(64, "0")
    payload = _json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "eth_call",
         "params": [{"to": token, "data": data}, "latest"]}
    ).encode()
    req = urllib.request.Request(
        rpc_url, data=payload, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        result = _json.loads(resp.read())["result"]
    return int(result, 16)


def run_anvil_demo() -> int:
    poster_key = os.environ["SIC_POSTER_KEY"]
    worker_key = os.environ["SIC_WORKER_KEY"]
    assert_distinct_keys(poster_key, worker_key)
    rpc_url = os.environ["SIC_RPC_URL"]
    usdc = os.environ["SIC_USDC_ADDRESS"]
    holders = {
        "poster": os.environ["SIC_POSTER_ADDRESS"],
        "worker": os.environ["SIC_WORKER_ADDRESS"],
        "treasury": os.environ["SIC_TREASURY_ADDRESS"],
        "escrow": os.environ["SIC_ESCROW_ADDRESS"],
    }
    base = {
        "SIC_RPC_URL": rpc_url,
        "SIC_ESCROW_ADDRESS": os.environ["SIC_ESCROW_ADDRESS"],
        "SIC_USDC_ADDRESS": usdc,
        "SIC_CHAIN_ID": os.environ.get("SIC_CHAIN_ID", "31337"),
        "SIC_MCP_ALLOW_WRITES": "true",
        "SIC_MCP_MAX_TASK_USDC": "5",
    }
    poster = SicMcpClient(config=SicConfig.from_env({**base, "SIC_PRIVATE_KEY": poster_key}))
    worker = SicMcpClient(config=SicConfig.from_env({**base, "SIC_PRIVATE_KEY": worker_key}))
    print("MODE: local Anvil (chain 31337) via real sic-escrow-mcp stdio server (npx).")
    print(f"escrow={holders['escrow']} mockUSDC={usdc}")
    print(f"poster={holders['poster']} worker={holders['worker']} treasury={holders['treasury']}")
    before = {k: _usdc_balance(rpc_url, usdc, v) for k, v in holders.items()}
    print(f"balances before: { {k: format_base_units(v) for k, v in before.items()} }")
    print("\n[1] sic_quote 1 USDC")
    print(poster.sic_quote(amount_usdc=TASK_USDC))
    print("\n[2] sic_post_task (poster locks 1 USDC, open task)")
    posted = poster.sic_post_task(spec="Summarize the SIC escrow flow.", amount_usdc=TASK_USDC)
    print(posted)
    task_id = posted["taskId"]
    print("\n[3] sic_claim_task (worker)")
    print(worker.sic_claim_task(task_id))
    print("\n[4] sic_submit_result (worker)")
    print(worker.sic_submit_result(task_id, "Done: summary delivered."))
    print("\n[5] sic_accept_task (poster pays worker minus 0.50% fee)")
    print(poster.sic_accept_task(task_id))
    print("\n[6] sic_read_task")
    final = poster.sic_read_task(task_id)
    print(final)
    after = {k: _usdc_balance(rpc_url, usdc, v) for k, v in holders.items()}
    deltas = {k: after[k] - before[k] for k in holders}
    print(f"\nbalances after:  { {k: format_base_units(v) for k, v in after.items()} }")
    print(f"deltas:          { {k: format_base_units(v) for k, v in deltas.items()} }")
    expected = {**EXPECTED, "escrow": 0}
    assert deltas == expected, f"settlement deltas wrong: {deltas} != {expected}"
    print(
        "ASSERT OK: poster -1.000000, worker +0.995000, treasury +0.005000 "
        "(50 bps), escrow delta 0.000000."
    )
    poster.close()
    worker.close()
    return 0


if __name__ == "__main__":
    ready, _ = anvil_ready()
    sys.exit(run_anvil_demo() if ready else run_mock_demo())
