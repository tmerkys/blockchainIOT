# The five core files: study guide

These five files *are* the system. Everything else in the repo measures, tests or
demonstrates them. Read them in this order: the contract first, because every
other file exists to serve it.

| # | File | One sentence |
|---|---|---|
| 1 | `contracts/src/PaymentChannel.sol` | The contract: holds the deposits and is the **only** thing that decides whether money moves. |
| 2 | `shared/voucher.py` | The voucher's format off-chain; everyone signs data built from it. |
| 3 | `device/agent.py` | The Pi: sensor event → voucher → signature. Holds the device key, never touches the chain. |
| 4 | `gateway/relayer.py` (`relay()`) | The gateway program: pre-checks, co-signs, builds and sends the transaction, pays gas. |
| 5 | `gateway/api.py` | The gateway's HTTP door: `POST /voucher`, `GET /channel/{id}`, `GET /health`. |

**One payment, end to end**

```
sensor.py          agent.py                 api.py              relayer.py                       PaymentChannel.sol
 t0 event  ──►  build_voucher()      ──►  POST /voucher   ──►  check_deadline()                  settle() / close()
                sign_voucher()  (t1)      stamp t2             verify_device(), verify_merchant()   └ _applyVoucher():
                                                               sign()  (gateway's signature)          re-hash voucher (VoucherLib)
                                                               build_settle_tx()                     check 3 signatures
                                                               estimate_gas → send (t3)              check amount / nonce / deposit
                                                               receipt (t4), confirmations (t5)      pay merchant (+ refund on close)
                                          returns t6
```

---

## 1. `contracts/src/PaymentChannel.sol` (168 lines)

**Role:** a one-way 3-of-3 payment channel. The EV owner (funder) locks a deposit;
the merchant can be paid out of it only with **device + gateway + merchant**
signatures on the same voucher.

**State per channel** (`struct Channel`, lines 28–37):
`device, gateway, merchant, funder, deposit, paid, nonce, closed`.
`channels` maps a channel id to it.

**The three functions:**

| Function | Who calls | What it does |
|---|---|---|
| `open(device, gateway, merchant)` *payable* (l. 59) | the funder (EV owner) | Locks `msg.value` as `deposit`, records `funder = msg.sender`, creates the channel id as `keccak256(device, gateway, merchant, index)`. That id is a **name, not a wallet**, which is why its BaseScan page is empty. |
| `settle(v, sigDevice, sigGateway, sigMerchant)` (l. 85) | the gateway (pays gas) | Runs `_applyVoucher`, sends the **delta** to the merchant. Channel stays open. Used by demo tab 1. |
| `close(v, 3 sigs)` (l. 106) | the gateway | Same checks, pays the delta to the merchant, then **refunds `deposit − paid` to the funder** and marks the channel closed. Used after 200 ticks (M4, demo tab 2). |

**`_applyVoucher` (l. 142): the heart of H2. Know the order:**

```solidity
require(ch.device != address(0), "unknown channel");
require(!ch.closed,              "channel closed");
require(block.timestamp <= v.deadline, "expired");

bytes32 digest = _hashTypedDataV4(_hashVoucher(v));      // the contract hashes the voucher ITSELF
require(digest.recoverCalldata(sigDevice)   == ch.device,   "bad device sig");
require(digest.recoverCalldata(sigGateway)  == ch.gateway,  "bad gateway sig");
require(digest.recoverCalldata(sigMerchant) == ch.merchant, "bad merchant sig");

require(v.cumulativeAmount > ch.paid,    "not monotonic");   // amount only goes up
require(v.nonce > ch.nonce,              "stale nonce");     // no replay
require(v.cumulativeAmount <= ch.deposit,"exceeds deposit"); // can't pay more than locked

delta = v.cumulativeAmount - ch.paid;    // pay only the NEW part
ch.paid = v.cumulativeAmount;  ch.nonce = v.nonce;
emit Settled(...);
```

**Design points to be able to defend:**
- **3-of-3:** the gateway pays gas and controls submission, so if it could spend alone
  it could take everything. Requiring the device's signature removes that (H2, demo tab 3).
- **Cumulative amount + delta:** each voucher states the total owed so far; the
  contract pays only `cumulative − paid`. A lost voucher is superseded by the next,
  and only the last one needs to reach the chain (M4: 200 ticks → 1 `close()`).
- **Refund goes to `funder`, never `msg.sender`** (l. 128–134): the gateway submits
  `close()`; if the remainder went to the sender, the gateway would get it.
