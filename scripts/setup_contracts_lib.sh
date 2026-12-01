#!/usr/bin/env bash
# Install the pinned Solidity libraries into contracts/lib (gitignored, not submodules), so a
# fresh clone of results-v3 builds without manual steps.
#
#     bash scripts/setup_contracts_lib.sh            # install, then forge build
#     bash scripts/setup_contracts_lib.sh --verify   # also compare the build with the deployed
#                                                  # v3 contract (read-only RPC, see verify_build.py)
#     bash scripts/setup_contracts_lib.sh --lib DIR  # install somewhere else (e.g. a test copy)
#
# Pinned by TAG and by the tag's COMMIT; the clone is refused if the tag ever moves.
#   forge-std              v1.16.2  bf647bd6046f2f7da30d0c2bf435e5c76a780c1b
#   openzeppelin-contracts v5.7.0   cab19933c33c2ad1d4c7a84864a3601dddfd16f3
#
# Note (2026-12-01): the copies installed at M0 (2026-08-30) report these versions in
# package.json but are later branch snapshots, not the tags (docs/ai_errors.md #30). The
# PaymentChannel runtime bytecode is identical either way (checked: docs/measurements.md,
# "F7"), because none of the differing files is imported by the contracts.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LIB="$ROOT/contracts/lib"
VERIFY=0
while [ $# -gt 0 ]; do
  case "$1" in
    --verify) VERIFY=1 ;;
    --lib) LIB="$2"; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
  shift
done

fetch() {  # name url tag commit
  local name="$1" url="$2" tag="$3" commit="$4" dir="$LIB/$1"
  if [ -e "$dir" ]; then
    if [ -f "$dir/.pinned" ] && [ "$(cat "$dir/.pinned")" = "$tag $commit" ]; then
      echo "  $name: already $tag ($commit)"
      return
    fi
    echo "  $name: $dir exists and is not the pinned $tag; move it away first (not overwritten)" >&2
    exit 1
  fi
  git -c advice.detachedHead=false clone --quiet --depth 1 --branch "$tag" "$url" "$dir"
  local got
  got="$(git -C "$dir" rev-parse HEAD)"
  if [ "$got" != "$commit" ]; then
    echo "  $name: tag $tag is now $got, expected $commit; refusing" >&2
    rm -rf "$dir"
    exit 1
  fi
  rm -rf "$dir/.git"
  echo "$tag $commit" > "$dir/.pinned"
  echo "  $name: $tag ($commit)"
}

mkdir -p "$LIB"
fetch forge-std https://github.com/foundry-rs/forge-std v1.16.2 bf647bd6046f2f7da30d0c2bf435e5c76a780c1b
fetch openzeppelin-contracts https://github.com/OpenZeppelin/openzeppelin-contracts v5.7.0 \
  cab19933c33c2ad1d4c7a84864a3601dddfd16f3

(cd "$(dirname "$LIB")" && forge build)

if [ "$VERIFY" = 1 ]; then
  PY="$ROOT/venv/bin/python"; [ -x "$PY" ] || PY="$ROOT/venv/Scripts/python.exe"; [ -x "$PY" ] || PY=python3
  "$PY" "$ROOT/scripts/verify_build.py" --artifact "$(dirname "$LIB")/out/PaymentChannel.sol/PaymentChannel.json"
fi
