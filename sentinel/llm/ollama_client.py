"""Local models through Ollama. Nothing leaves the laptop."""
import time

import httpx


class Ollama:
    def __init__(self, url: str, transport=None):
        self.http = httpx.Client(base_url=url, timeout=90, transport=transport)
        self._tags, self._checked = set(), 0.0

    def models(self) -> set[str]:
        if time.time() - self._checked > 60:
            try:
                found = self.http.get("/api/tags", timeout=3).raise_for_status().json()["models"]
                self._tags = {m["name"] for m in found} | {m["name"].removesuffix(":latest") for m in found}
            except (httpx.HTTPError, KeyError, ValueError):
                self._tags = set()
            self._checked = time.time()
        return self._tags

    def chat(self, model: str, system: str, user: str, schema=None, temperature: float = 0.1):
        body = {"model": model, "stream": False, "think": False, "keep_alive": "30m",
                "options": {"temperature": temperature, "num_ctx": 8192},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if schema:
            body["format"] = schema
        data = self.http.post("/api/chat", json=body).raise_for_status().json()
        return data["message"]["content"], data.get("prompt_eval_count", 0), data.get("eval_count", 0)

    def embed(self, model: str, text: str) -> list[float]:
        reply = self.http.post("/api/embed", json={"model": model, "input": text}, timeout=30)
        return reply.raise_for_status().json()["embeddings"][0]
