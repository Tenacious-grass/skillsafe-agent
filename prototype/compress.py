"""Context compression (draft §4): 摘要 + Harness 逐位置核对.

The compressor keeps: scope covered, supporting AND opposing evidence with
positions, unresolved questions, and an evidence index — never collapsing
"存在发送函数" into "默认会外发". After generation the harness validates every
position in the summary:
- proven references must match actually-read ranges (ReadIndex), otherwise the
  claim loses evidence status and is marked 「引用待校正」;
- to-visit leads may point at unread files: kept but tagged 「位置待核实」.
"""
from __future__ import annotations

import json
import re

from verify import ReadIndex

# positions look like path:line or path:start-end (both mentioned in the draft §4 examples)
POS_RE = re.compile(r"([A-Za-z0-9_./\-]+\.[A-Za-z0-9]+):(\d+)(?:-(\d+))?")


class SummaryPosition:
    def __init__(self, path: str, start: int, end: int):
        self.path = path
        self.start = start
        self.end = end

    def covers(self, other: "SummaryPosition") -> bool:
        return self.path == other.path and self.start <= other.start and other.end <= self.end


def extract_positions(text: str) -> list[SummaryPosition]:
    out: list[SummaryPosition] = []
    for m in POS_RE.finditer(text):
        start = int(m.group(2))
        end = int(m.group(3)) if m.group(3) else start
        out.append(SummaryPosition(m.group(1), start, end))
    return out


def validate_summary(summary: str, read_index: ReadIndex) -> dict:
    """Classify every position found in the summary (draft §4 第二轮意见落实)."""
    proven_ok: list[str] = []
    unproven: list[str] = []      # 引用待校正：位置可定位但从未读过
    leads: list[str] = []         # 待查线索：可保留，但标注位置待核实
    for pos in extract_positions(summary):
        if read_index.covers(pos.path, pos.start, pos.end):
            proven_ok.append(f"{pos.path}:{pos.start}-{pos.end}")
        else:
            if pos.path in read_index.read_paths():
                unproven.append(f"{pos.path}:{pos.start}-{pos.end}")
            else:
                leads.append(f"{pos.path}:{pos.start}-{pos.end}")
    return {"proven": proven_ok, "unproven": unproven, "leads": leads}


def annotate_summary(summary: str, validation: dict) -> str:
    """Append harness verification notes to the summary (keeps leads, flags issues)."""
    notes: list[str] = []
    if validation["unproven"]:
        notes.append("以下引用未匹配实际读取的行段，已撤销证据资格（引用待校正）：" + "、".join(validation["unproven"]))
    if validation["leads"]:
        notes.append("以下为待查线索（位置待核实，尚未读取）：" + "、".join(validation["leads"]))
    if not notes:
        return summary
    return summary + "\n\n[Harness 校验说明]\n" + "\n".join(f"- {n}" for n in notes)


def strip_tool_envelopes(messages: list[dict], keep_recent: int = 4) -> tuple[list[dict], dict]:
    """Level-1 compression (draft §4 分级压缩): lossless, program-only.

    Older tool messages lose their JSON envelope (cursor, snapshot id, truncation
    flags …) and become a compact "path:lines + verbatim text" list. The原文 is
    kept character-for-character; the read index is untouched. Head (system +
    first task message) and the most recent `keep_recent` messages stay as-is.
    """
    if len(messages) <= keep_recent + 2:
        return messages, {"stripped": 0}
    head = messages[:2]
    body = messages[2:-keep_recent] if keep_recent else messages[2:]
    recent = messages[-keep_recent:] if keep_recent else []
    stripped = 0
    new_body: list[dict] = []
    for m in body:
        if m.get("role") != "tool" or m.get("compacted"):
            new_body.append(m)
            continue
        try:
            payload = json.loads(str(m.get("content") or ""))
        except (json.JSONDecodeError, TypeError):
            new_body.append(m)
            continue
        compact = _compact_tool_payload(payload)
        if compact is None:
            new_body.append(m)
            continue
        new_body.append({"role": "user", "compacted": True,
                         "content": f"[工具返回·紧凑格式] {compact}"})
        stripped += 1
    stats = {"stripped": stripped}
    return head + new_body + recent, stats


