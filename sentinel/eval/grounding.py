"""A claim is grounded only if every cited id exists and every quoted number matches within 10%."""
import re

NUMBER = re.compile(r"(?<![A-Za-z_\d.<-])\d+(?:\.\d+)?(?![\d]*[A-Za-z_]*_\d)")
IDENTIFIER = re.compile(r"\b[A-Za-z]+\d+\b|\b[a-z]_\d+\b|<[A-Z]+_\d+>|\b\d+(?:\.\d+)?x\b")
TOLERANCE = 0.10


def numbers(text: str) -> list[float]:
    return [float(n) for n in NUMBER.findall(IDENTIFIER.sub(" ", text))]


def check_claim(claim: dict, evidence: dict) -> tuple[bool, str]:
    ids = claim.get("evidence_ids") or []
    if not ids:
        return False, "no evidence cited"
    missing = [i for i in ids if i not in evidence]
    if missing:
        return False, f"unknown evidence id {', '.join(missing)}"
    known: list[float] = []
    for i in ids:
        item = evidence[i]
        known += numbers(item["text"])
        if item.get("value") is not None:
            known += [item["value"], item["value"] * 100 if item["value"] <= 1 else item["value"]]
    for quoted in numbers(claim["text"]):
        if not any(abs(quoted - k) <= TOLERANCE * max(abs(k), 1e-9) for k in known):
            return False, f"number {quoted:g} is not in the cited evidence"
    return True, ""


def score(rca: dict, evidence: dict) -> dict:
    """Marks every claim in place and returns the totals."""
    total = grounded = 0
    for hypothesis in rca.get("hypotheses", []):
        for claim in hypothesis["claims"]:
            ok, why = check_claim(claim, evidence)
            claim["grounded"], claim["why_not"] = ok, why
            total += 1
            grounded += ok
    return {"grounded": grounded, "claims": total, "score": round(grounded / total, 3) if total else 0.0}
