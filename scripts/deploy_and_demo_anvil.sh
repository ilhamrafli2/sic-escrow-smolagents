#!/usr/bin/env bash
# Local Anvil end-to-end: deploy contracts/LocalSicDemo.sol (minimal
# ABI-compatible stand-in, NOT upstream SICEscrow), mint MockUSDC to the
# poster, then run scripts/demo.py against the real sic-escrow-mcp server.
#
# Prereqs: anvil/forge/cast on PATH, Node 20+ (npx sic-escrow-mcp).
# Keys are read from the environment only and are never written to disk.
# Use ONLY public Anvil dev keys against a local chain (31337):
#   SIC_DEPLOYER_KEY SIC_POSTER_KEY SIC_WORKER_KEY
#   SIC_POSTER_ADDRESS SIC_WORKER_ADDRESS SIC_TREASURY_ADDRESS SIC_ARBITER_ADDRESS
# Optional: SIC_RPC_URL (default http://127.0.0.1:8545; anvil must already
# be running there), POSTER_MINT (default 10000000000 = 10,000 USDC).
set -euo pipefail
cd "$(dirname "$0")/.."

RPC="${SIC_RPC_URL:-http://127.0.0.1:8545}"
for v in SIC_DEPLOYER_KEY SIC_POSTER_KEY SIC_WORKER_KEY SIC_POSTER_ADDRESS \
         SIC_WORKER_ADDRESS SIC_TREASURY_ADDRESS SIC_ARBITER_ADDRESS; do
  [ -n "${!v:-}" ] || { echo "missing env: $v" >&2; exit 1; }
done
CHAIN_ID="$(cast chain-id --rpc-url "$RPC")"
[ "$CHAIN_ID" = "31337" ] || { echo "refusing chain $CHAIN_ID (local Anvil 31337 only)" >&2; exit 1; }

deploy() { # contract-path:Name [constructor-args...]
  forge create "$1" --rpc-url "$RPC" --private-key "$SIC_DEPLOYER_KEY" \
    --broadcast "${@:2}" 2>/dev/null | awk '/Deployed to:/ {print $3}'
}

USDC="$(deploy contracts/LocalSicDemo.sol:LocalMockUSDC)"
ESCROW="$(deploy contracts/LocalSicDemo.sol:LocalSicEscrow \
  --constructor-args "$USDC" "$SIC_TREASURY_ADDRESS" "$SIC_ARBITER_ADDRESS" 50 259200 false)"
echo "MockUSDC deployed: $USDC"
echo "LocalSicEscrow deployed: $ESCROW"
cast send "$USDC" "mint(address,uint256)" "$SIC_POSTER_ADDRESS" \
  "${POSTER_MINT:-10000000000}" --rpc-url "$RPC" \
  --private-key "$SIC_DEPLOYER_KEY" >/dev/null
echo "Minted ${POSTER_MINT:-10000000000} base units to poster $SIC_POSTER_ADDRESS"

SIC_RPC_URL="$RPC" SIC_ESCROW_ADDRESS="$ESCROW" SIC_USDC_ADDRESS="$USDC" \
SIC_CHAIN_ID=31337 python3 scripts/demo.py
