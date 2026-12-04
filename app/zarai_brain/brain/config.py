"""Settings from the environment, with local.env (next to app.py) loaded first.

SDS CON-5: the model must be self-hosted. LLM_BASE_URL points at any
OpenAI-compatible server you run yourself: Ollama (default), vLLM,
llama.cpp server or LM Studio. No paid API keys are needed or used.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # zarai_brain/
REPO = ROOT.parent  # the Flutter repo


def _load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)  # real environment wins


def _f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    llm_base_url: str = "http://localhost:11434/v1"
    llm_model: str = "qwen3:8b"
    llm_api_key: str = "ollama"  # local servers ignore it; the client needs a value
    llm_timeout_s: float = 25.0
    llm_temperature: float = 0.2
    llm_max_tokens: int = 700
    # Off, the service answers from retrieval only (extractive), which is
    # still grounded and fast: useful on a laptop without a GPU.
    llm_enabled: bool = True
    brain_key: str = ""  # shared secret with the backend proxy / app (X-Brain-Key)
    embed_model: str = ""  # e.g. intfloat/multilingual-e5-small; empty = BM25 only
    knowledge_dir: Path = ROOT / "knowledge"
    calendar_path: Path = REPO / "assets" / "crop_advisory" / "crop_calendar.json"
    disease_rules_path: Path = REPO / "assets" / "disease_context" / "disease_weather_rules.json"
    cache_dir: Path = ROOT / ".cache"
    top_k: int = 6
    max_answer_words: int = 150  # SDS FR3.3
    allowed_origins: list[str] = field(default_factory=lambda: ["*"])


def load_settings() -> Settings:
    _load_env_file(ROOT / "local.env")
    env = os.environ
    return Settings(
        llm_base_url=env.get("LLM_BASE_URL", Settings.llm_base_url).rstrip("/"),
        llm_model=env.get("LLM_MODEL", Settings.llm_model),
        llm_api_key=env.get("LLM_API_KEY", Settings.llm_api_key) or "none",
        llm_timeout_s=_f("LLM_TIMEOUT_S", Settings.llm_timeout_s),
        llm_temperature=_f("LLM_TEMPERATURE", Settings.llm_temperature),
        llm_max_tokens=int(_f("LLM_MAX_TOKENS", Settings.llm_max_tokens)),
        llm_enabled=env.get("LLM_ENABLED", "1").strip().lower() not in {"0", "false", "no", "off"},
        brain_key=env.get("BRAIN_KEY", ""),
        embed_model=env.get("EMBED_MODEL", ""),
        knowledge_dir=Path(env.get("KNOWLEDGE_DIR", Settings.knowledge_dir)),
        calendar_path=Path(env.get("CROP_CALENDAR", Settings.calendar_path)),
        disease_rules_path=Path(env.get("DISEASE_RULES", Settings.disease_rules_path)),
        cache_dir=Path(env.get("CACHE_DIR", Settings.cache_dir)),
        top_k=int(_f("TOP_K", Settings.top_k)),
        allowed_origins=[o.strip() for o in env.get("ALLOWED_ORIGINS", "*").split(",") if o.strip()],
    )
