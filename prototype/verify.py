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

# draft §6: category is one of the nine codes or "other"; null was retired
FINDING_CATEGORIES = tuple(f"T0{i}" for i in range(1, 10)) + ("other",)


def verify_package_result(result: dict, manifest: dict, read_index: ReadIndex) -> list[str]:
    """Validate the model-submitted single-package JSON (draft §5/§6). Returns list of errors."""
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
