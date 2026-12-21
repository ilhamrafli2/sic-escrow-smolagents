#!/usr/bin/env python3
"""Live read-only smoke: real sic-escrow-mcp over stdio, Base mainnet board.
No key, no writes: config + quote + list only."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
os.environ.pop("SIC_PRIVATE_KEY", None)
os.environ["SIC_MAINNET"] = "true"
os.environ["SIC_MCP_ALLOW_WRITES"] = "false"
os.environ.setdefault("SIC_RPC_URL", "https://mainnet.base.org")
os.environ.setdefault("SIC_ESCROW_ADDRESS", "0x6a156bb17046cb941b79ac7691b242163f98a472")
os.environ.setdefault("SIC_USDC_ADDRESS", "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913")
os.environ.setdefault("SIC_CHAIN_ID", "8453")
from sic_smolagents.client import SicMcpClient
c = SicMcpClient()
try:
    print("config:", json.dumps(c.sic_config()))
    print("quote 1 USDC:", json.dumps(c.sic_quote(amount="1000000")))
    tasks = c.sic_list_tasks()
    print("list_tasks:", json.dumps(tasks)[:2000])
    print("LIVE READ-ONLY SMOKE OK (no key, no writes)")
finally:
    c.close() if hasattr(c, "close") else None
