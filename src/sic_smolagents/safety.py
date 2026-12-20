"""Safety gates for the SIC smolagents integration.

Everything here is pure Python / stdlib so the gates can be unit-tested
without smolagents, Node, Anvil, or a network connection.

Rules enforced before any MCP subprocess is spawned:
- Dry-run by default: write tools return a preview and send nothing unless
  SIC_MCP_ALLOW_WRITES=true *and* a signer key is present in the environment.
- Base mainnet (chain id 8453, or a mainnet RPC host) is refused unless
  SIC_MAINNET=true is set explicitly.
- Per-task spend cap (SIC_MCP_MAX_TASK_USDC, default 5 USDC) enforced in
  integer base units. No float USDC anywhere.
- Private keys are read from the environment only, passed to the MCP child
  process through its environment, and redacted from every string that
  could be logged or returned to the model.
"""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field

BASE_MAINNET_CHAIN_ID = 8453
USDC_DECIMALS = 6
DEFAULT_MAX_TASK_USDC = "5"

_ADDRESS_RE = re.compile(r"^0x[a-fA-F0-9]{40}$")
_DECIMAL_RE = re.compile(r"^\d+(\.\d+)?$")
_MAINNET_RPC_HINTS = ("mainnet.base.org", "base-mainnet", "8453")


class SafetyError(ValueError):
    """Raised when a call would violate a safety gate."""


def env_flag(env: dict, name: str) -> bool:
    return env.get(name, "").strip().lower() in ("1", "true", "yes")


def parse_usdc_to_base_units(value: str, decimals: int = USDC_DECIMALS) -> int:
    """Decimal USDC string -> integer base units. No floats, ever."""
    if not isinstance(value, str) or not _DECIMAL_RE.match(value.strip()):
        raise SafetyError(
            f'amountUsdc must be a decimal string such as "1" or "1.5", got {value!r}'
        )
    whole, _, fraction = value.strip().partition(".")
    if len(fraction) > decimals:
        raise SafetyError(
            f"amountUsdc has more than {decimals} decimal places; "
            "USDC base units stop there."
        )
    return int(whole) * 10**decimals + int(fraction.ljust(decimals, "0") or "0")


def format_base_units(amount: int, decimals: int = USDC_DECIMALS) -> str:
    sign = "-" if amount < 0 else ""
    amount = abs(amount)
    whole, fraction = divmod(amount, 10**decimals)
    return f"{sign}{whole}.{fraction:0{decimals}d}"


def parse_amount_base_units(amount: str | None, amount_usdc: str | None) -> int:
    if amount and amount_usdc:
        raise SafetyError("Pass amount or amountUsdc, not both.")
    if amount_usdc:
        parsed = parse_usdc_to_base_units(amount_usdc)
    elif amount:
        if not re.fullmatch(r"[1-9]\d*", str(amount).strip()):
            raise SafetyError("amount must be a positive integer in base units.")
        parsed = int(amount)
    else:
        raise SafetyError("A task amount is required (amount or amountUsdc).")
    if parsed <= 0:
        raise SafetyError("Task amount must be greater than zero.")
    return parsed


def parse_task_id(value) -> str:
    text = str(value).strip()
    if not re.fullmatch(r"[1-9]\d*", text):
        raise SafetyError("taskId must be a positive integer.")
    return text


def validate_worker_address(value: str) -> str:
    if not isinstance(value, str) or not _ADDRESS_RE.match(value.strip()):
        raise SafetyError("worker must be a 0x-prefixed 20-byte address.")
    return value.strip()


