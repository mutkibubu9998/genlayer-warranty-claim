"""Integration tests for WarrantyClaim against GLSim (localnet).

Full consensus: leader + validators run the adjudication with mocked
web/LLM responses (via transaction_context), so no real LLM API key is
needed.

Requires a running simulator: glsim --port 4000 --validators 5
Run: gltest tests/integration/ -v -s --network localnet
"""

import json
import urllib.request

from gltest import create_accounts, get_contract_factory
from gltest.assertions import tx_execution_failed, tx_execution_succeeded

PRODUCT = "Xiaomi Redmi Note 13, 8GB/256GB, IMEI 860000000000000"
PURCHASE_DATE = "2026-09-15"
TERMS_URL = "https://example.com/warranty/redmi-note-13"
TERMS_TEXT = "Warranty: 12 months from purchase. Covers manufacturing and material defects (screen, battery, motherboard). Excludes accidental damage, water damage, misuse, and third-party repairs."
DEFECT = "Screen flickers and goes black after 30 minutes of use; no drops or water contact."
EVIDENCE_URL = "https://example.com/evidence/claim-1"
EVIDENCE_TEXT = "Service center report 2026-11-28: screen flicker reproduced, no physical damage, no water indicators triggered. Battery health 98%."
GLSIM_URL = "http://127.0.0.1:4000/api"


def _rpc(method, params):
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    ).encode()
    req = urllib.request.Request(
        GLSIM_URL, data=body, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.loads(resp.read())
    if "error" in payload:
        raise RuntimeError(f"GLSim RPC {method} failed: {payload['error']}")
    return payload["result"]


def _decide_context(verdict, coverage_score):
    """Mocks for decide_claim: warranty terms + evidence pages and the LLM verdict."""
    payload = {
        "verdict": verdict,
        "coverage_score": coverage_score,
        "reasoning": "The defect matches a covered manufacturing fault.",
    }
    return {
        "validators": [
            {
                "plugin_config": {
                    "mock_web_response": {
                        "nondet_web_request": {
                            TERMS_URL: {
                                "status": 200,
                                "body": "Warranty page: 12 months, manufacturing defects covered.",
                            },
                            EVIDENCE_URL: {
                                "status": 200,
                                "body": "Service report: flicker reproduced, no damage, no water.",
                            },
                        }
                    },
                    "mock_response": {
                        "response": {
                            # NOTE (genlayer-test 0.30): the mock layer
                            # auto-parses a JSON-string mock into a dict,
                            # but exec_prompt(response_format="json")
                            # expects the LLM to return JSON *text*, so the
                            # payload is double-encoded here (see direct
                            # tests for the same workaround).
                            ".*adjudicating a product warranty claim.*": json.dumps(
                                json.dumps(payload)
                            )
                        }
                    },
                }
            }
        ],
    }


def _deploy():
    factory = get_contract_factory("WarrantyClaim")
    contract = factory.deploy(args=[])
    alice, bob = create_accounts(2)
    return contract, alice, bob


def _submit(contract, reporter):
    receipt = contract.connect(reporter).submit_claim(
        args=[PRODUCT, PURCHASE_DATE, TERMS_URL, TERMS_TEXT,
              DEFECT, EVIDENCE_URL, EVIDENCE_TEXT]
    ).transact()
    assert tx_execution_succeeded(receipt)
    return "claim_0"


def test_full_flow_submit_decide_covered():
    contract, alice, bob = _deploy()
    claim_id = _submit(contract, alice)

    claim = contract.get_claim(args=[claim_id]).call()
    assert claim["status"] == "OPEN"
    assert claim["warranty_terms_url"] == TERMS_URL
    assert claim["evidence_url"] == EVIDENCE_URL
    assert claim["product_desc"] == PRODUCT
    assert claim["purchase_date"] == PURCHASE_DATE
    assert claim["defect_desc"] == DEFECT
    assert contract.get_claim_count(args=[]).call() == 1

    # Decide with mocked terms + evidence pages and LLM verdict (full consensus)
    receipt = contract.decide_claim(args=[claim_id]).transact(
        transaction_context=_decide_context("COVERED", 95)
    )
    assert tx_execution_succeeded(receipt)
    claim = contract.get_claim(args=[claim_id]).call()
    assert claim["status"] == "DECIDED"
    assert claim["verdict"] == "COVERED"
    assert claim["coverage_score"] == 95
    assert "manufacturing" in claim["reasoning"]
    assert claim["decided_ts"] > 0


def test_full_flow_decide_not_covered():
    contract, alice, bob = _deploy()
    claim_id = _submit(contract, alice)

    receipt = contract.decide_claim(args=[claim_id]).transact(
        transaction_context=_decide_context("NOT_COVERED", 5)
    )
    assert tx_execution_succeeded(receipt)
    claim = contract.get_claim(args=[claim_id]).call()
    assert claim["status"] == "DECIDED"
    assert claim["verdict"] == "NOT_COVERED"
    assert claim["coverage_score"] == 5


def test_full_flow_decide_insufficient_evidence():
    contract, alice, bob = _deploy()
    claim_id = _submit(contract, alice)

    receipt = contract.decide_claim(args=[claim_id]).transact(
        transaction_context=_decide_context("INSUFFICIENT_EVIDENCE", 50)
    )
    assert tx_execution_succeeded(receipt)
    claim = contract.get_claim(args=[claim_id]).call()
    assert claim["status"] == "DECIDED"
    assert claim["verdict"] == "INSUFFICIENT_EVIDENCE"
    assert claim["coverage_score"] == 50


def test_close_claim_owner_only_and_decide_closed_fails():
    contract, alice, bob = _deploy()
    claim_id = _submit(contract, alice)

    # Claimant (alice) is not the contract owner - close must fail
    receipt = contract.connect(alice).close_claim(args=[claim_id]).transact()
    assert tx_execution_failed(receipt)
    assert contract.get_claim(args=[claim_id]).call()["status"] == "OPEN"

    # Owner (default account) closes the claim
    receipt = contract.close_claim(args=[claim_id]).transact()
    assert tx_execution_succeeded(receipt)
    assert contract.get_claim(args=[claim_id]).call()["status"] == "CLOSED"

    # A closed claim cannot be decided
    receipt = contract.decide_claim(args=[claim_id]).transact(
        transaction_context=_decide_context("COVERED", 95)
    )
    assert tx_execution_failed(receipt)


def test_withdraw_claim_claimant_only():
    contract, alice, bob = _deploy()
    claim_id = _submit(contract, alice)

    # Someone else (bob) cannot withdraw alice's claim
    receipt = contract.connect(bob).withdraw_claim(args=[claim_id]).transact()
    assert tx_execution_failed(receipt)
    assert contract.get_claim(args=[claim_id]).call()["status"] == "OPEN"

    # The claimant withdraws their own open claim
    receipt = contract.connect(alice).withdraw_claim(args=[claim_id]).transact()
    assert tx_execution_succeeded(receipt)
    assert contract.get_claim(args=[claim_id]).call()["status"] == "WITHDRAWN"

    # A withdrawn claim cannot be decided
    receipt = contract.decide_claim(args=[claim_id]).transact(
        transaction_context=_decide_context("COVERED", 95)
    )
    assert tx_execution_failed(receipt)


def test_decide_open_only():
    contract, alice, bob = _deploy()

    # Deciding a claim that was never submitted fails
    receipt = contract.decide_claim(args=["claim_99"]).transact(
        transaction_context=_decide_context("COVERED", 95)
    )
    assert tx_execution_failed(receipt)
