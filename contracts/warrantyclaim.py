# { "Depends": "py-genlayer:kzybg95x1gn21dw72m7hyg0maaap04n4nx55j9yt6fkdqxtz6bz0" }

"""WarrantyClaim - product warranty claim adjudication by GenLayer consensus.

A buyer files a warranty claim: a product description, the purchase
date, a summary of the warranty terms, a defect description, and the
evidence (URL and/or text - photos, receipts, service reports, messages).
Anyone can then trigger adjudication. The leader reads the warranty terms
and the evidence and an LLM judges whether the defect is covered under
the stated warranty terms, returning strict JSON: a verdict (COVERED /
NOT_COVERED / INSUFFICIENT_EVIDENCE), a coverage score 0-100, and a short
reasoning.

Every validator independently re-reads the same warranty terms and
evidence and re-runs the same judgment; the adjudication is accepted
ONLY on an exact verdict match (with the coverage score within +/-15
points), so no single leader can set an outcome alone. Reasoning may
differ.

State machine:
    OPEN -> DECIDED     (consensus adjudication stored)
    OPEN -> CLOSED      (contract owner closes the claim)
    DECIDED -> CLOSED   (contract owner closes after adjudication)
    OPEN -> WITHDRAWN   (the claimant withdraws their own claim)

No money moves in this contract at all: no GEN transfers, no payments,
no payable methods, no escrow. The adjudication is advisory and
on-record only - the same contract serves any product warranty claim
because the product, the purchase date, the warranty terms, the defect,
and the evidence are per-claim inputs, not hard-coded prompts.
"""

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone

import genlayer as gl
from genlayer import *
from genlayer.storage import DynArray, TreeMap, allow

# ---------------------------------------------------------------------------
# Error classification (validators compare these prefixes, see _handle_leader_error)
# ---------------------------------------------------------------------------
ERROR_EXPECTED = "[EXPECTED]"  # Business logic (deterministic) - exact match required
ERROR_EXTERNAL = "[EXTERNAL]"  # External API 4xx (deterministic) - exact match required
ERROR_TRANSIENT = "[TRANSIENT]"  # Network/5xx (non-deterministic) - agree if both transient
ERROR_LLM = "[LLM_ERROR]"  # LLM misbehavior - always disagree, force rotation

MAX_DESC_LEN = 500
MAX_URL_LEN = 500
MAX_TEXT_LEN = 8000
MAX_DATE_LEN = 20
PAGE_CHARS = 12000
VERDICTS = ("COVERED", "NOT_COVERED", "INSUFFICIENT_EVIDENCE")


@allow
@dataclass
class Claim:
    id: str
    claimant: Address
    product_desc: str
    purchase_date: str
    warranty_terms_url: str
    warranty_terms_text: str
    defect_desc: str
    evidence_url: str
    evidence_text: str
    status: str  # OPEN | DECIDED | CLOSED | WITHDRAWN
    verdict: str  # "" | COVERED | NOT_COVERED | INSUFFICIENT_EVIDENCE
    coverage_score: u256
    reasoning: str
    created_ts: u256
    decided_ts: u256


