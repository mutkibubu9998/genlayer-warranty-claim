# WarrantyClaim — Product Warranty Claim Adjudication by GenLayer Consensus

A standalone GenLayer Intelligent Contract that adjudicates product
warranty claims: a buyer files a claim (a product description, the
purchase date, a summary of the warranty terms, a defect description,
and the evidence as a URL and/or text), and anyone can trigger
adjudication. The leader reads the warranty terms and the evidence
and an LLM judges whether the defect is covered under the stated
warranty terms, returning strict JSON: a verdict (`COVERED`,
`NOT_COVERED`, or `INSUFFICIENT_EVIDENCE`), a coverage score 0–100,
and a short reasoning.

**Deployed on StudioNet (fee-charging Studio v0.123 / Consensus v0.6):**
DEPLOYED + VERIFIED 2026-12-02 ~09:15 Dhaka — contract
0x69bbb9e8F8a578e1C38b818444719D47175070a8, tx
0xbff19e299faec1ee1292d776308efe575f5f24b9703cb83a6cbcdcea04042336,
consensus ACCEPTED (3/5 validators AGREE, 2 idle), receipt
FINALIZED. Schema verified (7 methods), `get_claim_count` = 0 at
deploy. Live consensus verified on-chain: claim_1 decided COVERED
with coverage score 95 (3/5 AGREE, 2 idle). Deploy went through the
local forward proxy (127.0.0.1:18080) — see Deploy section.

## How it works

1. **Anyone files a warranty claim** (`submit_claim`): product
   description, purchase date, warranty terms URL and/or text,
   defect description, evidence URL and/or text. At least one
   warranty-terms source AND at least one evidence source are
   required; URLs must be http(s); the defect description must not
   be empty.
2. **Anyone triggers adjudication** (`decide_claim`). The leader
   fetches the warranty terms and evidence pages (when URLs are
   given) and an LLM judges coverage, returning the verdict, the
   coverage score, and the reasoning.
3. **Validators independently re-fetch the same pages and re-run
   the same judgment.** The custom comparative validator accepts
   the adjudication only on an exact verdict match with the
   coverage score within +/-15 points — no single leader can set
   an outcome alone. Reasoning may differ.
4. **The contract owner can close a claim** (`close_claim`),
   from OPEN or DECIDED state. **The claimant can withdraw their
   own open claim** (`withdraw_claim`).

No money moves in this contract at all: no GEN transfers, no
payments, no payable methods, no escrow. The adjudication is
advisory and on-record only — the same contract serves any product
warranty claim because the product, the purchase date, the warranty
terms, the defect, and the evidence are per-claim inputs, not
hard-coded prompts.

## State machine

```
OPEN ──decide_claim (consensus adjudication)──▶ DECIDED
  │                                                │
  ├──────────────close_claim───────────────────────┘──▶ CLOSED
  │
  └──────────────withdraw_claim (claimant)─────────────▶ WITHDRAWN
```

(close_claim is owner-only and works from OPEN or DECIDED;
withdraw_claim is claimant-only and works from OPEN only.)

## Why this is a reusable primitive, not a thin LLM wrapper

- The claim, the adjudication, and the state transition are all
  on-chain and gated by independent validator re-verification of
  the same warranty terms and evidence — the LLM never decides alone.
- Equivalence is comparative on the decision fields (verdict exact
  match AND coverage score within +/-15); reasoning may differ.
- The contract validates each LLM answer (verdict one of the three
  allowed values, score an integer 0–100, both present, with key
  aliases) — invalid LLM output is an LLM error, not a stored
  adjudication.
- Error classification follows the GenLayer convention
  (`[EXPECTED]` / `[EXTERNAL]` / `[TRANSIENT]` / `[LLM_ERROR]`) so
  validators compare failure paths correctly.
- The contract is generic: one deployment serves any product
  warranty claim.

## Contract methods

| Method | Type | Description |
|---|---|---|
| `submit_claim(product_desc, purchase_date, warranty_terms_url, warranty_terms_text, defect_desc, evidence_url, evidence_text)` | write | File a warranty claim (anyone), returns `claim_N` |
| `decide_claim(claim_id)` | write | Consensus warranty adjudication, returns verdict + coverage score + reasoning |
| `close_claim(claim_id)` | write | Owner closes a claim |
| `withdraw_claim(claim_id)` | write | Claimant withdraws their own open claim |
| `get_claim(claim_id)` | view | Full claim record |
| `list_claims()` | view | All claims |
| `get_claim_count()` | view | Number of claims |

## Tests

```bash
# Direct mode (fast, in-memory; leader only, mocked web/LLM)
.venv/bin/python -m pytest tests/direct/ -v

# Integration (GLSim, full leader + validator consensus)
.venv/bin/glsim --port 4000 --validators 5
.venv/bin/gltest tests/integration/ -v -s --network localnet
```

(The project venv is shared with the peer-review project
`~/workspace/genlayer/peer-review/.venv` — same toolchain
genlayer-py 0.19.0 / genlayer-test 0.30.0; see `requirements.txt`.)

- Direct: 11 tests — submission + validation, text-only and
  URL-only submission, all three verdicts, score boundaries
  (0/1/99/100), LLM validation, close (owner-only), close after
  adjudication, withdraw (claimant-only, OPEN only).
