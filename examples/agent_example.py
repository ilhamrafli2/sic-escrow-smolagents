"""Hand the SIC tools to a smolagents CodeAgent.

Requires: pip install smolagents, Node 20+ (for npx sic-escrow-mcp), and a
model provider. With default env the agent can read and dry-run only —
writes stay unarmed until SIC_MCP_ALLOW_WRITES=true + SIC_PRIVATE_KEY.
Not run by the test suite.
"""
from smolagents import CodeAgent, InferenceClientModel

from sic_smolagents import make_tools

agent = CodeAgent(tools=make_tools(), model=InferenceClientModel())

if __name__ == "__main__":
    agent.run(
        "Check the SIC escrow config, quote the fee for a 1 USDC task, and "
        "show a dry-run preview of posting a task that asks for a summary "
        "of the SIC escrow flow. Do not broadcast anything."
    )
