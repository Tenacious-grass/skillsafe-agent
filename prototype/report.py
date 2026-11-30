"""Batch report assembly (draft §6): report_version 1.0, per-position results, counts."""
from __future__ import annotations

REPORT_VERSION = "1.0"


def failed_shell(skill_id: str, snapshot: str, stop_reason: str, gaps: list[str]) -> dict:
    """Full failed entry: harness fills every field (draft §6 失败结果示例)."""
    return {
        "skill_id": skill_id,
        "snapshot": snapshot,
        "status": "failed",
        "scope": "",
        "answer": "无法审读本次送检内容。",
        "evidence": [],
        "conditional_behaviors": [],
        "findings": [],
        "reviews": [],
        "gaps": gaps,
        "stop_reason": stop_reason,
    }


def assemble_batch(request_id: str, intent: dict, results: list[dict]) -> dict:
    counts = {"total": len(results), "complete": 0, "partial": 0, "failed": 0, "conditional_behaviors": 0}
    for r in results:
        counts[r["status"]] += 1
        counts["conditional_behaviors"] += len(r.get("conditional_behaviors") or [])
    return {
        "report_version": REPORT_VERSION,
        "request_id": request_id,
        "intent": intent,
        "counts": counts,
        "results": results,
    }


def request_fingerprint(intent: dict, skills: list) -> str:
    """Fixed normalization (draft §7): intent fields + ordered skills entries, no whitespace, SHA-256."""
    import hashlib
    import json

    payload = {
        "summary": intent.get("summary") or "",
        "success_criteria": intent.get("success_criteria") or "",
        "skills": [{"skill_id": s.get("skill_id"), "snapshot": s.get("snapshot")} for s in skills],
    }
    normalized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()
