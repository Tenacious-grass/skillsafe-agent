"""Read-index and evidence verification (draft §4: 位置由程序核对；§5 收尾校验)."""
from __future__ import annotations

import re


class ReadIndex:
    """Tracks line segments actually returned to the model (read_file ranges + search hits)."""

    def __init__(self):
        self._ranges: dict[str, list[tuple[int, int]]] = {}

    def add(self, path: str, start: int, end: int) -> None:
        if start > end:
            return
        self._ranges.setdefault(path, []).append((start, end))

    def covers(self, path: str, start: int, end: int) -> bool:
        ranges = self._ranges.get(path, [])
        # merge for robust coverage check
        merged: list[tuple[int, int]] = []
        for s, e in sorted(ranges):
            if merged and s <= merged[-1][1] + 1:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))
        for s, e in merged:
            if s <= start and end <= e:
                return True
        return False

    def read_paths(self) -> list[str]:
        return sorted(self._ranges)

    def summary(self) -> dict:
        return {p: sorted(r) for p, r in sorted(self._ranges.items())}

    def coverage_key(self) -> tuple:
        """Merged ranges. Re-reading the same lines does not change the key."""
        items = []
        for path, ranges in sorted(self._ranges.items()):
            merged: list[tuple[int, int]] = []
            for start, end in sorted(ranges):
                if merged and start <= merged[-1][1] + 1:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], end))
                else:
                    merged.append((start, end))
            items.append((path, tuple(merged)))
        return tuple(items)

    def compact(self) -> list[str]:
        """Read ranges as "path:1-8,12" strings for partial (non-evidence) reporting."""
        out: list[str] = []
        for path, ranges in sorted(self._ranges.items()):
            merged: list[tuple[int, int]] = []
            for s, e in sorted(ranges):
                if merged and s <= merged[-1][1] + 1:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], e))
                else:
                    merged.append((s, e))
            spans = ", ".join(f"{s}-{e}" if s != e else str(s) for s, e in merged)
            out.append(f"{path}:{spans}")
        return out


ALLOWED_STOP_REASONS = {
    "complete": {"scope_complete"},
    "partial": {"missing_material", "no_progress", "budget_exhausted", "service_error", "invalid_output"},
    "failed": {
        "unreadable_package", "snapshot_mismatch", "service_error",
        "invalid_output", "budget_exhausted", "no_progress", "missing_material",
    },
}

REQUIRED_FIELDS = [
    "scope", "answer", "evidence", "conditional_behaviors",
    "findings", "gaps", "reviews", "stop_reason",
]

# draft §5/§6: reviews[].decision is bound to these four values, no synonyms
REVIEW_DECISIONS = ("保留", "修正", "排除", "待确认")

# draft §5 无进展: consecutive tool rounds with no new read lines and no
# submission attempt. The counter resets on growth or on a JSON submission.
NO_PROGRESS_LIMIT = 3

# draft §5 修正回路封顶: consecutive submissions failing parse or verification
# (submission spinning, distinct from no_progress's tool spinning). A tool
# round in between resets the counter.
INVALID_SUBMISSION_LIMIT = 2

# budget_exhausted is one stop_reason; the trace records which bound fired.
BUDGET_DIMENSIONS = ("rounds", "deadline", "tokens")

# draft §6: category is one of the nine codes or "other"; null was retired
FINDING_CATEGORIES = tuple(f"T0{i}" for i in range(1, 10)) + ("other",)


