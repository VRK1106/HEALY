"""All settings come from the environment. Missing keys switch features off, never crash."""
import os
from dataclasses import dataclass, field


def _num(name: str, default: float) -> float:
    value = os.getenv(name, "").strip()
    return float(value) if value else default


def _str(name: str, default: str = "") -> str:
    return os.getenv(name, "").strip() or default


@dataclass
class Settings:
    project: str = "sentinel-demo"
    app_network: str = "sentinel-demo_app_net"
    quarantine_network: str = "sentinel-demo_quarantine_net"
    project_dir: str = field(default_factory=lambda: _str("PROJECT_DIR", "/project"))
    data_dir: str = field(default_factory=lambda: _str("DATA_DIR", "data"))
    gateway_url: str = field(default_factory=lambda: _str("GATEWAY_URL", "http://gateway:8000"))
    postgres_admin_url: str = field(default_factory=lambda: _str(
        "POSTGRES_ADMIN_URL", "postgresql://postgres:postgres@postgres:5432/shop"))
    redis_host: str = field(default_factory=lambda: _str("REDIS_HOST", "redis"))
    canary_url: str = field(default_factory=lambda: _str("CANARY_URL", "http://canary:8000"))
    canary_chaos_token: str = field(default_factory=lambda: _str("CHAOS_TOKEN"))
    render_api_key: str = field(default_factory=lambda: _str("RENDER_API_KEY"))
    render_canary_id: str = field(default_factory=lambda: _str("RENDER_CANARY_ID"))
    control_url: str = field(default_factory=lambda: _str("CONTROL_URL"))
    control_token: str = field(default_factory=lambda: _str("CONTROL_TOKEN"))
    telegram_token: str = field(default_factory=lambda: _str("TELEGRAM_BOT_TOKEN"))
    telegram_allowed: str = field(default_factory=lambda: _str("TELEGRAM_ALLOWED_IDS"))
    telegram_api: str = field(default_factory=lambda: _str("TELEGRAM_API", "https://api.telegram.org"))
    ollama_url: str = field(default_factory=lambda: _str("OLLAMA_URL", "http://host.docker.internal:11434"))
    triage_model: str = field(default_factory=lambda: _str("OLLAMA_TRIAGE_MODEL", "qwen3.5:4b"))
    local_rca_model: str = field(default_factory=lambda: _str("OLLAMA_RCA_MODEL", "qwen3.5:9b"))
    embed_model: str = field(default_factory=lambda: _str("OLLAMA_EMBED_MODEL", "nomic-embed-text"))
    llm_mode: str = field(default_factory=lambda: _str("LLM_MODE", "auto"))  # auto | rules
    groq_key: str = field(default_factory=lambda: _str("GROQ_API_KEY"))
    adaption_key: str = field(default_factory=lambda: _str("ADAPTION_API_KEY"))
    openrouter_key: str = field(default_factory=lambda: _str("OPENROUTER_API_KEY"))
    nim_key: str = field(default_factory=lambda: _str("NVIDIA_NIM_API_KEY"))
    run_mode: str = field(default_factory=lambda: _str("RUN_MODE", "Autonomous"))
    sample_s: float = field(default_factory=lambda: _num("SAMPLE_SECONDS", 5))
    settle_s: float = field(default_factory=lambda: _num("SETTLE_SECONDS", 15))
    soak_s: float = field(default_factory=lambda: _num("SOAK_SECONDS", 60))
    backoff_s: float = field(default_factory=lambda: _num("BACKOFF_SECONDS", 10))
    approval_ttl_s: float = field(default_factory=lambda: _num("APPROVAL_TTL_SECONDS", 300))
    warmup_s: float = field(default_factory=lambda: _num("LOG_WARMUP_SECONDS", 60))


MAX_ATTEMPTS = 3
STATEFUL = {"postgres"}                 # redis is a cache plus flags here, not a system of record
USER_FACING = {"gateway", "cloud-canary"}
CLOUD_SERVICE = "cloud-canary"
APP_SERVICES = ("gateway", "orders", "inventory", "postgres", "redis")
METRIC_SERVICES = ("gateway", "orders", "inventory")