- **`ch.closed = true` before sending money** (l. 121): reentrancy protection.
- **Shared `_applyVoucher`:** `settle` and `close` can never drift apart in their checks.
- **OpenZeppelin `ECDSA` and `EIP712`**, no hand-rolled signature recovery.
- **Stated limitation** (header, l. 15–24): `close()` is cooperative only. If one party
  stops signing, the deposit stays locked. Production channels add a unilateral close
  with a challenge window; that is out of scope, and named as a limitation.

**`VoucherLib.sol`** (its parent): defines the same `Voucher` struct and
`_hashVoucher()`, the EIP-712 type hash. Domain = `"MagisVoucher"`, `"1"`, `chainId`,
contract address. That is why a voucher signed for Base Sepolia is useless on
L1 or against another contract.

---

## 2. `shared/voucher.py` (116 lines)

**Role:** the off-chain mirror of the Solidity `Voucher`, used by the device, the
gateway and the merchant.

**The 5 fields**, in **this exact order** (l. 35–41, 50–54):

| Field | Type | Meaning |
|---|---|---|
| `channel` | address | which channel pays |
| `nonce` | uint256 | strictly increasing: replay protection |
| `cumulativeAmount` | uint256 | total owed so far (not the delta) |
| `serviceRef` | bytes32 | `keccak256(sessionId ‖ kWh ‖ timestamp)`: the service fact |
| `deadline` | uint64 | voucher expiry (unix seconds) |

**Key points:**
- **Field order and names must match `VoucherLib.sol` exactly.** They feed the EIP-712
  type string `Voucher(address channel,uint256 nonce,uint256 cumulativeAmount,bytes32 serviceRef,uint64 deadline)`.
  One difference → different hash → every signature fails on-chain as "bad device sig".
- **Domain** (`to_typed_data`, l. 89): `name "MagisVoucher"`, `version "1"`, `chainId`,
  `verifyingContract`. Binds every signature to one chain and one contract.
- **Validators** (pydantic, `frozen=True`): channel must be a valid address,
  numbers in uint range, `serviceRef` exactly 32 bytes. Bad input fails before signing.
- It **doesn't sign** anything itself; it produces the typed data that `agent.py`
  (device) and `relayer.py` (gateway) sign.

**How it connects to the contract:** the transaction carries the plain voucher fields
and three signatures, **not a hash**. The contract re-hashes the fields itself with
`VoucherLib`, so a tampered field breaks every signature.

---

## 3. `device/agent.py` (365 lines)

**Role:** runs on the Pi. Turns metered energy into a signed voucher. Holds the device
key, has **no RPC and pays no gas**. Its signature is what authorises payment at all.

**The flow:** `handle_event(event)` (l. 276):
1. `build_voucher(event)` (l. 240):
   - `amount = settled_baseline + price(event.cumulative_mwh)`, where
     `price = cumulative_mwh × price_wei_per_kwh // 1_000_000` (floor: rounding favours the payer).
   - refuses if `amount <= previous` (the contract would say "not monotonic").
   - `nonce = self.nonce + 1`, `serviceRef = event.service_ref`,
     `deadline = now + 300 s`.
2. `sign_voucher(voucher)` (l. 265): `voucher.to_typed_data(chainId, contract)` →
   `encode_typed_data` → `account.sign_message`. This is the EIP-712 signature.
3. Stamps **t1** right after signing (`time.time_ns()` + monotonic).
4. Only then advances `self.nonce` / `self.cumulative_amount`, so a failed signing
   can be retried.
5. Returns a `SignedVoucher` (voucher, signature, marks, the service facts in the clear).

**`resume_from(paid, nonce)`** (l. 221): the device has no chain access, so it asks the
gateway (`GET /channel/{id}`) what the contract has already paid and continues from
there. Without it, every restart would start at 0 and the first voucher would revert.

**Other parts:** `SignedVoucher.to_wire()` (the JSON sent to the gateway; amounts as
strings because JSON numbers lose wei precision); `signing_ns` = t1 − t0 on the
monotonic clock (signing cost in the latency decomposition); `Transport` is the plug
for HTTP (`transport/http_client.py`) or Bluetooth; `load_account()` loads the key that
was generated **on the Pi** (M2: the private key never leaves it).

**t0** is stamped in `device/sensor.py` when the meter event fires.

---

## 4. `gateway/relayer.py`: what to know is `relay()` and what it calls

**Role:** the gateway's logic. An ordinary off-chain program, **not** the contract.
It pre-checks, adds its own signature, sends the transaction and pays the gas.
Security doesn't depend on it: the contract checks everything again.

**`relay(voucher, sig_device, sig_merchant, close=False, t0, t1, t2)`** (l. 628):

```python
self.check_deadline(voucher)                         # expired? → reject
device   = self.verify_device(voucher, sig_device)    # recover signer == DEVICE_ADDRESS?
merchant = self.verify_merchant(voucher, sig_merchant)
if merchant is None and submitting: reject            # settle() is 3-of-3, would revert
sig_gateway = self.sign(voucher)                      # the gateway's own signature
tx = self.build_settle_tx(voucher, sig_device, sig_gateway, sig_merchant, close=close)
return self._submit(tx, result)
```