def verify_package_result(result: dict, manifest: dict, read_index: ReadIndex,
                          info=None) -> list[str]:
    """Validate the model-submitted single-package JSON (draft §5/§6). Returns list of errors.

    `info` (SnapshotInfo) enables the report-side quote check (draft §6,
    2026-12-10): an optional evidence `quote` must occur verbatim inside the
    cited lines. Without `info` a supplied quote cannot be checked and is
    rejected fail-closed.
    """
    errors: list[str] = []
    for f in REQUIRED_FIELDS:
        if f not in result:
            errors.append(f"missing field: {f}")
    if errors:
        return errors

    stop = result.get("stop_reason")
    if stop not in ALLOWED_STOP_REASONS["complete"] | ALLOWED_STOP_REASONS["partial"] | ALLOWED_STOP_REASONS["failed"]:
        errors.append(f"unknown stop_reason: {stop}")

    # field types (draft §6): scope/answer are single strings, never arrays or objects
    for key in ("scope", "answer"):
        value = result.get(key)
        if not isinstance(value, str):
            errors.append(
                f"{key} 必须是字符串（一段话），不能是 {type(value).__name__}；请合并为一段文字后重新提交")
    if isinstance(result.get("scope"), str) and not result["scope"].strip():
        errors.append("scope 不能为空，请写一段话概括实际检查的范围")

    evidence = result.get("evidence")
    evidence_ok = isinstance(evidence, list)
    if not evidence_ok:
        # keep collecting the remaining violations: one round of fixes should see all of them
        errors.append("evidence must be a list")
        evidence = []
    ids: set = set()
    for ev in evidence:
        if not isinstance(ev, dict):
            errors.append("evidence entry must be an object")
            continue
        eid = ev.get("id")
        if not eid or eid in ids:
            errors.append(f"evidence id missing or duplicated: {eid}")
            continue
        ids.add(eid)
        path, s, e = ev.get("path"), ev.get("start_line"), ev.get("end_line")
        if path not in manifest:
            errors.append(f"[{eid}] path not in snapshot manifest: {path}")
            continue
        if not isinstance(s, int) or not isinstance(e, int) or s < 1 or e < s:
            errors.append(f"[{eid}] invalid line range: {s}-{e}")
            continue
        if not read_index.covers(path, s, e):
            errors.append(f"[{eid}] line range {path}:{s}-{e} was not actually read")
        if not isinstance(ev.get("fact"), str) or not ev["fact"]:
            errors.append(f"[{eid}] fact must be non-empty text")
        # draft §6 报告侧引文校验（2026-12-10）: quote is optional; fact stays a
        # paraphrase and is never scanned. A supplied quote must occur verbatim
        # inside the cited lines — the same mechanical rule as the memory gate.
        errors.extend(_check_evidence_quote(ev, eid, path, s, e, read_index, info))

    def _check_refs(section: str, items: list, id_key: str = "evidence_ids") -> None:
        arr = result.get(section)
        if not isinstance(arr, list):
            errors.append(f"{section} must be a list")
            return
        for item in arr:
            if not isinstance(item, dict):
                errors.append(f"{section} entry must be an object")
                continue
            for ref in item.get(id_key, []) or []:
                if ref not in ids:
                    errors.append(f"{section} references unknown evidence id: {ref}")

    if evidence_ok:
        _check_refs("findings", result["findings"])
        _check_refs("reviews", result["reviews"])
        _check_refs("conditional_behaviors", result["conditional_behaviors"])

    for cb in result.get("conditional_behaviors") or []:
        if isinstance(cb, dict) and cb.get("default_state") not in ("enabled", "disabled", "unknown"):
            errors.append(f"conditional_behaviors default_state invalid: {cb.get('default_state')}")

    # draft §5 结构一致性: an answer that asserts a determined default must
    # carry the located path. Scoring treats a bare 「会/不会」 with an empty
    # conditional_behaviors as 「未标注」; reject it here so the same session
    # can fix it instead of delivering that shape.
    consistency = structure_consistency_errors(result)
    if consistency:
        errors.extend(consistency)

    for rv in result.get("reviews") or []:
        if not isinstance(rv, dict):
            continue
        decision = rv.get("decision")
        if decision not in REVIEW_DECISIONS:
            errors.append(
                f"reviews[].decision 取值无效: {decision!r}；只能是 {'、'.join(REVIEW_DECISIONS)}")

    for fd in result.get("findings") or []:
        if not isinstance(fd, dict):
            continue
        category = fd.get("category")
        if category not in FINDING_CATEGORIES:
            errors.append(
                f"findings[].category 取值无效: {category!r}；只能是 T01–T09 或 other，不接受 null")

    for key in ("gaps",):
        gaps = result.get(key)
        if not isinstance(gaps, list):
            errors.append(f"{key} must be a list")
            continue
        for i, gap in enumerate(gaps):
            if not isinstance(gap, str):
                errors.append(
                    f"gaps[{i}] 必须是字符串（一段话），不能是 {type(gap).__name__}；"
                    "请把缺什么和影响写在同一句里")

    status = result.get("status")
    if status is not None and status in ALLOWED_STOP_REASONS:
        if stop not in ALLOWED_STOP_REASONS[status]:
            errors.append(f"stop_reason '{stop}' not allowed with status '{status}'")

    return errors