def require_text(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SafetyError(f"{field_name} is required and must be non-empty text.")
    return value


@dataclass
class SicConfig:
    rpc_url: str = ""
    escrow_address: str = ""
    usdc_address: str = ""
    chain_id: int = 31337  # local Anvil by default; never mainnet by default
    mainnet_opt_in: bool = False
    allow_writes: bool = False
    max_task_base_units: int = field(
        default_factory=lambda: parse_usdc_to_base_units(DEFAULT_MAX_TASK_USDC)
    )
    # Held only to hand to the MCP child via its environment. Never logged,
    # never returned to the model, excluded from repr.
    private_key: str = field(default="", repr=False)

    @classmethod
    def from_env(cls, env: dict | None = None) -> "SicConfig":
        env = dict(os.environ if env is None else env)
        chain_raw = env.get("SIC_CHAIN_ID", "31337").strip()
        if not chain_raw.isdigit():
            raise SafetyError("SIC_CHAIN_ID must be an integer.")
        return cls(
            rpc_url=env.get("SIC_RPC_URL", "").strip(),
            escrow_address=env.get("SIC_ESCROW_ADDRESS", "").strip(),
            usdc_address=env.get("SIC_USDC_ADDRESS", "").strip(),
            chain_id=int(chain_raw),
            mainnet_opt_in=env_flag(env, "SIC_MAINNET"),
            allow_writes=env_flag(env, "SIC_MCP_ALLOW_WRITES"),
            max_task_base_units=parse_usdc_to_base_units(
                env.get("SIC_MCP_MAX_TASK_USDC", DEFAULT_MAX_TASK_USDC).strip()
                or DEFAULT_MAX_TASK_USDC
            ),
            private_key=env.get("SIC_PRIVATE_KEY", "").strip(),
        )

    @property
    def looks_like_mainnet(self) -> bool:
        if self.chain_id == BASE_MAINNET_CHAIN_ID:
            return True
        rpc = self.rpc_url.lower()
        return any(hint in rpc for hint in _MAINNET_RPC_HINTS)

    def assert_network_allowed(self) -> None:
        if self.looks_like_mainnet and not self.mainnet_opt_in:
            raise SafetyError(
                "Refusing Base mainnet: set SIC_MAINNET=true explicitly to opt in. "
                "Default configuration targets a local chain only."
            )

    def assert_amount_within_cap(self, amount_base_units: int) -> None:
        if amount_base_units > self.max_task_base_units:
            raise SafetyError(
                f"Refusing task of {format_base_units(amount_base_units)} USDC "
                f"({amount_base_units} base units). SIC_MCP_MAX_TASK_USDC cap is "
                f"{format_base_units(self.max_task_base_units)} USDC "
                f"({self.max_task_base_units} base units)."
            )

    @property
    def writes_armed(self) -> bool:
        """True only when a write may actually be broadcast."""
        return self.allow_writes and bool(self.private_key)

    def child_env(self) -> dict:
        """Environment for the sic-escrow-mcp child process.

        The key travels only through the environment (never argv, never a
        file). SIC_MCP_ALLOW_WRITES is forced to match our own gate so the
        server can never broadcast when this layer decided dry-run.
        """
        env = {
            "SIC_RPC_URL": self.rpc_url,
            "SIC_ESCROW_ADDRESS": self.escrow_address,
            "SIC_USDC_ADDRESS": self.usdc_address,
            "SIC_MCP_ALLOW_WRITES": "true" if self.writes_armed else "false",
            "SIC_MCP_MAX_TASK_USDC": format_base_units(self.max_task_base_units),
        }
        if self.mainnet_opt_in:
            env["SIC_MAINNET"] = "true"
        if self.private_key:
            env["SIC_PRIVATE_KEY"] = self.private_key
        return env

    def redact(self, text: str) -> str:
        return redact_secrets(text, [self.private_key])


def redact_secrets(text: str, secrets) -> str:
    out = str(text)
    for secret in secrets:
        if not secret or len(secret) < 8:
            continue
        bare = secret[2:] if secret.lower().startswith("0x") else secret
        out = re.sub(r"(?:0x)?" + re.escape(bare), "[redacted]", out, flags=re.I)
    return out


def assert_distinct_keys(poster_key: str, worker_key: str) -> None:
    """Poster and worker must be different signers (poster cannot self-claim).

    Compares SHA-256 digests so key material is never printed or stored.
    """
    if not poster_key or not worker_key:
        raise SafetyError("Both poster and worker keys are required for the demo.")
    digest = lambda k: hashlib.sha256(k.strip().lower().encode()).hexdigest()  # noqa: E731
    if digest(poster_key) == digest(worker_key):
        raise SafetyError(
            "Poster and worker keys are identical; a poster cannot claim its own task."
        )
