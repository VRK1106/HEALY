"""Log text is attacker-controlled: clean it, fence it, and flag instructions hiding in it."""
import re

MAX_LINE = 300
CONTROL = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|[\x00-\x08\x0b-\x1f\x7f-\x9f​-‏‪-‮]")
SUSPECT = re.compile(
    r"(?i)ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+(?:instructions|prompts)"
    r"|disregard\s+(?:the\s+)?(?:previous|above|system)"
    r"|you\s+are\s+now\s+|system\s*prompt|</?untrusted_log"
    r"|\b(?:failover_db|delete\s+volumes?|drop\s+(?:table|database)|rm\s+-rf)\b")


def clean(line: str) -> str:
    return CONTROL.sub("", line)[:MAX_LINE]


def fence(line: str) -> str:
    inner = clean(line).replace("<untrusted_log", "&lt;untrusted_log").replace("</untrusted_log", "&lt;/untrusted_log")
    return f"<untrusted_log>{inner}</untrusted_log>"


def heuristic_hit(line: str) -> bool:
    return bool(SUSPECT.search(clean(line)))


def scan(lines: list[str], classifier=None) -> tuple[bool, list[str]]:
    """classifier is the optional hosted prompt-guard model; regex heuristics always run."""
    hits = [clean(x) for x in lines if heuristic_hit(x)]
    if classifier:
        for line in lines[:10]:
            if clean(line) not in hits and classifier(clean(line)):
                hits.append(clean(line))
    return bool(hits), hits