class WarrantyClaim(gl.contract.Contract):
    owner: Address
    claim_count: u256
    claims: TreeMap[str, Claim]
    claim_ids: DynArray[str]

    def __init__(self):
        self.owner = gl.message.sender_address
        self.claim_count = u256(0)

    # ------------------------------------------------------------------
    # Helpers (deterministic)
    # ------------------------------------------------------------------
    def _now(self) -> u256:
        return u256(int(datetime.now(timezone.utc).timestamp()))

    def _get_claim(self, claim_id: str) -> Claim:
        if claim_id not in self.claims:
            raise gl.vm.UserError(
                f"{ERROR_EXPECTED} Claim not found: {claim_id}"
            )
        return self.claims[claim_id]

    def _claim_to_dict(self, c: Claim) -> dict:
        return {
            "id": c.id,
            "claimant": c.claimant.as_hex,
            "product_desc": c.product_desc,
            "purchase_date": c.purchase_date,
            "warranty_terms_url": c.warranty_terms_url,
            "warranty_terms_text": c.warranty_terms_text,
            "defect_desc": c.defect_desc,
            "evidence_url": c.evidence_url,
            "evidence_text": c.evidence_text,
            "status": c.status,
            "verdict": c.verdict,
            "coverage_score": int(c.coverage_score),
            "reasoning": c.reasoning,
            "created_ts": int(c.created_ts),
            "decided_ts": int(c.decided_ts),
        }

    def _fetch_page(self, url: str) -> str:
        """Fetch one URL, classifying failures for consensus."""
        res = gl.nondet.web.get(url)
        if res.status == 200:
            pass
        elif 400 <= res.status < 500:
            raise gl.vm.UserError(f"{ERROR_EXTERNAL} URL returned {res.status}: {url}")
        else:
            raise gl.vm.UserError(f"{ERROR_TRANSIENT} URL returned {res.status}: {url}")
        try:
            return res.body.decode("utf-8", errors="ignore")[:PAGE_CHARS]
        except Exception:
            raise gl.vm.UserError(f"{ERROR_TRANSIENT} Page undecodable: {url}")

    def _parse_adjudication(self, raw) -> dict:
        """Defensively parse the LLM adjudication JSON (dict or raw string)."""
        if isinstance(raw, dict):
            data = raw
        elif isinstance(raw, str):
            text = raw
            first = text.find("{")
            last = text.rfind("}")
            if first < 0 or last < 0:
                raise gl.vm.UserError(f"{ERROR_LLM} LLM returned no JSON object")
            text = text[first : last + 1]
            text = re.sub(r",(?!\s*?[\{\[\"\'\w])", "", text)
            try:
                data = json.loads(text)
            except Exception:
                raise gl.vm.UserError(f"{ERROR_LLM} LLM JSON unparsable")
        else:
            raise gl.vm.UserError(f"{ERROR_LLM} LLM returned non-dict: {type(raw)}")

        if not isinstance(data, dict):
            raise gl.vm.UserError(f"{ERROR_LLM} LLM JSON is not an object")

        verdict = data.get("verdict")
        if verdict is None:
            for alt in ("decision", "result", "verdict_band", "coverage"):
                if alt in data:
                    verdict = data[alt]
                    break
        if verdict is None:
            raise gl.vm.UserError(
                f"{ERROR_LLM} Missing 'verdict'. Keys: {list(data.keys())}"
            )
        if not isinstance(verdict, str):
            verdict = str(verdict)
        verdict = verdict.strip().upper()
        if verdict not in VERDICTS:
            raise gl.vm.UserError(f"{ERROR_LLM} Invalid verdict: {verdict}")

        score = data.get("coverage_score")
        if score is None:
            for alt in ("score", "coverage", "percent"):
                if alt in data:
                    score = data[alt]
                    break
        if score is None:
            raise gl.vm.UserError(
                f"{ERROR_LLM} Missing 'coverage_score'. Keys: {list(data.keys())}"
            )
        try:
            score_int = int(round(float(str(score).strip())))
        except (ValueError, TypeError):
            raise gl.vm.UserError(
                f"{ERROR_LLM} Non-numeric 'coverage_score': {score}"
            )
        if score_int < 0 or score_int > 100:
            raise gl.vm.UserError(
                f"{ERROR_LLM} 'coverage_score' out of range 0-100: {score_int}"
            )

        reasoning = data.get("reasoning")
        if reasoning is None:
            reasoning = ""
        if not isinstance(reasoning, str):
            reasoning = str(reasoning)
        reasoning = reasoning[:2000]

        return {
            "verdict": verdict,
            "coverage_score": score_int,
            "reasoning": reasoning,
        }

    def _error_text(self, res) -> str:
        """Extract the message text from a VM Result (v0.4 SDK: UserError carries .data, VMError carries .message)."""
        if isinstance(res, gl.vm.UserError):
            data = res.data
            return data if isinstance(data, str) else str(data)
        msg = getattr(res, "message", None)
        return msg if isinstance(msg, str) else str(res)

    def _handle_leader_error(self, leaders_res, leader_fn) -> bool:
        """Canonical error comparison for validators (see write-contract skill)."""
        leader_msg = self._error_text(leaders_res)
        try:
            leader_fn()
            return False  # Leader errored, validator succeeded - disagree
        except gl.vm.UserError as e:
            validator_msg = self._error_text(e)
            if validator_msg.startswith(ERROR_EXPECTED) or validator_msg.startswith(
                ERROR_EXTERNAL
            ):
                return validator_msg == leader_msg
            if validator_msg.startswith(ERROR_TRANSIENT) and leader_msg.startswith(
                ERROR_TRANSIENT
            ):
                return True
            return False
        except Exception:
            return False

    def _validate_url(self, url: str, label: str) -> str:
        url = url.strip()
        if len(url) > MAX_URL_LEN:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} {label} too long")
        if len(url) > 0 and not (
            url.startswith("http://") or url.startswith("https://")
        ):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} {label} must be http(s)")
        return url

    # ------------------------------------------------------------------
    # File a warranty claim (anyone may file)
    # ------------------------------------------------------------------
    @gl.public.write
    def submit_claim(
        self,
        product_desc: str,
        purchase_date: str,
        warranty_terms_url: str,
        warranty_terms_text: str,
        defect_desc: str,
        evidence_url: str,
        evidence_text: str,
    ) -> str:
        product_desc = product_desc.strip()
        if len(product_desc) == 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Product description is empty")
        if len(product_desc) > MAX_DESC_LEN:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Product description too long")

        purchase_date = purchase_date.strip()
        if len(purchase_date) == 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Purchase date is empty")
        if len(purchase_date) > MAX_DATE_LEN:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Purchase date too long")

        warranty_terms_url = self._validate_url(warranty_terms_url, "Warranty terms URL")
        evidence_url = self._validate_url(evidence_url, "Evidence URL")

        warranty_terms_text = warranty_terms_text.strip()
        if len(warranty_terms_text) > MAX_TEXT_LEN:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Warranty terms text too long")
        defect_desc = defect_desc.strip()
        if len(defect_desc) == 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Defect description is empty")
        if len(defect_desc) > MAX_TEXT_LEN:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Defect description too long")
        evidence_text = evidence_text.strip()
        if len(evidence_text) > MAX_TEXT_LEN:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Evidence text too long")

        if len(warranty_terms_url) == 0 and len(warranty_terms_text) == 0:
            raise gl.vm.UserError(
                f"{ERROR_EXPECTED} Provide warranty terms URL and/or text"
            )
        if len(evidence_url) == 0 and len(evidence_text) == 0:
            raise gl.vm.UserError(
                f"{ERROR_EXPECTED} Provide evidence URL and/or text"
            )

        claim_id = f"claim_{int(self.claim_count)}"
        claim = Claim(
            id=claim_id,
            claimant=gl.message.sender_address,
            product_desc=product_desc,
            purchase_date=purchase_date,
            warranty_terms_url=warranty_terms_url,
            warranty_terms_text=warranty_terms_text,
            defect_desc=defect_desc,
            evidence_url=evidence_url,
            evidence_text=evidence_text,
            status="OPEN",
            verdict="",
            coverage_score=u256(0),
            reasoning="",
            created_ts=self._now(),
            decided_ts=u256(0),
        )
        self.claims[claim_id] = claim
        self.claim_ids.append(claim_id)
        self.claim_count = self.claim_count + u256(1)
        return claim_id

    # ------------------------------------------------------------------
    # Adjudicate a warranty claim by consensus
    # ------------------------------------------------------------------
    @gl.public.write
    def decide_claim(self, claim_id: str) -> dict:
        claim = self._get_claim(claim_id)
        if claim.status != "OPEN":
            raise gl.vm.UserError(
                f"{ERROR_EXPECTED} Claim is not open: {claim.status}"
            )

        warranty_terms_url = claim.warranty_terms_url
        warranty_terms_text = claim.warranty_terms_text
        evidence_url = claim.evidence_url
        evidence_text = claim.evidence_text
        product_desc = claim.product_desc
        purchase_date = claim.purchase_date
        defect_desc = claim.defect_desc

        def leader_fn() -> dict:
            terms_parts = []
            if len(warranty_terms_url) > 0:
                terms_parts.append(self._fetch_page(warranty_terms_url))
            if len(warranty_terms_text) > 0:
                terms_parts.append(warranty_terms_text)
            terms_material = "\n\n".join(terms_parts)

            evidence_parts = []
            if len(evidence_url) > 0:
                evidence_parts.append(self._fetch_page(evidence_url))
            if len(evidence_text) > 0:
                evidence_parts.append(evidence_text)
            evidence_material = "\n\n".join(evidence_parts)

            prompt = f"""You are adjudicating a product warranty claim. Judge ONLY from the warranty terms and the evidence below; do not assume facts that are not in them. Decide whether the reported defect is covered under the stated warranty terms: COVERED (the defect is a manufacturing or material fault the warranty covers, and the claim is within the warranty period and conditions), NOT_COVERED (the defect is excluded by the warranty terms, caused by misuse or accidental damage, or outside the warranty period), or INSUFFICIENT_EVIDENCE (the terms and evidence do not let you tell whether the defect is covered - say what is missing). Give a coverage_score 0-100 for how strongly the defect is covered (100 = clearly covered, 0 = clearly not covered) that matches the verdict, and a short reasoning. Respond with JSON only, nothing else:
{{"verdict": "<COVERED|NOT_COVERED|INSUFFICIENT_EVIDENCE>", "coverage_score": <0-100>, "reasoning": "<one or two sentences>"}}
Product: {product_desc}
Purchase date: {purchase_date}
Defect: {defect_desc}
Warranty terms:
{terms_material}
Evidence:
{evidence_material}"""
            raw = gl.nondet.exec_prompt(prompt, response_format="json")
            return self._parse_adjudication(raw)

        def validator_fn(leaders_res: gl.vm.Result) -> bool:
            if not isinstance(leaders_res, gl.vm.Return):
                return self._handle_leader_error(leaders_res, leader_fn)
            try:
                mine = leader_fn()
            except gl.vm.UserError:
                return False
            except Exception:
                return False
            leader_data = leaders_res.calldata
            if not isinstance(leader_data, dict):
                return False
            # Agreement rule: the verdict must match EXACTLY and the
            # coverage score must agree within +/-15 points.
            # Reasoning may differ.
            if leader_data.get("verdict") != mine.get("verdict"):
                return False
            leader_score = leader_data.get("coverage_score")
            mine_score = mine.get("coverage_score")
            if leader_score is None or mine_score is None:
                return False
            if abs(int(leader_score) - int(mine_score)) > 15:
                return False
            return True

        result = gl.vm.run_nondet(leader_fn, validator_fn)

        claim.verdict = result["verdict"]
        claim.coverage_score = u256(result["coverage_score"])
        claim.reasoning = result["reasoning"]
        claim.status = "DECIDED"
        claim.decided_ts = self._now()
        self.claims[claim_id] = claim
        return {
            "verdict": claim.verdict,
            "coverage_score": claim.coverage_score,
            "reasoning": claim.reasoning,
        }

    # ------------------------------------------------------------------
    # Contract owner closes a claim (OPEN or DECIDED)
    # ------------------------------------------------------------------
    @gl.public.write
    def close_claim(self, claim_id: str) -> None:
        claim = self._get_claim(claim_id)
        if gl.message.sender_address != self.owner:
            raise gl.vm.UserError(
                f"{ERROR_EXPECTED} Only the owner can close a claim"
            )
        if claim.status == "CLOSED":
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Claim is already closed")
        if claim.status == "WITHDRAWN":
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Claim was withdrawn")

        claim.status = "CLOSED"
        self.claims[claim_id] = claim

    # ------------------------------------------------------------------
    # The claimant withdraws their own open claim
    # ------------------------------------------------------------------
    @gl.public.write
    def withdraw_claim(self, claim_id: str) -> None:
        claim = self._get_claim(claim_id)
        if gl.message.sender_address != claim.claimant:
            raise gl.vm.UserError(
                f"{ERROR_EXPECTED} Only the claimant can withdraw a claim"
            )
        if claim.status != "OPEN":
            raise gl.vm.UserError(
                f"{ERROR_EXPECTED} Only an open claim can be withdrawn: {claim.status}"
            )

        claim.status = "WITHDRAWN"
        self.claims[claim_id] = claim

    # ------------------------------------------------------------------
    # Views
    # ------------------------------------------------------------------
    @gl.public.view
    def get_claim(self, claim_id: str) -> dict:
        return self._claim_to_dict(self._get_claim(claim_id))

    @gl.public.view
    def list_claims(self) -> dict:
        return {
            "claims": [
                self._claim_to_dict(self.claims[cid]) for cid in self.claim_ids
            ]
        }

    @gl.public.view
    def get_claim_count(self) -> u256:
        return self.claim_count
