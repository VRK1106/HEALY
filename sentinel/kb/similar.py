"""Nearest past incidents and runbooks by cosine similarity."""
import json
import math

from .embed import embed


def cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    return dot / ((math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))) or 1.0)


def add(store, router, doc_id: str, kind: str, title: str, text: str, source: str) -> None:
    store.run("INSERT OR REPLACE INTO kb_docs VALUES (?,?,?,?,?,?)",
              (doc_id, kind, title, text, source, json.dumps(embed(text, router))))


def search(store, router, query: str, kind: str = "incident", top: int = 3) -> list[dict]:
    rows = store.query("SELECT * FROM kb_docs WHERE kind=?", (kind,))
    if not rows:
        return []
    vector = embed(query, router)
    scored = []
    for row in rows:
        stored = json.loads(row.pop("vector"))
        if len(stored) != len(vector):          # indexed with the other embedder
            stored = embed(row["text"], router)
        scored.append({**row, "similarity": round(cosine(vector, stored), 3)})
    return sorted(scored, key=lambda r: -r["similarity"])[:top]


def signature(record: dict) -> str:
    templates = " ".join(t["sample"] for t in record.get("templates", [])[:2])
    deltas = " ".join(f"{a['service']} {a['signal']}" for a in record["alerts"])
    return f"{record.get('root', '')} {record.get('symptom', '')} {templates} {deltas}"[:600]
