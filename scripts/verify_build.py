"""Does a local build reproduce the deployed PaymentChannel? (read-only RPC)

    python scripts/verify_build.py [--artifact contracts/out/PaymentChannel.sol/PaymentChannel.json]
        [--address 0xA389ae8cDaAC40a745ABFF2E5C1fdd136eDF6ad8] [--rpc https://base-sepolia-rpc.publicnode.com]
    python scripts/verify_build.py --artifact A.json --against B.json     # two builds, no RPC

Compares runtime bytecode with (1) the EIP-712 immutables (the artifact's
`deployedBytecode.immutableReferences`) and (2) the trailing CBOR metadata masked. The metadata
hash differs between machines because forge records one remapping with the absolute build path;
the executable code does not. Exit 0 = identical after masking.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
V3_BASE_SEPOLIA = "0xA389ae8cDaAC40a745ABFF2E5C1fdd136eDF6ad8"
PUBLIC_RPC = "https://base-sepolia-rpc.publicnode.com"


def masked(code: bytes, immutables: dict) -> bytes:
    b = bytearray(code)
    for refs in immutables.values():
        for r in refs:
            b[r["start"]:r["start"] + r["length"]] = bytes(r["length"])
    meta_len = int.from_bytes(b[-2:], "big") + 2  # CBOR metadata + its 2-byte length
    return bytes(b[:-meta_len])


def load(path: Path) -> tuple[bytes, dict]:
    a = json.loads(path.read_text(encoding="utf-8"))
    d = a["deployedBytecode"]
    return bytes.fromhex(d["object"].removeprefix("0x")), d.get("immutableReferences", {})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--artifact", type=Path, default=REPO / "contracts/out/PaymentChannel.sol/PaymentChannel.json")
    ap.add_argument("--against", type=Path, help="a second artifact instead of the chain")
    ap.add_argument("--address", default=V3_BASE_SEPOLIA)
    ap.add_argument("--rpc", default=PUBLIC_RPC)
    a = ap.parse_args(argv)
    code, imm = load(a.artifact)
    if a.against:
        other, imm2 = load(a.against)
        what = str(a.against)
    else:
        from web3 import Web3

        other, imm2 = bytes(Web3(Web3.HTTPProvider(a.rpc)).eth.get_code(Web3.to_checksum_address(a.address))), imm
        what = f"{a.address} via {a.rpc.split('/')[2]}"
    if not other:
        print(f"no code at {what}")
        return 1
    same = masked(code, imm) == masked(other, imm2)
    print(f"{'IDENTICAL' if same else 'DIFFERENT'} (immutables + metadata masked): {a.artifact.name} vs {what}; "
          f"{len(code)} / {len(other)} bytes")
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
