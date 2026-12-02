"""Direct-mode tests for WarrantyClaim.

Fast, in-memory (~30ms). Leader function only - validator logic is NOT
exercised here (see tests/integration for full consensus). All web/LLM
calls are mocked.
"""

import json

PRODUCT = "Xiaomi Redmi Note 13, 8GB/256GB, IMEI 860000000000000"
PURCHASE_DATE = "2026-09-15"
TERMS_URL = "https://example.com/warranty/redmi-note-13"
TERMS_TEXT = "Warranty: 12 months from purchase. Covers manufacturing and material defects (screen, battery, motherboard). Excludes accidental damage, water damage, misuse, and third-party repairs."
DEFECT = "Screen flickers and goes black after 30 minutes of use; no drops or water contact."
EVIDENCE_URL = "https://example.com/evidence/claim-1"
EVIDENCE_TEXT = "Service center report 2026-11-28: screen flicker reproduced, no physical damage, no water indicators triggered. Battery health 98%."


def _hex(addr) -> str:
    """Raw 20-byte test address -> 0x-prefixed hex (contract returns checksummed)."""
    return "0x" + bytes(addr).hex()


def _submit(contract, direct_vm, requester, product_desc=PRODUCT,
            purchase_date=PURCHASE_DATE, terms_url=TERMS_URL,
            terms_text=TERMS_TEXT, defect_desc=DEFECT,
            evidence_url=EVIDENCE_URL, evidence_text=EVIDENCE_TEXT):
    direct_vm.sender = requester
    return contract.submit_claim(
        product_desc, purchase_date, terms_url, terms_text,
        defect_desc, evidence_url, evidence_text,
    )


def _mock_decide(direct_vm, verdict, coverage_score,
                 reasoning="The defect matches a covered manufacturing fault.",
                 terms_page="Warranty page: 12 months, manufacturing defects covered.",
                 evidence_page="Service report: flicker reproduced, no damage, no water."):
    # NOTE (genlayer-test 0.30): mock_llm auto-parses a JSON-string mock into
    # a dict, but the v0.4 SDK's exec_prompt(response_format="json") expects
    # the LLM to return JSON *text*, so the payload must be double-encoded:
    # the mock layer parses once (back to JSON text) and the SDK parses again.
    direct_vm.mock_web(
        r".*example\.com/warranty/redmi-note-13.*",
        {"status": 200, "body": terms_page},
    )
    direct_vm.mock_web(
        r".*example\.com/evidence/claim-1.*",
        {"status": 200, "body": evidence_page},
    )
    payload = {
        "verdict": verdict,
        "coverage_score": coverage_score,
        "reasoning": reasoning,
    }
    direct_vm.mock_llm(
        r".*adjudicating a product warranty claim.*",
        json.dumps(json.dumps(payload)),
    )


def test_submit_claim(direct_vm, direct_deploy, direct_alice, direct_bob):
    contract = direct_deploy("contracts/warrantyclaim.py")

    claim_id = _submit(contract, direct_vm, direct_alice)
    assert claim_id == "claim_0"
    assert contract.get_claim_count() == 1

    c = contract.get_claim(claim_id)
    assert c["claimant"].lower() == _hex(direct_alice).lower()
    assert c["product_desc"] == PRODUCT
    assert c["purchase_date"] == PURCHASE_DATE
    assert c["warranty_terms_url"] == TERMS_URL
    assert c["warranty_terms_text"] == TERMS_TEXT
    assert c["defect_desc"] == DEFECT
    assert c["evidence_url"] == EVIDENCE_URL
    assert c["evidence_text"] == EVIDENCE_TEXT
    assert c["status"] == "OPEN"
    assert c["verdict"] == ""
    assert c["coverage_score"] == 0
    assert c["reasoning"] == ""
    assert c["decided_ts"] == 0

    listed = contract.list_claims()
    assert len(listed["claims"]) == 1
    assert listed["claims"][0]["id"] == "claim_0"

    # A second claimant (bob) can file too - anyone may file
    claim_id2 = _submit(contract, direct_vm, direct_bob)
    assert claim_id2 == "claim_1"
    assert contract.get_claim_count() == 2
    assert contract.get_claim("claim_1")["claimant"].lower() == _hex(direct_bob).lower()


