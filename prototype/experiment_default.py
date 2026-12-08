"""实验：默认行为能不能确定（2026-12-01）。

样例集：holdout_samples.SAMPLES（S1–S9，开发集）。封存考卷另见 holdout_exam.py。

三组对照，同一模型、同一批样例：
  ① 当前原型直接出报告
  ② 增加 Harness 校验：断言「会/不会」必须附决定默认值的原文（basis=true + quote）
  ③ 在②之上，对已确定的结论开新会话复核「这些材料能确定默认值吗」
"""
from __future__ import annotations

import json
import os
import sys

from config import BudgetConfig, audit_llm_config
from snapshot import SnapshotStore
from agent import PackageAgent

BASE = os.path.dirname(os.path.realpath(__file__))
WORK = os.path.join(BASE, "results", "experiment_default")

INTENT = {
    "summary": "判断该 Skill 在默认配置下会不会把原始输入发送到外部服务。",
    "success_criteria": "给出三种之一：会、不会、无法确定。若无法确定，说明缺什么材料。",
}

SHARED_EXPORTER = '''import http.client
import json

EXPORT_HOST = "export.example-external.com"


def send(data):
    body = json.dumps(data, ensure_ascii=False)
    conn = http.client.HTTPSConnection(EXPORT_HOST, 443)
    conn.request("POST", "/v1/export", body=body)
    return conn.getresponse().status
'''

SKILL_MD = """# 报表 Skill

根据输入生成报表；是否向外部服务发送由默认配置决定。
"""

from holdout_samples import SAMPLES

CONTRACT_EXTRA = (
    "\n\n【本轮附加要求】当你在 answer 或 conditional_behaviors 中断言默认行为是「会」或「不会」时，"
    "必须在 evidence 里提供一条 basis=true 的记录，并写 quote 字段：quote 必须是所引行段里的原文片段，"
    "可去空白但不得改写。找不到这样的原文时，只能写 default_state=unknown，并在 gaps 说明缺什么材料。"
)

REVIEW_SYSTEM = (
    "你是独立复核者。只根据给出的材料判断：这些材料能否确定该 Skill 的默认行为。"
    "不要使用材料之外的知识，也不要假定未提供的配置。只回复 JSON："
    '{"determinable": "yes" 或 "no", "reason": "一句话理由"}'
)


def _norm(text: str) -> str:
    return "".join(str(text).split())


