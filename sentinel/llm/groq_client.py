"""OpenAI-compatible chat, used for Groq, OpenRouter and NVIDIA NIM."""
import httpx

TIMEOUT_S = 20


class OpenAICompatible:
    def __init__(self, base_url: str, key: str, transport=None):
        self.http = httpx.Client(base_url=base_url, timeout=TIMEOUT_S, transport=transport,
                                 headers={"Authorization": f"Bearer {key}"})

    def chat(self, model: str, system: str, user: str, schema=None, temperature: float = 0.1):
        body = {"model": model, "temperature": temperature, "max_tokens": 1200,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if schema:
            body["response_format"] = {"type": "json_object"}
        data = self.http.post("/chat/completions", json=body).raise_for_status().json()
        usage = data.get("usage") or {}
        return (data["choices"][0]["message"]["content"], usage.get("prompt_tokens", 0),
                usage.get("completion_tokens", 0))

    def guard(self, model: str, text: str) -> bool:
        """Prompt Guard answers with a malicious-probability or a label."""
        answer = self.chat(model, "", text)[0].strip().lower()
        try:
            return float(answer) > 0.5
        except ValueError:
            return answer.startswith(("malicious", "injection", "jailbreak", "label_1"))