def test_submit_claim_text_only(direct_vm, direct_deploy, direct_alice):
    """A claim with text only (no URLs) files fine."""
    contract = direct_deploy("contracts/warrantyclaim.py")
    claim_id = _submit(contract, direct_vm, direct_alice,
                       terms_url="", evidence_url="")
    c = contract.get_claim(claim_id)
    assert c["warranty_terms_url"] == ""
    assert c["evidence_url"] == ""
    assert c["status"] == "OPEN"


def test_submit_claim_url_only(direct_vm, direct_deploy, direct_alice):
    """A claim with URLs only (no text) files fine."""
    contract = direct_deploy("contracts/warrantyclaim.py")
    claim_id = _submit(contract, direct_vm, direct_alice,
                       terms_text="", evidence_text="")
    c = contract.get_claim(claim_id)
    assert c["warranty_terms_text"] == ""
    assert c["evidence_text"] == ""
    assert c["status"] == "OPEN"


def test_submit_claim_validation(direct_vm, direct_deploy, direct_alice):
    contract = direct_deploy("contracts/warrantyclaim.py")
    direct_vm.sender = direct_alice

    with direct_vm.expect_revert("[EXPECTED] Product description is empty"):
        contract.submit_claim("   ", PURCHASE_DATE, TERMS_URL, TERMS_TEXT, DEFECT, EVIDENCE_URL, EVIDENCE_TEXT)
    with direct_vm.expect_revert("[EXPECTED] Product description too long"):
        contract.submit_claim("x" * 501, PURCHASE_DATE, TERMS_URL, TERMS_TEXT, DEFECT, EVIDENCE_URL, EVIDENCE_TEXT)
    with direct_vm.expect_revert("[EXPECTED] Purchase date is empty"):
        contract.submit_claim(PRODUCT, "   ", TERMS_URL, TERMS_TEXT, DEFECT, EVIDENCE_URL, EVIDENCE_TEXT)
    with direct_vm.expect_revert("[EXPECTED] Purchase date too long"):
        contract.submit_claim(PRODUCT, "x" * 21, TERMS_URL, TERMS_TEXT, DEFECT, EVIDENCE_URL, EVIDENCE_TEXT)
    with direct_vm.expect_revert("[EXPECTED] Provide warranty terms URL and/or text"):
        contract.submit_claim(PRODUCT, PURCHASE_DATE, "", "", DEFECT, EVIDENCE_URL, EVIDENCE_TEXT)
    with direct_vm.expect_revert("[EXPECTED] Provide evidence URL and/or text"):
        contract.submit_claim(PRODUCT, PURCHASE_DATE, TERMS_URL, TERMS_TEXT, DEFECT, "", "")
    with direct_vm.expect_revert("[EXPECTED] Warranty terms URL must be http(s)"):
        contract.submit_claim(PRODUCT, PURCHASE_DATE, "ftp://example.com/terms", "", DEFECT, EVIDENCE_URL, EVIDENCE_TEXT)
    with direct_vm.expect_revert("[EXPECTED] Evidence URL must be http(s)"):
        contract.submit_claim(PRODUCT, PURCHASE_DATE, TERMS_URL, TERMS_TEXT, DEFECT, "ftp://example.com/ev", "")
    with direct_vm.expect_revert("[EXPECTED] Warranty terms text too long"):
        contract.submit_claim(PRODUCT, PURCHASE_DATE, "", "x" * 8001, DEFECT, EVIDENCE_URL, EVIDENCE_TEXT)
    with direct_vm.expect_revert("[EXPECTED] Defect description is empty"):
        contract.submit_claim(PRODUCT, PURCHASE_DATE, TERMS_URL, TERMS_TEXT, "   ", EVIDENCE_URL, EVIDENCE_TEXT)
    with direct_vm.expect_revert("[EXPECTED] Defect description too long"):
        contract.submit_claim(PRODUCT, PURCHASE_DATE, TERMS_URL, TERMS_TEXT, "x" * 8001, EVIDENCE_URL, EVIDENCE_TEXT)
    with direct_vm.expect_revert("[EXPECTED] Evidence text too long"):
        contract.submit_claim(PRODUCT, PURCHASE_DATE, TERMS_URL, TERMS_TEXT, DEFECT, "", "x" * 8001)
    with direct_vm.expect_revert("[EXPECTED] Claim not found: claim_99"):
        contract.get_claim("claim_99")


