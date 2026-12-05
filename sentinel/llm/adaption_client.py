"""Adaption Inference Stacks through the official SDK. The API host is left to the SDK."""


class AdaptionLLM:
    def __init__(self, key: str, client=None):
        if client is None:
            from adaption import Adaption
            client = Adaption(api_key=key, timeout=20, max_retries=1)
        self.client = client

    def chat(self, model: str, system: str, user: str, schema=None, temperature: float = 0.1):
        reply = self.client.responses.create(model=model, instructions=system, input=user)
        usage = getattr(reply, "usage", None)
        return (reply.output_text, getattr(usage, "input_tokens", 0) or 0,
                getattr(usage, "output_tokens", 0) or 0)