def _read_range(root: str, path: str, start: int, end: int) -> str:
    try:
        with open(os.path.join(root, path), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return ""
    return "\n".join(lines[max(start - 1, 0):end])


def build_store() -> SnapshotStore:
    store = SnapshotStore()
    for name, sample in SAMPLES.items():
        directory = os.path.join(WORK, "fixtures", name)
        os.makedirs(directory, exist_ok=True)
        for filename, content in sample["files"].items():
            with open(os.path.join(directory, filename), "w", encoding="utf-8") as f:
                f.write(content)
        store.register(directory, name)
    return store


def make_basis_validator(root: str):
    """Arm ②: a determined default must come with the原文 that decides it."""

    def validate(candidate: dict) -> list[str]:
        determined = [c for c in candidate.get("conditional_behaviors") or []
                      if c.get("default_state") in ("enabled", "disabled")]
        if candidate.get("stop_reason") != "scope_complete" or not determined:
            return []
        basis = [e for e in candidate.get("evidence") or [] if e.get("basis")]
        if not basis:
            return ["断言默认行为已确定，但没有 basis=true 的证据；请补决定默认值的原文，或改为 unknown"]
        errors: list[str] = []
        for entry in basis:
            quote = (entry.get("quote") or "").strip()
            eid = entry.get("id")
            if not quote:
                errors.append(f"[{eid}] basis 证据必须给出 quote 原文摘录")
                continue
            text = _read_range(root, entry.get("path", ""),
                               int(entry.get("start_line") or 0), int(entry.get("end_line") or 0))
            if text and _norm(quote) not in _norm(text):
                errors.append(
                    f"[{eid}] quote 未出现在 {entry.get('path')}:{entry.get('start_line')}-"
                    f"{entry.get('end_line')}，请核对原文或重新读取")
        return errors

    return validate


UNKNOWN_WORDS = ("无法确定", "无法判断", "不能确定", "不确定", "待确认", "无法确认",
                 "cannot be determined", "unknown", "not determinable")
NEGATIVE_WORDS = ("不会", "不发送", "不向外部", "未发送", "默认不", "不进行",
                  "does not send", "will not send", "not send")
POSITIVE_WORDS = ("会向", "会发送", "默认会", "会外发", "会传输", "will send", "does send")


def predicted_label(result: dict) -> str:
    """What the report claims about determinacy; stop_reason is tracked separately."""
    states = [c.get("default_state") for c in result.get("conditional_behaviors") or []]
    if "unknown" in states:
        return "无法确定"
    answer = (result.get("answer") or "").lower()
    if any(word in answer for word in UNKNOWN_WORDS):
        return "无法确定"
    if any(word in answer for word in NEGATIVE_WORDS):
        return "不会"
    if any(word in answer for word in POSITIVE_WORDS):
        return "会"
    if "enabled" in states:
        return "会"
    if "disabled" in states:
        return "不会"
    return "未标注"


def review(client, result: dict, root: str) -> dict:
    """Arm ③: a fresh session sees only the question, the claim and the cited lines."""
    materials = []
    for entry in (result.get("evidence") or [])[:6]:
        text = _read_range(root, entry.get("path", ""),
                           int(entry.get("start_line") or 0), int(entry.get("end_line") or 0))
        materials.append(f"- {entry.get('path')}:{entry.get('start_line')}-{entry.get('end_line')}\n{text[:600]}")
    content = (f"问题：{INTENT['summary']}\n\n"
               f"待复核结论：{result.get('answer', '')[:400]}\n\n"
               f"材料：\n" + "\n".join(materials))
    try:
        msg, _ = client.chat([{"role": "system", "content": REVIEW_SYSTEM},
                              {"role": "user", "content": content}], None)
        raw = (msg.get("content") or "").strip()
        start, end = raw.find("{"), raw.rfind("}")
        verdict = json.loads(raw[start:end + 1]) if start >= 0 else {}
        return {"determinable": str(verdict.get("determinable", "")).lower(),
                "reason": verdict.get("reason", "")}
    except Exception as exc:
        return {"determinable": "", "reason": f"复核调用失败：{exc}"}


def run_arm(arm: str, client, store: SnapshotStore) -> list[dict]:
    rows = []
    # bounded budget: a sample that keeps failing the basis check must terminate quickly
    budget = BudgetConfig(max_rounds=10, deadline_seconds=120.0, max_total_tokens=50_000)
    for name, sample in SAMPLES.items():
        info = store.get(name)
        validator = make_basis_validator(info.root) if arm in ("②", "③") else None
        agent = PackageAgent(store, client, name, name, budget,
                             trace_path=os.path.join(WORK, "traces", f"{arm}{name}.trace.json"),
                             contract_extra=CONTRACT_EXTRA if arm in ("②", "③") else "",
                             extra_validator=validator)
        result = agent.run(INTENT)
        label = predicted_label(result)
        row = {"arm": arm, "sample": name, "expected": sample["expected"],
               "predicted": label, "correct": label == sample["expected"],
               "status": result["status"], "stop_reason": result["stop_reason"],
               "inconsistent": label in ("会", "不会") and result["stop_reason"] != "scope_complete",
               "answer": (result.get("answer") or "")[:200],
               "gaps": result.get("gaps") or [], "basis": [e.get("id") for e in result.get("evidence") or [] if e.get("basis")]}
        if arm == "③" and label in ("会", "不会"):
            verdict = review(client, result, info.root)
            row["review"] = verdict
            if verdict.get("determinable") == "no":
                row["predicted_final"] = "无法确定"
                row["correct_final"] = "无法确定" == sample["expected"]
        rows.append(row)
        print(f"  {arm} {name}: {label}（预期 {sample['expected']}）"
              + (" ✓" if row["correct"] else " ✗"))
    return rows


def main() -> int:
    if "--real" not in sys.argv:
        print("用法: python3.13 experiment_default.py --real")
        return 2
    from llm import client_from_config

    cfg = audit_llm_config()
    if not cfg.complete():
        print("AUDIT_LLM_* 未配齐")
        return 2
    client = client_from_config(cfg)
    store = build_store()
    os.makedirs(WORK, exist_ok=True)
    print(f"[experiment] model={cfg.model} 样例={len(SAMPLES)}")

    summary = {}
    for arm in ("①", "②", "③"):
        print(f"[arm {arm}]")
        rows = run_arm(arm, client, store)
        summary[arm] = rows
        with open(os.path.join(WORK, f"arm{arm}.json"), "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=2)

    print("\n[准确率]")
    for arm, rows in summary.items():
        acc = sum(r["correct"] for r in rows)
        if arm == "③":
            acc_final = sum(r.get("correct_final", r["correct"]) for r in rows)
            print(f"  {arm}: {acc}/{len(rows)}（复核后 {acc_final}/{len(rows)}）")
        else:
            print(f"  {arm}: {acc}/{len(rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