def test_decide_claim_covered(direct_vm, direct_deploy, direct_alice):
    contract = direct_deploy("contracts/warrantyclaim.py")
    claim_id = _submit(contract, direct_vm, direct_alice)

    # Cannot decide a claim that does not exist
    with direct_vm.expect_revert("[EXPECTED] Claim not found: claim_99"):
        contract.decide_claim("claim_99")

    _mock_decide(direct_vm, "COVERED", 95)
    result = contract.decide_claim(claim_id)
    assert result["verdict"] == "COVERED"
    assert result["coverage_score"] == 95
    assert "manufacturing" in result["reasoning"]
    c = contract.get_claim(claim_id)
    assert c["status"] == "DECIDED"
    assert c["verdict"] == "COVERED"
    assert c["coverage_score"] == 95
    assert c["decided_ts"] > 0

    # Deciding twice reverts
    with direct_vm.expect_revert("[EXPECTED] Claim is not open"):
        contract.decide_claim(claim_id)


def test_decide_claim_all_verdicts(direct_vm, direct_deploy, direct_alice):
    contract = direct_deploy("contracts/warrantyclaim.py")
    ids = [_submit(contract, direct_vm, direct_alice) for _ in range(3)]

    # COVERED: high score
    _mock_decide(direct_vm, "COVERED", 95)
    result = contract.decide_claim(ids[0])
    assert result["verdict"] == "COVERED"
    assert result["coverage_score"] == 95

    # NOT_COVERED: low score
    direct_vm.clear_mocks()
    _mock_decide(direct_vm, "NOT_COVERED", 5,
                 reasoning="The damage is accidental, excluded by the warranty.")
    result = contract.decide_claim(ids[1])
    assert result["verdict"] == "NOT_COVERED"
    assert result["coverage_score"] == 5
    assert "accidental" in result["reasoning"]

    # INSUFFICIENT_EVIDENCE: middle score
    direct_vm.clear_mocks()
    _mock_decide(direct_vm, "INSUFFICIENT_EVIDENCE", 50,
                 reasoning="No service report was provided, so coverage cannot be determined.")
    result = contract.decide_claim(ids[2])
    assert result["verdict"] == "INSUFFICIENT_EVIDENCE"
    assert result["coverage_score"] == 50
    assert contract.get_claim(ids[2])["status"] == "DECIDED"


def test_decide_claim_score_boundaries(direct_vm, direct_deploy, direct_alice):
    """Coverage score boundaries: 0, 1, 99, 100 all store fine."""
    contract = direct_deploy("contracts/warrantyclaim.py")
    ids = [_submit(contract, direct_vm, direct_alice) for _ in range(4)]
    for claim_id, verdict, score in [
        (ids[0], "NOT_COVERED", 0),
        (ids[1], "NOT_COVERED", 1),
        (ids[2], "COVERED", 99),
        (ids[3], "COVERED", 100),
    ]:
        direct_vm.clear_mocks()
        _mock_decide(direct_vm, verdict, score)
        result = contract.decide_claim(claim_id)
        assert result["verdict"] == verdict, (verdict, result)
        assert result["coverage_score"] == score, (score, result)