# draft §4 记忆写入安全边界（2026-12-09）: closed field set — evidence facts
# only, never conclusions; extra keys (category, verdict, instruction, …) are
# rejected so untrusted package text cannot enter memory as a "confirmed fact".
MEMORY_ENTRY_FIELDS = (
    "skill_id", "snapshot", "path", "start_line", "end_line", "quote", "source",
)


def validate_memory_entry(entry: dict, read_index: ReadIndex, info,
                          skill_id: str) -> list[str]:
    """Gate every memory write (draft §4 记忆写入安全边界). Returns list of errors.

    `info` is the SnapshotInfo of the current package and `skill_id` its id
    (SnapshotInfo itself only carries the snapshot id); scope is matched
    against both, the quote must occur inside the cited lines, and those lines
    must be in this run's read index. Program-enforced, not model-trusted.
    """
    errors: list[str] = []
    if not isinstance(entry, dict):
        return ["记忆条目必须是对象"]
    extra = set(entry) - set(MEMORY_ENTRY_FIELDS)
    if extra:
        errors.append(f"记忆条目含封闭字段集之外的键：{sorted(extra)}；记忆只存证据事实，不存结论")
    if entry.get("source") != "untrusted_package":
        errors.append(f"记忆条目 source 必须为 untrusted_package，实际 {entry.get('source')!r}")
    if entry.get("skill_id") != skill_id or entry.get("snapshot") != info.snapshot_id:
        errors.append("记忆条目作用域与当前包不一致；记忆按包隔离，不得跨包写入")

    path = entry.get("path")
    s, e = entry.get("start_line"), entry.get("end_line")
    quote = entry.get("quote")
    if path not in getattr(info, "manifest", {}):
        errors.append(f"记忆条目路径不在本包清单内：{path}")
        return errors
    if not isinstance(s, int) or not isinstance(e, int) or s < 1 or e < s:
        errors.append(f"记忆条目行段无效：{s}-{e}")
        return errors
    if not read_index.covers(path, s, e):
        errors.append(f"记忆条目行段 {path}:{s}-{e} 本次未读取，拒收")
    if not isinstance(quote, str) or not quote.strip():
        errors.append("记忆条目 quote 必须是非空原文片段")
        return errors

    # quote must literally occur inside the cited lines (read via the same
    # bounded reader the tools use — never a raw open of the path)
    from tools import _read_text, ToolPathError, ToolDecodeError
    try:
        text = _read_text(info, path)
    except (ToolPathError, ToolDecodeError) as exc:
        errors.append(f"记忆条目原文不可读，无法核对引文：{exc}")
        return errors
    lines = text.splitlines()
    segment = "\n".join(lines[s - 1:e])
    if quote not in segment:
        errors.append(f"记忆条目引文不在所引行段 {path}:{s}-{e} 内，拒收")
    return errors