**`_submit(tx, result)`** (l. 529): the chain part and the marks:
1. nonce = `get_transaction_count(gateway)`.
2. **`estimate_gas`**: if the contract would revert, reject *here* with a named reason
   instead of paying for a failed transaction. Comment l. 559: *"The contract remains
   the authority; this only saves the fee (H2)."*
3. fee fields (EIP-1559, `maxFeePerGas = 2 × baseFee + tip`), sign, `send_raw_transaction`
   → **t3** (hash returned).
4. `wait_for_transaction_receipt` → **t4** (included in a block).
5. records `gasUsed`, `effectiveGasPrice` and on Base the **`l1Fee`** (the L1 data fee:
   most of the real cost on an OP-stack chain).
6. `_await_confirmations` → **t5** (N blocks deep; `CONFIRMATIONS=1` → t5 ≈ t4).

**Why pre-check if the contract checks anyway?**
(a) a reverted transaction still costs the gateway gas; (b) the device gets a fast,
named HTTP 422 instead of waiting a second for the chain to refuse.
In the H2 threat model the gateway is the attacker, so these checks protect nobody but
the gateway's own wallet. That's exactly what demo tab 3 shows: skip them, and the
contract still reverts with "bad device sig".

**Helpers:** `recover()` (EIP-712 signer recovery; a malformed signature is a rejection,
not a crash), `sign()` (gateway co-signature), `build_settle_tx()` (ABI-encodes
`settle` or `close` with the voucher tuple and three signatures), `channel_state()`
(what `GET /channel/{id}` returns). Lines ~680–1130 (`_relay_pipelined`, `NonceManager`)
are the concurrency experiment, off by default.

---

## 5. `gateway/api.py` (~280 lines)

**Role:** the HTTP front door. All real work is in the relayer, so the Bluetooth path
can reuse it.

| Endpoint | Does |
|---|---|
| `POST /voucher` (l. 168) | parses `VoucherRequest` (voucher, `sigDevice`, `sigMerchant`, device's t0/t1, `close` flag) → `relayer.relay(...)` → sets **t6** just before replying |
| `GET /channel/{id}` (l. 194) | the contract's `paid`/`nonce` for the device to resume from; the device's only window onto the chain |
| `GET /health` (l. 206) | can sign? RPC reachable? chainId matches? contract deployed? → `ok` / `degraded`; checked before every measurement session |

**Key points:**
- **t2 is stamped in middleware** (`stamp_t2`, l. 133), *before* JSON parsing and
  validation, so parsing time doesn't inflate the transport term.
- **Error mapping:** `VoucherRejected` → **422** (the voucher is bad: the device's
  problem); `RelayerNotReady` → **503** (the gateway is misconfigured: our problem).
  The "HTTP 422" in demo tab 3 comes from here.
- **No login, on purpose:** the device signature *is* the authentication, and the
  contract re-checks it on-chain anyway.
- **RPC URL redaction:** the dedicated RPC URL contains an API key; errors are scrubbed
  so it never reaches a log or a response.
- **t6 − t2** is the gateway's time holding the request. The device measures its own
  round trip, and the difference is network time on a single clock, so no clock-offset
  error enters the latency decomposition.

---

## Ten questions to be able to answer without notes

1. *What stops the gateway from paying itself?* Settlement needs the device's signature
   over the exact voucher; the contract recovers it and compares with `ch.device`.
2. *Why `cumulativeAmount` and not per-tick amounts?* Lost vouchers don't matter; only
   the highest is submitted; 200 ticks → 1 transaction.
3. *How is replay prevented?* `nonce > ch.nonce` (same channel), and the EIP-712 domain
   (other chain, other contract).
4. *Where does the refund go and why not to the sender?* To `funder`; the sender is the
   gateway.
5. *Why does the contract re-hash the voucher?* It trusts no hash from outside; any
   changed field breaks all three signatures.
6. *What happens if one party stops signing?* Funds stay locked: cooperative close only,
   a stated limitation; production would add a challenge window.
7. *Why does the device need the gateway's `/channel` endpoint?* No RPC on the device;
   it must resume from the paid/nonce on-chain to stay monotonic.
8. *Why stamp t2 in middleware?* So parsing doesn't count as transport time.
9. *Why is `l1Fee` recorded?* On Base most of the cost is the L1 data fee; ignoring it
   understates rollup cost.
10. *Why does the gateway pre-check if the contract re-checks?* To save its own gas and
    give the device a fast error; it is not a security layer.