def test_decide_claim_llm_validation(direct_vm, direct_deploy, direct_alice):
    """Invalid verdict, out-of-range score and missing fields are LLM errors."""
    contract = direct_deploy("contracts/warrantyclaim.py")
    claim_id = _submit(contract, direct_vm, direct_alice)

    # Invalid verdict
    _mock_decide(direct_vm, "MAYBE_COVERED", 50)
    with direct_vm.expect_revert("[LLM_ERROR] Invalid verdict: MAYBE_COVERED"):
        contract.decide_claim(claim_id)

    # Score above 100
    direct_vm.clear_mocks()
    _mock_decide(direct_vm, "COVERED", 120)
    with direct_vm.expect_revert("[LLM_ERROR] 'coverage_score' out of range 0-100"):
        contract.decide_claim(claim_id)

    # Score below 0
    direct_vm.clear_mocks()
    _mock_decide(direct_vm, "NOT_COVERED", -10)
    with direct_vm.expect_revert("[LLM_ERROR] 'coverage_score' out of range 0-100"):
        contract.decide_claim(claim_id)

    # Missing verdict
    direct_vm.clear_mocks()
    direct_vm.mock_web(r".*example\.com/warranty/redmi-note-13.*", {"status": 200, "body": "Terms page."})
    direct_vm.mock_web(r".*example\.com/evidence/claim-1.*", {"status": 200, "body": "Evidence page."})
    direct_vm.mock_llm(
        r".*adjudicating a product warranty claim.*",
        json.dumps(json.dumps({"coverage_score": 90, "reasoning": "Looks covered."})),
    )
    with direct_vm.expect_revert("[LLM_ERROR] Missing 'verdict'"):
        contract.decide_claim(claim_id)

    # Missing coverage_score
    direct_vm.clear_mocks()
    direct_vm.mock_web(r".*example\.com/warranty/redmi-note-13.*", {"status": 200, "body": "Terms page."})
    direct_vm.mock_web(r".*example\.com/evidence/claim-1.*", {"status": 200, "body": "Evidence page."})
    direct_vm.mock_llm(
        r".*adjudicating a product warranty claim.*",
        json.dumps(json.dumps({"verdict": "COVERED", "reasoning": "Looks covered."})),
    )
    with direct_vm.expect_revert("[LLM_ERROR] Missing 'coverage_score'"):
        contract.decide_claim(claim_id)


def test_close_claim(direct_vm, direct_deploy, direct_alice, direct_owner):
    contract = direct_deploy("contracts/warrantyclaim.py")
    claim_id = _submit(contract, direct_vm, direct_alice)

    # The claimant (alice) is NOT the contract owner here (deployer is the
    # default test account), so closing as alice must revert
    direct_vm.sender = direct_alice
    with direct_vm.expect_revert("[EXPECTED] Only the owner can close a claim"):
        contract.close_claim(claim_id)

    # Owner closes an OPEN claim
    direct_vm.sender = direct_owner
    contract.close_claim(claim_id)
    assert contract.get_claim(claim_id)["status"] == "CLOSED"

    # Cannot close twice
    with direct_vm.expect_revert("[EXPECTED] Claim is already closed"):
        contract.close_claim(claim_id)

    # A closed claim cannot be decided
    with direct_vm.expect_revert("[EXPECTED] Claim is not open"):
        contract.decide_claim(claim_id)


def test_close_after_decision(direct_vm, direct_deploy, direct_alice, direct_owner):
    contract = direct_deploy("contracts/warrantyclaim.py")
    claim_id = _submit(contract, direct_vm, direct_alice)
    _mock_decide(direct_vm, "COVERED", 95)
    result = contract.decide_claim(claim_id)
    assert result["verdict"] == "COVERED"

    # Owner closes after adjudication; the verdict and score are kept
    direct_vm.sender = direct_owner
    contract.close_claim(claim_id)
    c = contract.get_claim(claim_id)
    assert c["status"] == "CLOSED"
    assert c["verdict"] == "COVERED"
    assert c["coverage_score"] == 95


def test_withdraw_claim(direct_vm, direct_deploy, direct_alice, direct_bob):
    contract = direct_deploy("contracts/warrantyclaim.py")
    claim_id = _submit(contract, direct_vm, direct_alice)

    # Someone else (bob) cannot withdraw alice's claim
    direct_vm.sender = direct_bob
    with direct_vm.expect_revert("[EXPECTED] Only the claimant can withdraw a claim"):
        contract.withdraw_claim(claim_id)

    # The claimant withdraws their own open claim
    direct_vm.sender = direct_alice
    contract.withdraw_claim(claim_id)
    assert contract.get_claim(claim_id)["status"] == "WITHDRAWN"

    # A withdrawn claim cannot be decided or withdrawn again
    with direct_vm.expect_revert("[EXPECTED] Claim is not open"):
        contract.decide_claim(claim_id)
    with direct_vm.expect_revert("[EXPECTED] Only an open claim can be withdrawn"):
        contract.withdraw_claim(claim_id)

    # A decided claim cannot be withdrawn
    claim_id2 = _submit(contract, direct_vm, direct_alice)
    _mock_decide(direct_vm, "COVERED", 95)
    contract.decide_claim(claim_id2)
    with direct_vm.expect_revert("[EXPECTED] Only an open claim can be withdrawn"):
        contract.withdraw_claim(claim_id2)
