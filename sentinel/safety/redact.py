"""Local redaction before anything leaves the laptop. Pseudonyms stay consistent for correlation."""
import re

PATTERNS = (
    ("JWT", re.compile(r"eyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]{5,}")),
    ("TOKEN", re.compile(r"(?i)(?<=bearer )[\w.~+/=-]{8,}")),
    ("SECRET", re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)")),
    ("KEY", re.compile(r"\b(?:sk|gsk|rnd|pk|ghp|xox[bap])[-_][A-Za-z0-9_-]{12,}\b|\bAKIA[0-9A-Z]{16}\b"
                       r"|\b\d{6,10}:[A-Za-z0-9_-]{30,}\b")),
    ("SECRET", re.compile(r"(?i)(?<=password=)[^\s&\"']+|(?<=api_key=)[^\s&\"']+|(?<=secret=)[^\s&\"']+")),
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    ("IP", re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")),
)


class Redactor:
    def __init__(self):
        self.names: dict[tuple[str, str], str] = {}
        self.counts: dict[str, int] = {}

    def _swap(self, kind: str, match: re.Match) -> str:
        key = (kind, match.group(0))
        if key not in self.names:
            self.counts[kind] = self.counts.get(kind, 0) + 1
            self.names[key] = f"<{kind}_{self.counts[kind]}>"
        return self.names[key]

    def text(self, value: str) -> str:
        for kind, pattern in PATTERNS:
            value = pattern.sub(lambda m, k=kind: self._swap(k, m), value)
        return value

    def deep(self, value):
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {k: self.deep(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.deep(v) for v in value]
        return value
