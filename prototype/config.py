"""Budget, tool limits and .env-driven LLM configuration (draft §4 §5 §7)."""
import os
from dataclasses import dataclass, field


@dataclass
class BudgetConfig:
    max_rounds: int = 30
    max_total_tokens: int = 200_000
    deadline_seconds: float = 600.0
    reserve_rounds: int = 1  # room reserved for the final submission
    empty_reply_limit: int = 2  # consecutive empty model replies before wrap-up
    # context window and the input/output split (draft §4 压缩时机与输出额度)
    context_window: int = 0      # 0 = ask the server; falls back to DEFAULT_CONTEXT_WINDOW
    compress_threshold: float = 0.75  # compress when used > window * threshold
    max_output_tokens: int = 4096     # per-request output cap
    min_output_tokens: int = 512      # floor, so a request never has zero room
    output_margin: int = 512          # headroom kept below the window
    # per-package evidence memory (draft §4 单包证据记忆): extraction calls are
    # capped and counted against max_total_tokens; failures degrade silently
    memory_extract_limit: int = 8
    # draft §4 提取攒批: accumulate new-read lines, flush at this threshold or
    # before compression / wrap-up (whichever comes first)
    memory_flush_lines: int = 120


# used when neither the server nor the caller reports a context window
DEFAULT_CONTEXT_WINDOW = 16000


@dataclass
class ToolLimits:
    read_max_lines: int = 200
    read_max_chars: int = 8000
    line_segment_chars: int = 500
    search_page: int = 50
    list_page: int = 200
    tree_max_entries: int = 100  # prescan directory display cap


DEFAULT_BUDGET = BudgetConfig()
DEFAULT_LIMITS = ToolLimits()


# ---------------------------------------------------------------- .env loading

def load_dotenv(path: str | None = None) -> dict[str, str]:
    """Minimal stdlib .env parser. Values are NOT exported to os.environ by default
    (explicit is better); callers use the returned dict."""
    if path is None:
        path = os.path.join(os.path.dirname(os.path.realpath(__file__)), ".env")
    values: dict[str, str] = {}
    if not os.path.exists(path):
        return values
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key:
                values[key] = value
    return values


@dataclass
class LLMConfig:
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    # optional local source IP to bind (bypasses TUN proxy that blackholes the target net)
    source_ip: str = ""

    def complete(self) -> bool:
        return bool(self.base_url and self.api_key and self.model)


def _llm_config(values: dict[str, str], prefix: str) -> LLMConfig:
    return LLMConfig(
        base_url=values.get(f"{prefix}_BASE_URL", "").strip(),
        api_key=values.get(f"{prefix}_API_KEY", "").strip(),
        model=values.get(f"{prefix}_MODEL", "").strip(),
        source_ip=values.get(f"{prefix}_SOURCE_IP", "").strip(),
    )


def audit_llm_config(path: str | None = None) -> LLMConfig:
    """Formal audit-model config. Empty until the user provides it (plan decision 3)."""
    return _llm_config(load_dotenv(path), "AUDIT_LLM")


def redteam_llm_config(path: str | None = None) -> LLMConfig:
    """Unguarded red-team API: stored for fallback only, never wired into auditing
    (plan decision 1). Connectivity smoke requires explicit user confirmation."""
    return _llm_config(load_dotenv(path), "REDTEAM_LLM")