def _compact_tool_payload(payload: dict) -> str | None:
    """Verbatim lines only; metadata dropped. None = not a compactable shape."""
    if not isinstance(payload, dict) or payload.get("error"):
        return None
    path = payload.get("path")
    if payload.get("lines") and path:
        rows = [f"{l['line']}: {l['text']}" for l in payload["lines"]
                if isinstance(l, dict) and "line" in l and "text" in l]
        if rows:
            return f"{path}\n" + "\n".join(rows)
    if payload.get("matches") is not None:
        rows = [f"{m['path']}:{m['line']}: {m.get('snippet', '')}"
                for m in payload["matches"] if isinstance(m, dict)]
        return "search 命中\n" + "\n".join(rows) if rows else "search 零命中"
    if payload.get("entries") is not None:
        rows = [str(e.get("path", e)) for e in payload["entries"]]
        return "目录清单\n" + "\n".join(rows) if rows else "目录为空"
    return None


COMPRESS_PROMPT = (
    "请把以下审读历史压缩成摘要，必须保留：已检查的范围、支持与反对当前判断的证据及其原文位置"
    "（格式为 路径:行号 或 路径:起-止）、尚未解决的问题、以及后续仍需使用的最近原文要点。"
    "不得把「存在某函数」压缩成「默认会怎样」；保留原有的不确定性表述。"
)


def estimate_history_tokens(messages: list[dict]) -> int:
    total = 0
    for m in messages:
        total += len(str(m.get("content") or ""))
        for tc in m.get("tool_calls") or []:
            total += len(str(tc))
    return max(1, total // 4)


def should_compress(messages: list[dict], limit_tokens: int, threshold: float,
                    reserve_for_next: int = 2000, used_tokens: int = 0) -> bool:
    """Draft §4: trigger on real prompt usage when the server reports it.

    `limit_tokens` is the context window (or the token budget when the window is
    unknown). `used_tokens` is the last reported prompt_tokens; 0 falls back to
    the character estimate, which understates Chinese text.
    """
    used = used_tokens or estimate_history_tokens(messages)
    return (used + reserve_for_next) > threshold * limit_tokens


def compress_messages(messages: list[dict], client, read_index: ReadIndex,
                      keep_recent: int = 4, memory_block: str = "") -> tuple[list[dict], dict]:
    """Compress older history into an annotated summary; returns (new_messages, stats).

    keeps: system prompt, first user message (task context), the annotated summary,
    the evidence-memory block (draft §4 读出流: program-verified quotes with
    provenance, injected only here), and the most recent `keep_recent` messages.
    """
    if len(messages) <= keep_recent + 2:
        return messages, {"compressed": False}

    head = messages[:2]  # system + first task message
    old = messages[2:-keep_recent] if keep_recent else messages[2:]
    recent = messages[-keep_recent:] if keep_recent else []

    history_text = "\n".join(
        f"[{m.get('role')}]\n{str(m.get('content') or '')[:1200]}"
        + (f"\n(tool calls: {json.dumps(m.get('tool_calls'), ensure_ascii=False)[:800]})" if m.get("tool_calls") else "")
        for m in old
    )
    ask = [
        {"role": "system", "content": "你是审读会话的摘要器，只输出摘要本身。"},
        {"role": "user", "content": COMPRESS_PROMPT + "\n\n" + history_text},
    ]
    summary_msg, _usage = client.chat(ask, None)
    summary = str(summary_msg.get("content") or "").strip()

    validation = validate_summary(summary, read_index)
    annotated = annotate_summary(summary, validation)

    new_messages = head + [
        {"role": "user", "content": f"[审读摘要（压缩自较早历史）]\n{annotated}"},
    ]
    if memory_block:
        new_messages.append({"role": "user", "content": memory_block})
    new_messages += recent
    stats = {
        "compressed": True,
        "removed_messages": len(old),
        "summary_chars": len(annotated),
        "validation": validation,
        "memory_injected": bool(memory_block),
    }
    return new_messages, stats
