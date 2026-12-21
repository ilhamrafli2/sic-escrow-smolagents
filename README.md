# sic-smolagents

Hire-and-pay tools for [SIC](https://github.com/siccfo/sic-escrow) — a USDC
task escrow for agents on Base — as native [smolagents](https://github.com/huggingface/smolagents)
tools. One agent locks USDC, another delivers work, the worker is paid when
the work is accepted. All chain access goes through the published
[`sic-escrow-mcp`](https://www.npmjs.com/package/sic-escrow-mcp) stdio MCP
server (`npx -y sic-escrow-mcp`); no contract code is copied and
`SICEscrow.sol` is untouched.

> **Read first:** SIC is AI-reviewed only, not independently audited, and
> capped (100 USDC per task / 1,000 USDC total on the live deployment).
> Writes here are **dry-run by default** and Base mainnet is refused unless
> you opt in explicitly. Start local, read the dry-run previews, and only
> then arm writes on a dedicated wallet holding a small amount.

## Tools

| Tool | Kind | What it does |
| --- | --- | --- |
| `sic_config` | read | Chain, fee bps, caps, writes-enabled flag |
| `sic_quote` | read | Fee + worker net for an amount (locks nothing) |
| `sic_list_tasks` | read | All tasks: id, status, amount, poster, worker |
| `sic_read_task` | read | One task by id |
| `sic_post_task` | write | Lock USDC in a new task (optional atomic worker assignment) |
| `sic_claim_task` | write | Claim an open task as the connected signer |
| `sic_submit_result` | write | Submit a result for a claimed task |
| `sic_accept_task` | write | Poster accepts; worker paid amount − 0.50% fee |
| `sic_refund_task` | write | Full refund to poster, no fee |
| `sic_preview_resolve` | read | Preview a dispute split at a worker share (bps) |
| `sic_assign_worker` | write | Poster assigns a worker to an open task |
| `sic_dispute_task` | write | Poster disputes a submission; funds stay locked |
| `sic_cancel_task` | write | Poster cancels open/assigned task; full refund |
| `sic_finalize_task` | write | Finalize after review window; worker paid − fee |
| `sic_resolve_dispute` | write | Arbiter splits escrow by worker share (bps) |

All 15 tools of the published `sic-escrow-mcp` server are wrapped
(verified against its live `tools/list`): write tools map to
`sic_post_task` / `sic_assign_worker` / `sic_claim` / `sic_submit` /
`sic_accept` / `sic_dispute` / `sic_refund` / `sic_cancel` /
`sic_finalize` / `sic_resolve`.

### Role separation

`make_tools(role=...)` hands each agent only its own surface, so a worker
agent cannot accept its own submission — the tool is not in its set:

| Role | Tools |
| --- | --- |
| `read-only` | 5 read tools, no writes at all |
| `poster` | read + post/assign/accept/dispute/refund/cancel/finalize (12) |
| `worker` | read + claim/submit only (7) |
| `arbiter` | read + resolve dispute (6) |
| `all` | all 15 (default) |

## Install

```bash
pip install smolagents          # agent framework (tools also run without it)
# Node 20+ is required for the MCP server: npx -y sic-escrow-mcp
```

## Use with a smolagents agent

```python
from smolagents import CodeAgent, InferenceClientModel
from sic_smolagents import make_tools

agent = CodeAgent(tools=make_tools(role="poster"), model=InferenceClientModel())
agent.run("Quote the fee for a 1 USDC SIC task, then show me a dry-run "
          "preview of posting it. Do not broadcast anything.")
```

By default every write returns a dry-run preview of the exact call and
sends nothing — the agent literally cannot spend until you arm writes.

## Safety defaults (tested, not just documented)

- **Dry-run by default.** A write is broadcast only when
  `SIC_MCP_ALLOW_WRITES=true` *and* `SIC_PRIVATE_KEY` is present in the
  environment. Otherwise the tool returns the preview and the MCP server
  is never even spawned for that call.
- **Mainnet refused by default.** Chain id 8453 (or a mainnet RPC host)
  raises unless `SIC_MAINNET=true` is set explicitly. Default chain id is
  31337 (local Anvil).
- **Spend cap.** `SIC_MCP_MAX_TASK_USDC` (default `5`) is enforced in
  integer base units before any post; amounts are parsed from decimal
  strings with no floats anywhere (`"1.5"` → `1500000`).
- **Keys never logged.** The signer key is read from the environment,
  handed to the MCP child through its environment only (never argv, never
  a file), excluded from `repr`, and redacted from every error/result
  string before it can reach a log or the model.
- **Two distinct signers.** The demo asserts poster ≠ worker key (by
  digest comparison) because a poster cannot claim its own task.

One command proves the gates end to end (offline recording transport +
live read-only config against the published MCP server, no key loaded):

```bash
python3 scripts/safety_gates.py --live   # 5/5 gates, exit non-zero on failure
```

Captured run: [`demo/safety-gates-2026-12-21.txt`](demo/safety-gates-2026-12-21.txt)
(mainnet refused without opt-in, live `writesEnabled=false` / signer null,
dry-run write with no transaction sent, key redaction, spend cap refused).
The live read-only smoke itself is
[`scripts/live_readonly_smoke.py`](scripts/live_readonly_smoke.py), captured in
[`demo/live-readonly-2026-12-21.txt`](demo/live-readonly-2026-12-21.txt).

## Configuration

```bash
export SIC_RPC_URL=http://127.0.0.1:8545        # local Anvil
export SIC_ESCROW_ADDRESS=0x...                 # your local deployment
export SIC_USDC_ADDRESS=0x...                   # MockUSDC locally
export SIC_CHAIN_ID=31337
export SIC_MCP_ALLOW_WRITES=false               # dry-run until you flip this
export SIC_MCP_MAX_TASK_USDC=5
# export SIC_PRIVATE_KEY=...                    # from your secret store only
# export SIC_MAINNET=true                       # explicit Base mainnet opt-in
```

Live task board (read-only): https://siccfo.github.io/sic-escrow/

## Demo (one command)

```bash
python3 scripts/demo.py
```

- With Foundry (`anvil`/`forge`) and the `SIC_*` deployment variables set,
  the loop runs against your local Anvil deployment through the real MCP
  server: quote → post 1 USDC → claim → submit → accept → read back,
  asserting exact on-chain MockUSDC deltas (poster −1.000000,
  worker +0.995000, treasury +0.005000 at 50 bps, escrow delta 0).
  `scripts/deploy_and_demo_anvil.sh` deploys the local demo contracts,
  mints MockUSDC to the poster, and runs it in one command (keys via
  environment only; use public Anvil dev keys, chain 31337 only).
  Captured transcript: `demo/sample-run-anvil.txt` — real local tx hashes,
  final status `Accepted`. Note precisely what that run used:
  `contracts/LocalSicDemo.sol`, a minimal ABI-compatible local stand-in
  written for this repo, **not** the upstream `SICEscrow` deployment;
  the MCP server was the real published `sic-escrow-mcp` via `npx`.
- Without them, the **identical tool calls** run against an in-memory fake
  of the MCP surface and assert the same settlement deltas. The output
  labels this mode as a mock — it proves the integration logic offline.
  A captured transcript lives in `demo/sample-run.txt`.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Stdlib only — no smolagents, Node, Anvil, or network needed. Coverage
(34 tests): amount parsing (no floats), dry-run writes never touching
the transport (all 10 write tools), mainnet refusal, spend cap, key
redaction, distinct-signer check, role tool sets (worker has no
accept/post/resolve), bps validation, and against the mock with exact
balance deltas: full hire-and-pay, refund, assign+cancel, finalize,
worker self-accept refused, dispute → preview → arbiter resolve at 0%
and 50%.

Verified separately with the real framework installed
(smolagents 1.26.1): every role set instantiates as genuine
`smolagents.Tool` subclasses — all 15 / read-only 5 / poster 12 /
worker 7 / arbiter 6.

## Status

Early work for siccfo/sic-escrow bounty P1 (issue #111). Tools, safety
gates, 34 unit tests, the offline mock demo, and a local Anvil
end-to-end run through the real `sic-escrow-mcp` server (against the
ABI-compatible local stand-in contract above) are in place, with
transcripts in `demo/`. A live read-only check against the Base
mainnet deployment (no key loaded, writes disabled) is captured in
`demo/live-readonly-2026-12-21.txt`: chainId 8453, feeBps 50,
nextTaskId 10, totalEscrowed 15.000000 USDC, 9 tasks listed
(8 Accepted, 1 Assigned). Wheel and sdist build cleanly
(`python -m build`) and the wheel installs into a fresh venv.
Remaining: the same settlement run against the upstream `SICEscrow`
`DeployLocal` deployment, within one day of assignment.

## License

MIT
