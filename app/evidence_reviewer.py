import json
import requests

from app.ai_matcher import OLLAMA_URL, MODEL


def review_claim(claim, evidence):
    """Independently assess whether quoted evidence supports a claim."""

    system_message = """
You are a strict evidence auditor.

Assess ONLY whether the supplied evidence supports the claim.

Do not use outside knowledge, assumptions, or the job description.

Classify the relationship as:
- SUPPORTED: The quotation directly establishes the claim.
- TRANSFERABLE: The quotation establishes related experience,
  but not the exact responsibility claimed.
- UNSUPPORTED: The quotation does not establish the claim.

Examples:
- Vendor coordination does not prove client portfolio ownership.
- IT budget management does not prove SLA ownership.
- Infrastructure administration does not prove dashboard management.
- System monitoring does not prove client account health monitoring.
- Using Track-It, Zoho, and Freshdesk directly supports experience
  with those named tools.

STRICT CLASSIFICATION BOUNDARIES:

1. Evaluate the CLAIM AS WRITTEN, not whether the candidate
   could potentially perform the responsibility.
2. If the claim says the candidate HAS performed a specific
   responsibility, but the evidence does not establish it,
   classify UNSUPPORTED.
3. Use TRANSFERABLE only when the claim itself accurately
   describes a related skill or its potential application,
   without asserting undocumented direct experience.
4. Vendor coordination does not establish management of
   external client portfolios.
5. Budget ownership does not establish management of
   client SLAs or SOWs.
6. Technical monitoring does not establish account-health
   monitoring or ownership of client-health plans.
7. A quotation about a related activity is not sufficient
   evidence for a more specific responsibility.
8. Do not use TRANSFERABLE to excuse an unsupported claim
   of direct experience.
9. When uncertain whether evidence establishes a claimed
   responsibility, classify UNSUPPORTED.

Return only JSON:
{"classification":"SUPPORTED","reason":"Brief factual explanation"}
"""

    user_message = (
        "CLAIM:\n" + claim +
        "\n\nQUOTED EVIDENCE:\n" + evidence
    )

    response = requests.post(
        OLLAMA_URL,
        json={
            "model": MODEL,
            "stream": False,
            "format": "json",
            "options": {
                "temperature": 0,
                "num_ctx": 4096
            },
            "messages": [
                {"role": "system", "content": system_message},
                {"role": "user", "content": user_message}
            ]
        },
        timeout=240
    )
    response.raise_for_status()

    result = json.loads(response.json()["message"]["content"])
    classification = result.get("classification", "UNSUPPORTED")

    if classification not in (
        "SUPPORTED", "TRANSFERABLE", "UNSUPPORTED"
    ):
        classification = "UNSUPPORTED"

    # Prevent related vendor experience from being treated as
    # proof of direct external client portfolio ownership.
    claim_lower = claim.casefold()
    evidence_lower = evidence.casefold()

    portfolio_claim = (
        "portfolio" in claim_lower
        and "client" in claim_lower
        and any(word in claim_lower for word in (
            "managed", "manage", "owned", "ownership"
        ))
    )

    explicit_portfolio_evidence = (
        "client" in evidence_lower
        and "portfolio" in evidence_lower
        and any(word in evidence_lower for word in (
            "managed", "manage", "owned", "ownership"
        ))
    )

    if portfolio_claim and not explicit_portfolio_evidence:
        classification = "UNSUPPORTED"
        result["reason"] = (
            "The quotation does not explicitly establish "
            "management or ownership of an external client portfolio."
        )


    # Additional safeguards for undocumented client responsibilities.
    # These rules supplement the AI review rather than replacing it.
    import re

    def mentions(text, pattern):
        return re.search(pattern, text, re.IGNORECASE) is not None

    client_health_claim = (
        mentions(claim, r"client.{0,25}health|account.{0,25}health")
        and mentions(
            claim,
            r"plan|strateg|own|manag|develop|build|monitor"
        )
    )

    explicit_client_health_evidence = (
        mentions(evidence, r"client.{0,25}health|account.{0,25}health")
        and mentions(
            evidence,
            r"plan|strateg|own|manag|develop|build|monitor"
        )
    )

    client_sla_claim = (
        mentions(claim, r"\bSLA\b|\bSOW\b|service.level.agreement")
        and mentions(
            claim,
            r"client|customer|expectation|deliver|manage|align|own"
        )
    )

    explicit_sla_evidence = mentions(
        evidence,
        r"\bSLA\b|\bSOW\b|service.level.agreement"
    )

    if client_health_claim and not explicit_client_health_evidence:
        classification = "UNSUPPORTED"
        result["reason"] = (
            "The quotation does not establish formal client or "
            "account health planning or management."
        )

    if client_sla_claim and not explicit_sla_evidence:
        classification = "UNSUPPORTED"
        result["reason"] = (
            "The quotation does not establish direct experience "
            "with SLAs, SOWs, or service-level agreements."
        )

    return {
        "classification": classification,
        "reason": str(result.get("reason", "No explanation provided"))
    }
