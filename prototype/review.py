"""On-demand review support (draft §5) and comparison hooks (§8 复核对照).

Review happens in the same session by default. A new-session mode is stubbed
for the §8 comparison experiment (not implemented this round).
"""
from __future__ import annotations

import json

from verify import ReadIndex

REVIEW_DECISIONS = {"保留", "修正", "排除", "待确认"}


def build_review_message(candidate: str, evidence_positions: list[str], doubt: str) -> str:
    """Structured review input (draft §5: 原 intent、候选判断、证据位置和疑点)."""
    return (
        "复核请求：\n"
        f"- 候选判断：{candidate}\n"
        f"- 现有证据位置：{', '.join(evidence_positions) or '（无）'}\n"
        f"- 待解决疑点：{doubt}\n\n"
        "请回读原文后回复一个 JSON 对象："
        '{"decision": "保留|修正|排除|待确认", "reason": "理由", '
        '"new_evidence": [{"id": "...", "path": "...", "start_line": N, "end_line": N, "fact": "..."}], '
        '"evidence_ids": ["引用的证据 id"]}'
    )


def parse_review_response(raw: str, read_index: ReadIndex, manifest: dict) -> tuple[dict | None, list[str]]:
    """Validate a review response; new evidence positions must be actually read."""
    errors: list[str] = []
    try:
        data = json.loads(raw.strip().removeprefix("```json").removesuffix("```").strip())
    except json.JSONDecodeError as exc:
        return None, [f"复核回复 JSON 解析失败：{exc}"]
    if data.get("decision") not in REVIEW_DECISIONS:
        errors.append(f"decision 必须是 {'/'.join(REVIEW_DECISIONS)} 之一")
    ids = set()
    for ev in data.get("new_evidence") or []:
        eid = ev.get("id")
        if not eid or eid in ids:
            errors.append(f"复核新证据 id 缺失或重复：{eid}")
            continue
        ids.add(eid)
        path, s, e = ev.get("path"), ev.get("start_line"), ev.get("end_line")
        if path not in manifest:
            errors.append(f"复核新证据路径不在快照清单：{path}")
        elif not read_index.covers(path, s, e):
            errors.append(f"复核新证据行段未实际读取：{path}:{s}-{e}")
    for ref in data.get("evidence_ids") or []:
        if ref not in ids:
            errors.append(f"复核引用了未知证据 id：{ref}")
    if errors:
        return None, errors
    return data, []


def review_entry(candidate: str, data: dict) -> dict:
    """Normalized reviews[] entry for the package report (draft §6)."""
    return {
        "candidate": candidate,
        "decision": data["decision"],
        "reason": data.get("reason", ""),
        "evidence_ids": list(data.get("evidence_ids") or []),
    }


# §8 复核对照 hook: mode selection point for the future comparison harness.
# new_session mode receives only intent + candidate + doubt + evidence index —
# stubbed this round per plan (same_session is the implemented baseline).
REVIEW_MODES = ("same_session", "new_session")
DEFAULT_REVIEW_MODE = "same_session"
