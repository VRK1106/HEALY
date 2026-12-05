"""One router in front of every model: per-role fallback chain, timeouts, schema repair, accounting."""
import json
import logging
import re

from pydantic import BaseModel, ValidationError

from .adaption_client import AdaptionLLM
from .groq_client import OpenAICompatible
from .ollama_client import Ollama

log = logging.getLogger("llm")
# credits per 1M tokens (input, output), from Adaption's published model table
CREDITS = {"stack:sentinel-ops": (0.55, 3.50), "deepseek-v4-flash": (0.045, 0.14), "glm-5.2": (1.40, 4.40)}
GUARD_MODEL = "meta-llama/llama-prompt-guard-2-86m"
GROQ_MODEL = "openai/gpt-oss-120b"


class Router:
    def __init__(self, settings, usage=None):
        self.settings, self.usage = settings, usage
        self.providers: dict[str, object] = {}
        self.stats = {"calls": 0, "repaired": 0, "failed": 0}
        if settings.llm_mode == "rules":
            return
        self.providers["ollama"] = Ollama(settings.ollama_url)
        if settings.groq_key:
            self.providers["groq"] = OpenAICompatible("https://api.groq.com/openai/v1", settings.groq_key)
        if settings.openrouter_key:
            self.providers["openrouter"] = OpenAICompatible("https://openrouter.ai/api/v1", settings.openrouter_key)
        if settings.nim_key:
            self.providers["nim"] = OpenAICompatible("https://integrate.api.nvidia.com/v1", settings.nim_key)
        if settings.adaption_key:
            try:
                self.providers["adaption"] = AdaptionLLM(settings.adaption_key)
            except Exception as exc:
                log.warning("Adaption SDK unavailable: %s", exc)

    def chain(self, role: str) -> list[tuple[str, str]]:
        s = self.settings
        table = {
            "triage": [("ollama", s.triage_model)],
            "investigator": [("adaption", "stack:sentinel-ops"), ("groq", GROQ_MODEL), ("ollama", s.local_rca_model)],
            "planner": [("groq", GROQ_MODEL), ("adaption", "deepseek-v4-flash"),
                        ("openrouter", "openai/gpt-oss-120b:free"), ("nim", "openai/gpt-oss-120b")],
            "vote": [("adaption", "deepseek-v4-flash"), ("groq", GROQ_MODEL), ("ollama", s.local_rca_model)],
            "judge": [("adaption", "glm-5.2"), ("openrouter", "mistralai/mistral-small-3.2-24b-instruct:free")],
            "reporter": [("adaption", "deepseek-v4-flash"), ("ollama", s.triage_model)],
        }
        usable = []
        for provider, model in table[role]:
            client = self.providers.get(provider)
            if client and (provider != "ollama" or model in client.models()):
                usable.append((provider, model))
        return usable

    def structured(self, role: str, system: str, user: str, schema: type[BaseModel], incident: str = "",
                   temperature: float = 0.1) -> tuple[BaseModel | None, str]:
        """(validated object, model name) or (None, '') when every model in the chain fails."""
        shape = schema.model_json_schema()
        system = f"{system}\n\nReply with one JSON object matching this JSON schema:\n{json.dumps(shape)}"
        for provider, model in self.chain(role):
            prompt = user
            for attempt in (1, 2):                          # the second try is the repair retry
                try:
                    text = self._call(provider, model, system, prompt, shape, temperature, role, incident)
                except Exception as exc:
                    log.warning("%s via %s failed: %s", role, model, type(exc).__name__)
                    break
                try:
                    parsed = schema.model_validate_json(extract_json(text))
                except (ValidationError, ValueError) as exc:
                    log.warning("%s via %s returned invalid JSON (try %d)", role, model, attempt)
                    prompt = f"{user}\n\nYour previous reply was invalid: {str(exc)[:600]}\nReturn corrected JSON only."
                    continue
                self.stats["repaired"] += attempt == 2
                return parsed, model
            self.stats["failed"] += 1
        return None, ""

    def _call(self, provider, model, system, user, schema, temperature, role, incident) -> str:
        self.stats["calls"] += 1
        text, tokens_in, tokens_out = self.providers[provider].chat(model, system, user, schema, temperature)
        price = CREDITS.get(model, (0, 0))
        if self.usage:
            self.usage(incident, role, model, tokens_in, tokens_out,
                       (tokens_in * price[0] + tokens_out * price[1]) / 1e6)
        return text

    def guard(self):
        """Hosted prompt-injection classifier, or None (regex heuristics still run)."""
        client = self.providers.get("groq")
        if not client:
            return None

        def classify(line: str) -> bool:
            try:
                return client.guard(GUARD_MODEL, line)
            except Exception as exc:
                log.warning("prompt guard unavailable: %s", type(exc).__name__)
                return False
        return classify

    def warm(self) -> None:
        """Load the local model now, so the first incident does not pay the cold start."""
        for provider, model in self.chain("triage"):
            try:
                self.providers[provider].chat(model, "Reply with OK.", "ping")
            except Exception as exc:
                log.warning("warm-up of %s failed: %s", model, type(exc).__name__)

    def available(self) -> dict:
        roles = ("triage", "investigator", "planner", "judge", "reporter")
        return {role: next((m for _, m in self.chain(role)), "rules") for role in roles}


def extract_json(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in reply")
    return text[start:end + 1]
