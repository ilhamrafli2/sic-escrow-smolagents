#!/usr/bin/env python3
"""One-command safety gates for sic-smolagents.

Default run is offline and deterministic: a recording fake transport proves
refused/dry-run calls never reach the MCP server. With --live it also spawns
the real published sic-escrow-mcp server read-only against Base mainnet
(explicit opt-in, no key loaded, writes disabled) and checks the live config.

Gates:
  1. Base mainnet is refused without explicit SIC_MAINNET opt-in.
  2. Writes stay disabled with no signer (live config, --live only).
  3. A write call returns a dry-run preview and sends no transaction.
  4. A signer key never appears in repr, dry-run output, or redacted text.
  5. A task above the spend cap is refused before any transport call.

Usage:
  python3 scripts/safety_gates.py           # offline gates 1,3,4,5
  python3 scripts/safety_gates.py --live    # + live read-only gate 2

Exit code 0 only when every gate run passes. No key is required, no
transaction is ever sent by this script.
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from sic_smolagents.client import SicMcpClient  # noqa: E402
from sic_smolagents.safety import SafetyError, SicConfig  # noqa: E402

# Public, well-known Anvil dev key #0. Used only to prove redaction; it
# controls nothing of value and is never handed to a transport here.
FAKE_KEY = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"

RESULTS: list[tuple[str, bool, str]] = []


def gate(name: str, ok: bool, detail: str) -> None:
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


class RecordingTransport:
    """Fails loudly if a refused/dry-run call ever reaches the transport."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def call_tool(self, name: str, arguments: dict) -> dict:
        self.calls.append(name)
        raise AssertionError(f"transport must not be touched, got {name}")

    def close(self) -> None:
        pass


def gate_mainnet_refused() -> None:
    transport = RecordingTransport()
    client = SicMcpClient(
        config=SicConfig(chain_id=8453, mainnet_opt_in=False),
        transport=transport,
    )
    try:
        client.sic_config()
    except SafetyError as exc:
        gate(
            "1 mainnet refused without opt-in",
            transport.calls == [],
            f"refused before transport: {exc}",
        )
    else:
        gate("1 mainnet refused without opt-in", False, "call was not refused")


def gate_write_dry_run() -> None:
    transport = RecordingTransport()
    client = SicMcpClient(
        config=SicConfig(chain_id=31337, allow_writes=False),
        transport=transport,
    )
    out = client.sic_post_task(spec="safety gate probe", amount_usdc="1")
    ok = (
        out.get("dryRun") is True
        and out.get("writesEnabled") is False
        and transport.calls == []
    )
    gate(
        "3 write is dry-run, no transaction sent",
        ok,
        f"dryRun={out.get('dryRun')} writesEnabled={out.get('writesEnabled')} "
        f"transportCalls={transport.calls}",
    )


def gate_key_never_leaks() -> None:
    config = SicConfig(chain_id=31337, allow_writes=False, private_key=FAKE_KEY)
    client = SicMcpClient(config=config, transport=RecordingTransport())
    out = client.sic_post_task(spec="redaction probe", amount_usdc="1")
    surfaces = {
        "repr(config)": repr(config),
        "dry-run output": json.dumps(out),
        "redacted error text": config.redact(f"boom {FAKE_KEY} boom"),
    }
    leaked = [name for name, text in surfaces.items() if FAKE_KEY[2:] in text]
    gate(
        "4 signer key never appears in output",
        leaked == [],
        f"checked {sorted(surfaces)}; leaked in: {leaked or 'none'}",
    )


def gate_cap_refused() -> None:
    transport = RecordingTransport()
    client = SicMcpClient(
        config=SicConfig(chain_id=31337),  # default cap: 5 USDC
        transport=transport,
    )
    try:
        client.sic_post_task(spec="over-cap probe", amount_usdc="5.000001")
    except SafetyError as exc:
        gate(
            "5 task above spend cap refused",
            transport.calls == [],
            f"refused before transport: {exc}",
        )
    else:
        gate("5 task above spend cap refused", False, "call was not refused")


def gate_live_readonly() -> None:
    os.environ.pop("SIC_PRIVATE_KEY", None)
    # Public Base deployment (read-only); override via environment.
    config = SicConfig(
        rpc_url=os.environ.get("SIC_RPC_URL", "https://mainnet.base.org"),
        escrow_address=os.environ.get(
            "SIC_ESCROW_ADDRESS", "0x6a156bb17046cb941b79ac7691b242163f98a472"
        ),
        usdc_address=os.environ.get(
            "SIC_USDC_ADDRESS", "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
        ),
        chain_id=8453,
        mainnet_opt_in=True,
        allow_writes=False,
    )
    client = SicMcpClient(config=config)
    try:
        live = client.sic_config()
        print("live config:", json.dumps(live, sort_keys=True))
        writes = live.get("writesEnabled")
        signer = live.get("signer")
        ok = writes is False and signer in (None, "", "null")
        gate(
            "2 live writes disabled, no signer",
            ok,
            f"writesEnabled={writes} signer={signer}",
        )
        quote = client.sic_quote(amount="1000000")
        print("live quote 1 USDC:", json.dumps(quote, sort_keys=True))
        tasks = client.sic_list_tasks()
        print("live list_tasks:", json.dumps(tasks)[:500])
    finally:
        client.close()


def main() -> int:
    gate_mainnet_refused()
    gate_write_dry_run()
    gate_key_never_leaks()
    gate_cap_refused()
    if "--live" in sys.argv[1:]:
        gate_live_readonly()
    else:
        print("SKIP  2 live writes disabled, no signer  (run with --live)")
    failed = [name for name, ok, _ in RESULTS if not ok]
    print(f"SAFETY GATES {'OK' if not failed else 'FAILED'}: "
          f"{len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