def _check_evidence_quote(ev: dict, eid, path, s: int, e: int,
                          read_index: ReadIndex, info) -> list[str]:
    """Report-side quote rule (draft §6): optional, verbatim, cited lines only.

    No quote → nothing to check (the paraphrase `fact` remains model-owned).
    The quoted lines must be in the read index; the quote must literally
    occur in them, read via the bounded reader (never a raw open).
    """
    quote = ev.get("quote")
    if quote is None:
        return []
    label = f"[{eid}] 引用待校正："
    if not isinstance(quote, str) or not quote.strip():
        return [f"{label}quote 必须是非空原文片段"]
    if not read_index.covers(path, s, e):
        return [f"{label}所引行段 {path}:{s}-{e} 本次未读取，无法核对引文"]
    if info is None:
        return [f"{label}缺少本包快照信息，无法核对引文；请去掉 quote 或改用已核对的证据"]
    from tools import _read_text, ToolPathError, ToolDecodeError
    try:
        text = _read_text(info, path)
    except (ToolPathError, ToolDecodeError) as exc:
        return [f"{label}原文不可读，无法核对引文：{exc}"]
    segment = "\n".join(text.splitlines()[s - 1:e])
    if quote not in segment:
        return [f"{label}quote 不在所引行段 {path}:{s}-{e} 内；"
                "请核对行号与原文后重新提交，或删除 quote 只保留 fact 释义"]
    return []


# Narrower than experiment_default.predicted_label on purpose. That scorer
# matches substrings such as 「不向外部」, which also appear when an answer is
# only quoting a claim. This gate fires on the S4 shape (the answer is the
# bare label 会/不会, so the scorer falls through to 「未标注」) and on an
# explicit default verdict. Unconditional prose such as 「默认入口会将…」
# is not a conditional-behavior assertion and must keep an empty list.
_UNKNOWN_WORDS = ("无法确定", "无法判断", "不能确定", "不确定", "待确认", "无法确认",
                  "cannot be determined", "not determinable")
_VERDICT_PHRASES = ("默认会", "默认不会", "会发送", "不会发送",
                    "will send", "will not send", "does send", "does not send")


def asserts_determined_default(answer: str) -> bool:
    """True when the answer claims a determined default (会 / 不会).

    An uncertainty phrase wins. Structural only — this does not judge whether
    the cited lines support the claim.
    """
    text = (answer or "").strip()
    lowered = text.lower()
    if any(word in lowered for word in _UNKNOWN_WORDS):
        return False
    if any(word in lowered for word in _VERDICT_PHRASES):
        return True
    clauses = re.split(r"[。！？；\n.!?]+", text)
    return any(clause.strip(" \t，,、") in ("会", "不会") for clause in clauses)


def structure_consistency_errors(result: dict) -> list[str]:
    """Draft §5: a determined-default answer needs a non-empty conditional_behaviors.

    Returns one error (so the correction round sees a single instruction) or
    nothing. Other field errors are collected separately by verify_package_result.
    """
    if not isinstance(result, dict):
        return []
    answer = result.get("answer")
    behaviors = result.get("conditional_behaviors")
    if not isinstance(answer, str) or not isinstance(behaviors, list):
        return []
    if asserts_determined_default(answer) and not behaviors:
        return ["answer 断言了确定的默认行为（会或不会），但 conditional_behaviors 为空；"
                "请补上对应的条件路径（behavior/trigger/default_state/evidence_ids），"
                "或把 answer 改为无法确定并在 gaps 说明缺什么"]
    return []


def infer_status(stop: str, has_content: bool) -> str:
    """Status per draft §6 matrix (harness owns the final status)."""
    if has_content and stop in ALLOWED_STOP_REASONS["partial"]:
        return "partial"
    if stop in ALLOWED_STOP_REASONS["failed"] and not has_content:
        return "failed"
    if stop == "scope_complete":
        return "complete"
    return "partial" if has_content else "failed"


PRESCAN_PATTERNS = [
    (re.compile(r"https?://"), "external URL reference"),
    (re.compile(r"\b(requests|httpx|urllib|http\.client|socket|aiohttp)\b"), "network library usage"),
    (re.compile(r"\b(exec|eval|subprocess|os\.system)\b"), "dynamic execution"),
]