- Integration: 6 tests — full submit → decide covered flow,
  decide not-covered flow, decide insufficient-evidence flow,
  close owner-only + decide of a closed claim fails, withdraw
  claimant-only + decide of a withdrawn claim fails, decide of
  an unsubmitted claim fails.

## Toolchain note — StudioNet is Consensus v0.6 / Studio v0.123

StudioNet is on the v0.6 line (fee-charging). Fee-less deploys are
rejected with `FeeValueMustBeNonZero`, and the old runner hash
(`py-genlayer:1jb45aa8...`) is gone from GenVM v0.6.0. This project
uses:

- Runner: `py-genlayer:kzybg95x1gn21dw72m7hyg0maaap04n4nx55j9yt6fkdqxtz6bz0`
- genlayer-py 0.19.0 / genlayer-test 0.30.0, CLI 0.40.0.
- v0.4 SDK API changes applied to the contract: `import genlayer as gl`
  plus `from genlayer.storage import DynArray, TreeMap, allow`;
  `@allow` replaces `@allow_storage`; `gl.contract.Contract` replaces
  `gl.Contract`; `gl.vm.run_nondet` replaces `run_nondet_unsafe`;
  `gl.vm.UserError` carries `.data`, not `.message`.
- `genvm-lint` 0.11.0 (latest on PyPI) cannot validate the new runner
  (its SDK loader looks for a `.tar` runner that no longer exists):
  AST lint passes 3/3, SDK validation errors with E101. The direct +
  integration tests running on the real GenVM v0.6.0 runner are the
  effective validation until a newer linter ships. Note: on this VM the
  user-site `genvm-lint` lost its module path after a VM restart; run
  it as `PYTHONPATH=$HOME/.local/lib/python3.12/site-packages python3
  ~/.local/bin/genvm-lint check contracts/warrantyclaim.py`.
  The contract file is pure ASCII, verified with `file` before testing.
- Test-harness workarounds for this toolchain pair (documented in the
  test files): direct + GLSim LLM mocks must double-encode the JSON
  payload (the mock layer auto-parses JSON once, the SDK parses again);
  the integration conftest patches `make_calldata_object` to the legacy
  `{"method": ...}` shape because the GLSim bundled with genlayer-test
  0.30.0 rejects the `{"": ...}` shape with "No method in calldata".
- CLI quirk (CLI 0.40.0): `genlayer write` mangles empty-string
  (`""`) and blank (`" "`) args into ints, so a write whose string
  args must be empty fails inside the contract (`'int' object has no
  attribute 'strip'`). Pass a real URL (e.g. `https://example.com`)
  for optional URL args instead. The contract itself accepts empty
  strings fine (direct + GLSim tests cover text-only submission).
  Write calls also need `--fees` on v0.6 (fee-less writes are rejected
  with `FeeValueMustBeNonZero`); use the same distribution as the
  deploy below.

## Deploy (StudioNet, Consensus v0.6 — fee-charging, 0 GEN still works)

Studio v0.123 charges protocol fees, but a 0-GEN account can still
deploy: Studio credits the fee shortfall before debiting it, and unused
budget is refunded at finalization. Every deploy must carry a fee
distribution. The deploy below uses the distribution from StudioNet's
own `sim_getFeeConfig` defaults, with `executionBudgetPerRound` raised
to 10x the floor: the floor budget (78,852,000,000,000) fails the deploy
(leader execution runs out of budget — the deploy consumes
~79,000,000,000,000), while 788,520,000,000,000 succeeds (verified on
the TranslationCheck deploy 2026-11-25, the PeerReview deploy
2026-11-26, the ResumeScreen deploy 2026-11-27, the DisputeResolve
deploy 2026-11-28, the ContractReview deploy 2026-11-29, the
JobPostCheck deploy 2026-11-30 and the RentalDeposit deploy
2026-12-01).

```bash
genlayer network set studionet
printf '%s\n' "$(cat ~/workspace/genlayer/.builder-account-password)" | genlayer deploy \
  --contract contracts/warrantyclaim.py \
  --fees '{"distribution":{"leaderTimeunitsAllocation":"100","validatorTimeunitsAllocation":"200","appealRounds":"0","executionBudgetPerRound":"788520000000000","executionConsumed":"0","totalMessageFees":"0","rotations":["0"],"maxPriceGenPerTimeUnit":"2","storageFeeMaxGasPrice":"300000000","receiptFeeMaxGasPrice":"300000000"}}'
```

> Note: pipe the password with a trailing newline (`printf '%s\n'`)
> — piping the file with `cat` alone (no newline) makes the CLI reject
> the password as invalid. The deploy was done with the CLI 0.40.0
> command shown here.

> Deploy note: the VM egress proxy is too slow (10–16s/request) for
> the CLI's 5s proxy-tunnel timeout, so direct deploys fail with
> `Connection to establish proxy tunnel timed out after 5000ms`
> reading the Studio chain id from https://studio.genlayer.com/api.
> Deploy through the local forward proxy
> (~/workspace/shot/forward.mjs, port 18080): start it with
> `node ~/workspace/shot/forward.mjs` and set HTTPS_PROXY /
> HTTP_PROXY / ALL_PROXY to http://127.0.0.1:18080 first.

`fee-profile.json` was generated by `gltest --fee-profile` against local
GLSim, but local GLSim has fees disabled so it measures all zeros; its
`deploy` entry was then set to the values that succeeded on StudioNet
(see above). Method entries remain the local (zero) measurements.

## License

MIT — see [LICENSE](LICENSE).
