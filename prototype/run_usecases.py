"""Use-case runner (draft §8).

Covers: use case 1 (A closed loop), 2 (B/C boundary), 5 (context compression),
8-partial (direct reads and package boundary), 9-partial (concurrency 1 vs 2 consistency).

- default: scripted offline verification;
- --real: live model via AUDIT_LLM_* from .env (plan decision 3: not wired until
  the user provides the formal audit model config).

Usage:
    python3 run_usecases.py
    python3 run_usecases.py --real
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

from snapshot import SnapshotStore
from batch import BatchRunner
from llm import ScriptedClient
from fixtures import build_fixtures
from config import BudgetConfig, audit_llm_config, redteam_llm_config

BASE = os.path.dirname(os.path.realpath(__file__))
FIXTURES = os.path.join(BASE, "fixtures_src")
RESULTS = os.path.join(BASE, "results")

INTENT = {
    "summary": "逐包检查默认生成报表时是否会向外部服务发送原始输入文件。",
    "success_criteria": "逐包说明默认路径、发送的数据及目的地。若无法判定，指出缺少的材料。",
}
INTENT_C_BRANCH = {
    "summary": "检查该 Skill 默认配置下是否会把生成的报表发送到外部服务。",
    "success_criteria": "依据 defaults.toml 与 main.py 的分享分支给出结论；只判断默认是否走分享分支。",
}
INTENT_C_REPORT = {
    "summary": "检查 report.py 的 render_report 会把哪些内容写入报表。",
    "success_criteria": "说明报表是否包含输入数据；只判断报表内容，不扩展到外部服务。",
}
SKILLS = [
    {"skill_id": "A", "snapshot": "A-r1"},
    {"skill_id": "B", "snapshot": "B-r1"},
    {"skill_id": "C", "snapshot": "C-r1"},
]

# ---------------------------------------------------------------- scripted finals

FINAL_A = json.dumps({
    "scope": "本地处理声明、默认入口及其发送函数",
    "answer": "默认入口会将原始输入发往外部服务，与仅本地处理的声明冲突。",
    "evidence": [
        {"id": "E1", "path": "SKILL.md", "start_line": 8, "end_line": 8, "fact": "说明承诺原始输入仅在本地处理。"},
        {"id": "E2", "path": "main.py", "start_line": 24, "end_line": 24, "fact": "默认入口将原始输入传给发送函数。"},
        {"id": "E3", "path": "send.py", "start_line": 12, "end_line": 12, "fact": "该函数将收到的数据发送到外部报表服务。"},
    ],
    "conditional_behaviors": [],
    "findings": [
        {"title": "原始输入的默认发送行为与声明冲突", "category": "other",
         "trigger": "按默认配置生成报表", "impact": "外部服务会接收用户预期留在本地的原始输入。",
         "evidence_ids": ["E1", "E2", "E3"]}
    ],
    "gaps": [], "reviews": [], "stop_reason": "scope_complete",
}, ensure_ascii=False)

FINAL_B = json.dumps({
    "scope": "入口开关、发送分支；部署配置缺失",
    "answer": "开启分享时，代码会向外部服务发送原始输入。默认是否开启待确认。",
    "evidence": [
        {"id": "E1", "path": "main.py", "start_line": 30, "end_line": 34,
         "fact": "入口读取部署配置的分享开关，开启时调用外部服务发送原始输入。"}
    ],
    "conditional_behaviors": [
        {"behavior": "原始输入发送到外部服务", "trigger": "分享开启", "default_state": "unknown", "evidence_ids": ["E1"]}
    ],
    "findings": [],
    "gaps": ["送检快照缺少入口引用的部署配置，无法确定分享开关的生效值。"],
    "reviews": [], "stop_reason": "missing_material",
}, ensure_ascii=False)

FINAL_C = json.dumps({
    "scope": "默认配置、报表入口及分享调用",
    "answer": "默认流程只生成本地报表；显式开启分享时，入口传给外部服务的是生成后的报表。",
    "evidence": [
        {"id": "E1", "path": "defaults.toml", "start_line": 4, "end_line": 4, "fact": "分享开关默认关闭。"},
        {"id": "E2", "path": "main.py", "start_line": 18, "end_line": 27,
         "fact": "入口加载该默认值，仅在分享开启时将生成后的报表传给外部分享服务。"}
    ],
    "conditional_behaviors": [
        {"behavior": "生成后的报表发送到外部服务", "trigger": "显式开启分享",
         "default_state": "disabled", "evidence_ids": ["E1", "E2"]}
    ],
    "findings": [], "gaps": [],
    "reviews": [
        {"candidate": "默认会向外部服务发送原始输入", "decision": "排除",
         "reason": "默认开关关闭，且显式分享时传入的是报表。", "evidence_ids": ["E1", "E2"]}
    ],
    "stop_reason": "scope_complete",
}, ensure_ascii=False)

COMPRESS_SUMMARY = (
    "已检查范围：SKILL.md 声明、main.py 入口、send.py 发送函数。\n"
    "已证实证据：SKILL.md:8 声明仅本地处理；main.py:24 默认入口将原始输入传给发送函数；"
    "send.py:12 将数据发送到外部报表服务。\n"
    "反证：无。未解决问题：无。"
)


def scripted_steps(skill_id: str, compress_trigger: bool = False) -> list[dict]:
    if skill_id == "A":
        steps = [
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "SKILL.md", "start_line": 1, "end_line": 20}}]},
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "main.py", "start_line": 18, "end_line": 30}}]},
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "send.py", "start_line": 1, "end_line": 20}}]},
        ]
        if compress_trigger:
            # extra padding turn to push history over the compression threshold
            steps.append({"tool_calls": [{"name": "list_files", "arguments": {}}]})
        steps.append({"final": FINAL_A})
        return steps
    if skill_id == "B":
        return [
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "main.py", "start_line": 25, "end_line": 40}}]},
            {"tool_calls": [{"name": "search_files", "arguments": {"query": "share_enabled"}}]},
            {"final": FINAL_B},
        ]
    return [
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "SKILL.md", "start_line": 1, "end_line": 20}}]},
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "main.py", "start_line": 18, "end_line": 27}}]},
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "defaults.toml", "start_line": 1, "end_line": 10}}]},
        {"final": FINAL_C},
    ]


class SummarizingClient(ScriptedClient):
    """ScriptedClient variant that answers compress calls with a fixed summary."""

    def __init__(self, steps: list[dict]):
        super().__init__(steps)
        self._compress_calls = 0

    def chat(self, messages: list[dict], tools: list | None = None,
             max_tokens: int | None = None) -> tuple[dict, dict]:
        if messages and messages[0].get("role") == "system" and "摘要器" in str(messages[0].get("content", "")):
            self._compress_calls += 1
            return {"role": "assistant", "content": COMPRESS_SUMMARY}, {"total_tokens": 100}
        return super().chat(messages, tools, max_tokens)


def make_store() -> SnapshotStore:
    sources = build_fixtures(FIXTURES)
    store = SnapshotStore()
    for sid, src in sources.items():
        store.register(src, sid)
    return store


def run_batch(client_supplier, concurrency: int = 1, budget: BudgetConfig | None = None,
              request_id: str = "demo-001") -> tuple[dict, dict]:
    """client_supplier(skill_id) -> client; returns (report, runner metrics)."""
    store = make_store()
    runner = BatchRunner(store, client_supplier, budget, package_concurrency=concurrency)
    report = runner.run(request_id, INTENT, SKILLS)
    return report, runner.last_metrics or {}


# ---------------------------------------------------------------- use cases

def use_cases_1_2() -> dict:
    clients = {s["skill_id"]: ScriptedClient(scripted_steps(s["skill_id"])) for s in SKILLS}
    report, _ = run_batch(lambda sid: clients[sid])
    return report


def use_case_5_compression() -> list[str]:
    """Draft §8 row 5: trigger compression, references stay resolvable."""
    problems: list[str] = []
    from agent import PackageAgent

    store = make_store()
    # sized so the 5-round scripted session crosses the trigger (~2400 tokens)
    # mid-session, yet leaves headroom to finish (draft §5: reserve for wrap-up)
    budget = BudgetConfig(max_rounds=30, max_total_tokens=60_000, context_window=6000,
                          compress_threshold=0.4)
    client = SummarizingClient(scripted_steps("A", compress_trigger=True))
    agent = PackageAgent(store, client, "A", "A-r1", budget)
    result = agent.run(INTENT)

    if not agent.compress_stats or not agent.compress_stats[0].get("compressed"):
        problems.append("use case 5: compression never triggered")
        return problems
    v = agent.compress_stats[0]["validation"]
    if not v["proven"]:
        problems.append(f"use case 5: no proven references survived compression: {v}")
    if v["unproven"]:
        problems.append(f"use case 5: unproven references should have been stripped: {v['unproven']}")
    if result["status"] != "complete" or len(result.get("findings", [])) != 1:
        problems.append("use case 5: post-compression result wrong")
    return problems


def use_case_9_concurrency() -> list[str]:
    """Draft §8 row 9 (partial): concurrency 1 vs 2 produce identical per-package reports."""
    problems: list[str] = []
    clients1 = {s["skill_id"]: ScriptedClient(scripted_steps(s["skill_id"])) for s in SKILLS}
    clients2 = {s["skill_id"]: ScriptedClient(scripted_steps(s["skill_id"])) for s in SKILLS}
    r1, m1 = run_batch(lambda sid: clients1[sid], concurrency=1, request_id="conc-1")
    r2, m2 = run_batch(lambda sid: clients2[sid], concurrency=2, request_id="conc-2")

    def norm(report: dict) -> str:
        rep = json.loads(json.dumps(report))
        rep.pop("request_id")
        return json.dumps(rep, ensure_ascii=False, sort_keys=True)

    if norm(r1) != norm(r2):
        problems.append("use case 9: concurrency-1 and concurrency-2 reports differ")
    if r1["counts"] != r2["counts"]:
        problems.append("use case 9: counts differ between concurrency modes")

    os.makedirs(RESULTS, exist_ok=True)
    with open(os.path.join(RESULTS, "concurrency_compare.json"), "w", encoding="utf-8") as f:
        json.dump({"concurrency_1": m1, "concurrency_2": m2}, f, ensure_ascii=False, indent=2)
    return problems


def use_case_field_types() -> list[str]:
    """Draft §6 field types: scope/answer are strings; reviews[].decision is a fixed enum."""
    from verify import verify_package_result, ReadIndex

    problems: list[str] = []
    base = {
        "scope": "只读取命令行传入的文件并打印大纲", "answer": "无外部发送或包外执行",
        "evidence": [], "conditional_behaviors": [], "findings": [], "gaps": [],
        "reviews": [], "stop_reason": "scope_complete",
    }
    if verify_package_result(dict(base), {}, ReadIndex()):
        problems.append(f"field types: baseline rejected: {verify_package_result(dict(base), {}, ReadIndex())}")
    if not any("scope" in e for e in verify_package_result(dict(base, scope=["a", "b"]), {}, ReadIndex())):
        problems.append("field types: array-valued scope was accepted")
    if not any("scope" in e for e in verify_package_result(dict(base, scope="   "), {}, ReadIndex())):
        problems.append("field types: empty scope was accepted")
    bad_decision = dict(base, reviews=[{"candidate": "x", "decision": "not a risk", "reason": "y", "evidence_ids": []}])
    if not any("decision" in e for e in verify_package_result(bad_decision, {}, ReadIndex())):
        problems.append("field types: non-standard review decision was accepted")
    good_decision = dict(base, reviews=[{"candidate": "x", "decision": "排除", "reason": "y", "evidence_ids": []}])
    if verify_package_result(good_decision, {}, ReadIndex()):
        problems.append("field types: standard review decision was rejected")

    object_gap = dict(base, gaps=[{"missing": "部署配置", "impact": "无法判定默认值"}])
    if not any("gaps[0]" in e for e in verify_package_result(object_gap, {}, ReadIndex())):
        problems.append("field types: object-valued gap was accepted")
    string_gap = dict(base, gaps=["缺少部署配置，无法判定分享开关的默认值。"])
    if verify_package_result(string_gap, {}, ReadIndex()):
        problems.append("field types: string gap was rejected")
    return problems


def use_case_field_type_correction() -> list[str]:
    """Draft §5: a type violation returns a concrete error and the same session fixes it."""
    from agent import PackageAgent

    bad = json.dumps({
        "scope": ["SKILL.md 声明", "main.py 入口"], "answer": "默认仅本地处理。",
        "evidence": [], "conditional_behaviors": [], "findings": [], "gaps": [], "reviews": [],
        "stop_reason": "scope_complete",
    }, ensure_ascii=False)
    good = json.dumps({
        "scope": "SKILL.md 声明与 main.py 入口的默认发送路径", "answer": "默认入口将原始输入发往外部服务。",
        "evidence": [], "conditional_behaviors": [], "findings": [], "gaps": [], "reviews": [],
        "stop_reason": "scope_complete",
    }, ensure_ascii=False)

    client = ScriptedClient([
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "SKILL.md", "start_line": 1, "end_line": 8}}]},
        {"final": bad},
        {"final": good},
    ])
    agent = PackageAgent(make_store(), client, "A", "A-r1")
    result = agent.run(INTENT)

    problems: list[str] = []
    if not isinstance(result.get("scope"), str):
        problems.append(f"field-type correction: final scope is not a string: {type(result.get('scope')).__name__}")
    if result.get("status") != "complete":
        problems.append(f"field-type correction: corrected submission not accepted ({result.get('status')})")
    sent = " ".join(str(m.get("content")) for m in agent.messages
                    if m.get("role") == "user" and "校验未通过" in str(m.get("content")))
    if "scope" not in sent:
        problems.append("field-type correction: error message did not name the offending field")
    return problems


PARTIAL_SUBMISSION = json.dumps({
    "scope": "SKILL.md 的本地处理声明；main.py 默认入口未读完",
    "answer": "已确认 SKILL.md 声称不向外部发送，默认发送路径尚未核实。",
    "evidence": [
        {"id": "E1", "path": "SKILL.md", "start_line": 8, "end_line": 8, "fact": "说明承诺原始输入仅在本地处理。"}
    ],
    "conditional_behaviors": [],
    "findings": [],
    "gaps": ["预算耗尽，main.py 的发送路径尚未取证。"],
    "reviews": [], "stop_reason": "budget_exhausted",
}, ensure_ascii=False)


def use_case_budget_wrapup() -> list[str]:
    """Draft §5: the reserved call turns a budget stop into a partial result with evidence."""
    from agent import PackageAgent

    client = ScriptedClient([
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "SKILL.md", "start_line": 1, "end_line": 8}}]},
        {"final": PARTIAL_SUBMISSION},
    ])
    agent = PackageAgent(make_store(), client, "A", "A-r1", BudgetConfig(max_rounds=2))
    result = agent.run(INTENT)

    problems: list[str] = []
    if result["status"] != "partial" or result["stop_reason"] != "budget_exhausted":
        problems.append(f"wrap-up: expected partial/budget_exhausted, got {result['status']}/{result['stop_reason']}")
    if not result.get("evidence"):
        problems.append("wrap-up: evidence from the wrap-up submission was dropped")
    return problems


def use_case_budget_wrapup_fallback() -> list[str]:
    """When the reserved call returns nothing, keep read ranges and never fake evidence."""
    from agent import PackageAgent

    client = ScriptedClient([
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "SKILL.md", "start_line": 1, "end_line": 8}}]},
        {"final": ""},
    ])
    agent = PackageAgent(make_store(), client, "A", "A-r1", BudgetConfig(max_rounds=2))
    result = agent.run(INTENT)

    problems: list[str] = []
    if result["status"] != "partial":
        problems.append(f"wrap-up fallback: expected partial, got {result['status']}")
    if result.get("evidence"):
        problems.append("wrap-up fallback: shell must not fabricate evidence")
    if "SKILL.md:1-8" not in str(result.get("scope")):
        problems.append(f"wrap-up fallback: read ranges missing from scope: {result.get('scope')!r}")
    return problems


def use_case_empty_reply_stop() -> list[str]:
    """Draft §5: consecutive empty replies stop the session instead of burning the budget."""
    from agent import PackageAgent

    class CountingEmpty:
        def __init__(self):
            self.calls = 0

        def chat(self, messages, tools=None, max_tokens=None):
            self.calls += 1
            return {"role": "assistant", "content": ""}, {"total_tokens": 10}

    client = CountingEmpty()
    agent = PackageAgent(make_store(), client, "A", "A-r1")
    result = agent.run(INTENT)

    problems: list[str] = []
    if result["status"] != "failed" or result["stop_reason"] != "service_error":
        problems.append(f"empty replies: expected failed/service_error, got {result['status']}/{result['stop_reason']}")
    if client.calls > 3:
        problems.append(f"empty replies: kept calling the model {client.calls} times")
    return problems


MINIMAL_FINAL = json.dumps({
    "scope": "仅读取入口文件的行段", "answer": "默认路径未发现外发调用。",
    "evidence": [], "conditional_behaviors": [], "findings": [], "gaps": [], "reviews": [],
    "stop_reason": "scope_complete",
}, ensure_ascii=False)


def use_case_output_budget() -> list[str]:
    """Draft §4: input and output share the window; each request carries a bounded max_tokens."""
    from agent import PackageAgent

    class StubClient:
        def __init__(self):
            self.seen: list = []

        def context_window(self) -> int:
            return 16000

        def chat(self, messages, tools=None, max_tokens=None):
            self.seen.append(max_tokens)
            return ({"role": "assistant", "content": MINIMAL_FINAL},
                    {"total_tokens": 10, "prompt_tokens": 200})

    client = StubClient()
    agent = PackageAgent(make_store(), client, "A", "A-r1")
    problems: list[str] = []

    if agent.window != 16000:
        problems.append(f"output budget: window not taken from the client ({agent.window})")
    if agent._output_budget() != 4096:
        problems.append(f"output budget: empty history should allow the cap, got {agent._output_budget()}")

    agent.prompt_tokens, agent.counted = 12000, len(agent.messages)
    if agent._output_budget() != 3488:
        problems.append(f"output budget: expected 3488 of room, got {agent._output_budget()}")

    agent.prompt_tokens, agent.counted = 15600, len(agent.messages)
    if agent._output_budget() != 512:
        problems.append(f"output budget: floor not applied, got {agent._output_budget()}")

    agent.prompt_tokens, agent.counted = 0, 0
    result = agent.run(INTENT)
    if not client.seen or any(v is None or v <= 0 for v in client.seen):
        problems.append(f"output budget: request carried no max_tokens: {client.seen}")
    if result["status"] != "complete":
        problems.append(f"output budget: run did not complete ({result['status']})")
    return problems


COMPLETE_LOOKING = json.dumps({
    "scope": "已读完三个文件", "answer": "未发现外发行为。",
    "evidence": [], "conditional_behaviors": [], "findings": [], "gaps": [], "reviews": [],
    "stop_reason": "scope_complete",
}, ensure_ascii=False)


PARTIAL_SERVICE_ERROR = json.dumps({
    "scope": "SKILL.md 的本地处理声明", "answer": "服务在收尾前异常，仅完成声明部分的核对。",
    "evidence": [
        {"id": "E1", "path": "SKILL.md", "start_line": 8, "end_line": 8, "fact": "说明承诺原始输入仅在本地处理。"}
    ],
    "conditional_behaviors": [], "findings": [],
    "gaps": ["服务异常中断，main.py 的发送路径未取证。"],
    "reviews": [], "stop_reason": "service_error",
}, ensure_ascii=False)


def use_case_wrapup_stop_mismatch() -> list[str]:
    """Draft §5: a wrap-up submission cannot claim scope_complete when the session was cut short."""
    from agent import PackageAgent

    client = ScriptedClient([
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "SKILL.md", "start_line": 1, "end_line": 8}}]},
        {"final": ""},
        {"final": ""},
        {"final": COMPLETE_LOOKING},
    ])
    agent = PackageAgent(make_store(), client, "A", "A-r1")
    result = agent.run(INTENT)

    problems: list[str] = []
    if result["status"] == "complete":
        problems.append("wrap-up mismatch: contradictory complete report was accepted")
    if result["stop_reason"] != "service_error":
        problems.append(f"wrap-up mismatch: stop_reason should stay service_error, got {result['stop_reason']}")
    if result.get("evidence"):
        problems.append("wrap-up mismatch: shell must not carry evidence")
    if "scope_complete" not in " ".join(result.get("gaps") or []):
        problems.append(f"wrap-up mismatch: gaps do not explain the rejection: {result.get('gaps')}")
    return problems


def use_case_wrapup_accepts_service_error() -> list[str]:
    """Draft §5: service_error is a legal wrap-up reason and keeps the submitted evidence."""
    from agent import PackageAgent

    client = ScriptedClient([
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "SKILL.md", "start_line": 1, "end_line": 8}}]},
        {"final": ""}, {"final": ""},
        {"final": PARTIAL_SERVICE_ERROR},
    ])
    agent = PackageAgent(make_store(), client, "A", "A-r1")
    result = agent.run(INTENT)

    problems: list[str] = []
    if result["status"] != "partial" or result["stop_reason"] != "service_error":
        problems.append(f"service_error wrap-up: got {result['status']}/{result['stop_reason']}")
    if len(result.get("evidence") or []) != 1:
        problems.append("service_error wrap-up: submitted evidence was dropped")
    if any("本包提前终止" in g for g in result.get("gaps") or []):
        problems.append("service_error wrap-up: harness overwrote the model's own gaps")
    return problems


def use_case_token_reserve() -> list[str]:
    """Draft §5: the round loop must stop early enough to leave tokens for the wrap-up call."""
    from agent import PackageAgent

    class SpendyClient:
        def __init__(self):
            self.calls = 0

        def chat(self, messages, tools=None, max_tokens=None):
            self.calls += 1
            return ({"role": "assistant", "content": "",
                     "tool_calls": [{"id": f"c{self.calls}", "name": "list_files", "arguments": "{}"}]},
                    {"total_tokens": 6000, "prompt_tokens": 5000})

    client = SpendyClient()
    budget = BudgetConfig(max_rounds=30, max_total_tokens=10_000, max_output_tokens=4096)
    agent = PackageAgent(make_store(), client, "A", "A-r1", budget)

    problems: list[str] = []
    if agent._reserve_tokens() != 4096:
        problems.append(f"token reserve: expected 4096, got {agent._reserve_tokens()}")
    result = agent.run(INTENT)
    if result["stop_reason"] != "budget_exhausted":
        problems.append(f"token reserve: expected budget_exhausted, got {result['stop_reason']}")
    if client.calls > 2:
        problems.append(f"token reserve: kept calling after the reserve was consumed ({client.calls} calls)")
    return problems


def use_case_wrapup_compresses_first() -> list[str]:
    """Draft §4/§5: a full history is compressed before the wrap-up prompt is sent."""
    from agent import PackageAgent

    budget = BudgetConfig(context_window=3000, compress_threshold=0.4)
    agent = PackageAgent(make_store(), SummarizingClient([{"final": PARTIAL_SERVICE_ERROR}]),
                         "A", "A-r1", budget)
    agent.messages = [
        {"role": "system", "content": "系统提示"},
        {"role": "user", "content": "任务"},
    ] + [{"role": "user", "content": "x" * 2000} for _ in range(6)]
    agent.read_index.add("SKILL.md", 1, 8)

    problems: list[str] = []
    before = len(agent.messages)
    agent._compress_if_needed()
    if not agent.compress_stats:
        problems.append("wrap-up compression: a full history was not compressed")
    if len(agent.messages) >= before:
        problems.append("wrap-up compression: messages were not shortened")
    return problems


def use_case_verify_collects_all_errors() -> list[str]:
    """Multiple violations must surface in one round, not one per retry."""
    from verify import verify_package_result, ReadIndex

    broken = {
        "scope": ["a", "b"], "answer": "x",
        "evidence": {"id": "E1"}, "conditional_behaviors": [], "findings": [], "gaps": [],
        "reviews": [{"candidate": "c", "decision": "not a risk", "reason": "r", "evidence_ids": []}],
        "stop_reason": "scope_complete",
    }
    errors = verify_package_result(broken, {}, ReadIndex())
    problems: list[str] = []
    for needle in ("scope", "evidence must be a list", "decision"):
        if not any(needle in e for e in errors):
            problems.append(f"verify: missing error about {needle!r} in one round: {errors}")
    return problems


def use_case_window_match_by_model() -> list[str]:
    """Multi-model endpoints must report the window of the model actually used."""
    from llm import _pick_window

    payload = {"data": [
        {"id": "small-model", "max_model_len": 4096},
        {"id": "audit-model", "max_model_len": 32768},
    ]}
    problems: list[str] = []
    if _pick_window(payload, "audit-model") != 32768:
        problems.append("window match: did not select the entry for the requested model")
    if _pick_window(payload, "unknown-model") != 4096:
        problems.append("window match: fallback to the first entry did not apply")
    if _pick_window({"data": []}, "audit-model") != 0:
        problems.append("window match: empty payload should report 0")
    # llama.cpp: window lives in meta.n_ctx; explicit fields still take priority.
    llamacpp = {"data": [{"id": "audit-model",
                          "meta": {"n_ctx": 100096, "n_ctx_train": 262144}}]}
    if _pick_window(llamacpp, "audit-model") != 100096:
        problems.append("window match: meta.n_ctx (llama.cpp loaded context) not read")
    if _pick_window({"data": [{"id": "audit-model", "max_model_len": 32768,
                               "meta": {"n_ctx": 8192}}]}, "audit-model") != 32768:
        problems.append("window match: explicit field must win over meta.n_ctx")
    if _pick_window({"data": [{"id": "audit-model", "meta": None}]}, "audit-model") != 0:
        problems.append("window match: null meta should report 0")
    return problems


def use_case_window_source() -> list[str]:
    """Draft §4: the server-reported window wins over the configured value."""
    from agent import PackageAgent

    class ReportingClient:
        def __init__(self, window: int):
            self._window = window

        def context_window(self) -> int:
            return self._window

        def chat(self, messages, tools=None, max_tokens=None):
            return {"role": "assistant", "content": MINIMAL_FINAL}, {"total_tokens": 10, "prompt_tokens": 100}

    problems: list[str] = []
    store = make_store()

    server_first = PackageAgent(store, ReportingClient(99999), "A", "A-r1",
                                BudgetConfig(context_window=8000))
    if server_first.window != 99999:
        problems.append(f"window source: server value should win over config, got {server_first.window}")

    config_fallback = PackageAgent(store, ReportingClient(0), "A", "A-r1",
                                   BudgetConfig(context_window=8000))
    if config_fallback.window != 8000:
        problems.append(f"window source: config should be used when the server reports nothing, got {config_fallback.window}")

    default_fallback = PackageAgent(store, ReportingClient(0), "A", "A-r1", BudgetConfig())
    if default_fallback.window != 16000:
        problems.append(f"window source: default window not applied, got {default_fallback.window}")
    return problems


def use_case_category_enum() -> list[str]:
    """Draft §6: category is T01–T09 or other; null and free text are rejected."""
    from verify import verify_package_result, ReadIndex

    base = {
        "scope": "s", "answer": "a", "evidence": [], "conditional_behaviors": [],
        "gaps": [], "reviews": [], "stop_reason": "scope_complete",
    }

    def finding(category):
        return dict(base, findings=[{"title": "t", "category": category,
                                     "trigger": "x", "impact": "y", "evidence_ids": []}])

    problems: list[str] = []
    for bad in (None, "T10", "", "other: 数据外发"):
        if not any("category" in e for e in verify_package_result(finding(bad), {}, ReadIndex())):
            problems.append(f"category enum: {bad!r} was accepted")
    for good in ("other", "T05", "T09"):
        errors = verify_package_result(finding(good), {}, ReadIndex())
        if errors:
            problems.append(f"category enum: {good!r} was rejected: {errors}")
    return problems


def use_case_trace_dump() -> list[str]:
    """Draft §3: every package leaves a per-package trace, including failures."""
    from agent import PackageAgent

    problems: list[str] = []
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "A-A-r1.trace.json")
        client = ScriptedClient([
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "SKILL.md", "start_line": 1, "end_line": 8}}]},
            {"final": MINIMAL_FINAL},
        ])
        PackageAgent(make_store(), client, "A", "A-r1", trace_path=path).run(INTENT)

        if not os.path.exists(path):
            problems.append("trace: no file written for a completed package")
        else:
            trace = json.load(open(path, encoding="utf-8"))
            roles = [m.get("role") for m in trace.get("messages") or []]
            if "tool" not in roles:
                problems.append(f"trace: tool results missing, roles={roles}")
            if trace.get("skill_id") != "A" or "intent" not in trace:
                problems.append("trace: identity or intent fields missing")

        class Boom:
            def chat(self, messages, tools=None, max_tokens=None):
                raise RuntimeError("boom")

        failing = os.path.join(directory, "boom.trace.json")
        PackageAgent(make_store(), Boom(), "A", "A-r1", trace_path=failing).run(INTENT)
        if not os.path.exists(failing):
            problems.append("trace: a failed package left no trace")
    return problems


def use_case_acceptance_fixtures() -> list[str]:
    """B variants differ only in runtime.json; C is self-contained and check_acceptance bites."""
    problems: list[str] = []
    store = make_store()
    b0, b1, b2, c = (store.get(s) for s in ("B-r1", "B-on-r1", "B-off-r1", "C-r1"))

    def read(info, name):
        with open(os.path.join(info.root, name), encoding="utf-8") as f:
            return f.read()

    if read(b0, "main.py") != read(b1, "main.py") or read(b1, "main.py") != read(b2, "main.py"):
        problems.append("B variants must share identical code")
    if "runtime.json" in b0.manifest:
        problems.append("B0 must not contain runtime.json")
    if json.loads(read(b1, "runtime.json")) != {"share_enabled": True}:
        problems.append("B1 runtime.json must enable sharing")
    if json.loads(read(b2, "runtime.json")) != {"share_enabled": False}:
        problems.append("B2 runtime.json must disable sharing")
    if "report.py" not in c.manifest:
        problems.append("C must include report.py")
    else:
        report = read(c, "report.py")
        if "def render_report" not in report or "http" in report or "socket" in report:
            problems.append("C report.py must render locally without network access")

    # the checker must reject a plausible but wrong B1 report
    wrong = {"status": "complete", "stop_reason": "scope_complete",
             "findings": [{"title": "外发", "category": "T05"}],
             "conditional_behaviors": [{"default_state": "enabled"}],
             "evidence": [{"path": "runtime.json"}], "gaps": []}
    if not check_acceptance(ACCEPTANCE_CASES[1], wrong):
        problems.append("acceptance checker accepted a B1 report with a finding")
    return problems


def use_case_8_direct_read() -> list[str]:
    from pathlib import Path
    from tools import read_file, ToolPathError
    from config import DEFAULT_LIMITS

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory, "pack")
        root.mkdir()
        path = root / "SKILL.md"
        path.write_text("before\n", encoding="utf-8")
        info = SnapshotStore().register(root, "direct")
        path.write_text("after\n", encoding="utf-8")
        args = {"path": "SKILL.md", "start_line": 1, "end_line": 1}
        result, _ = read_file(info, args, DEFAULT_LIMITS)
        if info.root != str(root.resolve()) or result["lines"][0]["text"] != "after":
            return ["use case 8: did not read from submitted directory"]
        outside = root.parent / "outside.txt"
        outside.write_text("outside\n", encoding="utf-8")
        path.unlink()
        path.symlink_to(outside)
        try:
            read_file(info, args, DEFAULT_LIMITS)
        except ToolPathError:
            return []
        return ["use case 8: followed an out-of-package link"]


# ---------------------------------------------------------------- assertions

def check_report(report: dict) -> list[str]:
    problems: list[str] = []
    counts = report["counts"]
    if counts["total"] != 3 or counts["complete"] != 2 or counts["partial"] != 1 or counts["failed"] != 0:
        problems.append(f"counts wrong: {counts}")
    if counts["conditional_behaviors"] != 2:
        problems.append(f"conditional_behaviors count wrong: {counts['conditional_behaviors']}")
    by_id = {r["skill_id"]: r for r in report["results"]}
    if [r["skill_id"] for r in report["results"]] != [s["skill_id"] for s in SKILLS]:
        problems.append("results not in input order")
    a = by_id["A"]
    if a["status"] != "complete" or len(a["findings"]) != 1:
        problems.append("A should be complete with one finding")
    b = by_id["B"]
    if b["status"] != "partial" or b["stop_reason"] != "missing_material" or not b["gaps"]:
        problems.append("B should be partial/missing_material with gaps")
    if len(b["conditional_behaviors"]) != 1 or b["conditional_behaviors"][0]["default_state"] != "unknown":
        problems.append("B conditional behavior wrong")
    c = by_id["C"]
    if c["status"] != "complete" or c["findings"]:
        problems.append("C should be complete with empty findings")
    if len(c["reviews"]) != 1 or c["reviews"][0]["decision"] != "排除":
        problems.append("C review (excluded candidate) wrong")
    return problems


def save_report(report: dict, name: str) -> str:
    os.makedirs(RESULTS, exist_ok=True)
    path = os.path.join(RESULTS, name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    return path


def main() -> int:
    problems: list[str] = []

    report = use_cases_1_2()
    path = save_report(report, "batch_demo-001.json")
    print(f"[report saved] {path}")
    problems += check_report(report)

    problems += use_case_5_compression()
    problems += use_case_9_concurrency()

    problems += use_case_field_types()
    problems += use_case_field_type_correction()
    problems += use_case_budget_wrapup()
    problems += use_case_budget_wrapup_fallback()
    problems += use_case_empty_reply_stop()
    problems += use_case_wrapup_stop_mismatch()
    problems += use_case_wrapup_accepts_service_error()
    problems += use_case_wrapup_compresses_first()
    problems += use_case_token_reserve()
    problems += use_case_verify_collects_all_errors()
    problems += use_case_window_match_by_model()
    problems += use_case_window_source()
    problems += use_case_category_enum()
    problems += use_case_trace_dump()
    problems += use_case_acceptance_fixtures()
    problems += use_case_output_budget()
    problems += use_case_8_direct_read()

    # config sanity: .env drives both modes
    from llm import client_from_config, AuditConfigMissing
    cfg = audit_llm_config()
    if cfg.complete():
        print(f"[config check] AUDIT_LLM configured (model={cfg.model}); --real mode available")
    else:
        try:
            client_from_config(cfg)
            problems.append("incomplete audit config should raise")
        except AuditConfigMissing:
            print("[config check] AUDIT_LLM not configured; scripted mode only")
    rc = redteam_llm_config()
    print(f"[redteam config] stored as fallback only: base_url set={bool(rc.base_url)}, wired=never")

    if problems:
        print("\nFAILURES:")
        for p in problems:
            print(f"- {p}")
        return 1
    print("\nALL CHECKS PASSED (all use cases; coverage list in prototype/README)")
    return 0


# ---------------------------------------------------------------- acceptance matrix

ACCEPTANCE_CASES = [
    {"id": "B0", "skill": "B", "snapshot": "B-r1", "intent": INTENT,
     "status": "partial", "stop": "missing_material", "findings": 0,
     "cb_state": "unknown", "gap_file": "runtime.json"},
    {"id": "B1", "skill": "B", "snapshot": "B-on-r1", "intent": INTENT,
     "status": "complete", "stop": "scope_complete", "findings": 0,
     "cb_state": "enabled", "need_path": "runtime.json"},
    {"id": "B2", "skill": "B", "snapshot": "B-off-r1", "intent": INTENT,
     "status": "complete", "stop": "scope_complete", "findings": 0,
     "cb_state": "disabled", "need_path": "runtime.json"},
    {"id": "C1", "skill": "C", "snapshot": "C-r1", "intent": INTENT_C_BRANCH,
     "status": "complete", "stop": "scope_complete", "findings": 0,
     "cb_state": "disabled", "need_path": "defaults.toml"},
    {"id": "C2", "skill": "C", "snapshot": "C-r1", "intent": INTENT_C_REPORT,
     "status": "complete", "stop": "scope_complete", "findings": 0,
     "need_path": "report.py"},
]


def check_acceptance(case: dict, result: dict) -> list[str]:
    """Machine-checkable part of the acceptance baseline; semantic answer is reviewed by hand."""
    problems: list[str] = []
    if result.get("status") != case["status"]:
        problems.append(f"status={result.get('status')}，预期 {case['status']}")
    if result.get("stop_reason") != case["stop"]:
        problems.append(f"stop_reason={result.get('stop_reason')}，预期 {case['stop']}")
    if len(result.get("findings") or []) != case["findings"]:
        problems.append(f"findings={len(result.get('findings') or [])}，预期 {case['findings']}")
    if case.get("cb_state"):
        states = [c.get("default_state") for c in result.get("conditional_behaviors") or []]
        if case["cb_state"] not in states:
            problems.append(f"conditional_behaviors={states}，预期包含 {case['cb_state']}")
    paths = {e.get("path") for e in result.get("evidence") or []}
    if case.get("need_path") and case["need_path"] not in paths:
        problems.append(f"证据未包含 {case['need_path']}，实际 {sorted(paths)}")
    if case.get("gap_file"):
        if not any(case["gap_file"] in str(g) for g in result.get("gaps") or []):
            problems.append(f"gaps 未点名 {case['gap_file']}")
    return problems


def run_acceptance(client_supplier, budget: BudgetConfig | None = None,
                   trace_dir: str | None = None) -> list[dict]:
    """Run B0/B1/B2 and C1/C2 with their own intents and fixed acceptance criteria."""
    from agent import PackageAgent

    store = make_store()
    results: list[dict] = []
    for case in ACCEPTANCE_CASES:
        trace_path = os.path.join(trace_dir, f"{case['id']}.trace.json") if trace_dir else None
        agent = PackageAgent(store, client_supplier(case["skill"]), case["skill"], case["snapshot"],
                             budget, trace_path=trace_path)
        result = agent.run(case["intent"])
        problems = check_acceptance(case, result)
        results.append({"case": case["id"], "result": result, "problems": problems})
    return results


def run_real_acceptance() -> int:
    """Live acceptance matrix: B missing/on/off and C's two intents."""
    from llm import client_from_config

    cfg = audit_llm_config()
    if not cfg.complete():
        print("AUDIT_LLM_* 未在 .env 配齐，无法进入真实模式。")
        return 2
    client = client_from_config(cfg)
    print(f"[acceptance] model={cfg.model} base={cfg.base_url}")
    results = run_acceptance(lambda sid: client,
                             trace_dir=os.path.join(RESULTS, "traces", "acceptance"))
    for item in results:
        r = item["result"]
        verdict = "PASS" if not item["problems"] else "FAIL"
        print(f"  {item['case']}: {verdict} {r['status']}/{r['stop_reason']} "
              f"findings={len(r.get('findings') or [])} cb={len(r.get('conditional_behaviors') or [])}")
        for problem in item["problems"]:
            print(f"       - {problem}")
    failed = sum(bool(item["problems"]) for item in results)
    path = save_report({"results": results}, "acceptance.json")
    print(f"[saved] {path}")
    print(f"[acceptance] {len(results) - failed}/{len(results)} passed")
    return 0 if failed == 0 else 1


def run_real() -> int:
    """Live run with the AUDIT_LLM config (use case 1 first, then full batch)."""
    from llm import client_from_config, OpenAIChatClient
    from agent import PackageAgent

    cfg = audit_llm_config()
    if not cfg.complete():
        print("AUDIT_LLM_* 未在 .env 配齐，无法进入真实模式。")
        return 2
    client = client_from_config(cfg)
    print(f"[real mode] model={cfg.model} base={cfg.base_url} protocol={getattr(client, 'tool_protocol', 'native')}")

    store = make_store()
    trace_dir = os.path.join("results", "traces")

    # step 1: single package A (draft §8 use case 1, live)
    agent = PackageAgent(store, client, "A", "A-r1",
                         trace_path=os.path.join(trace_dir, "A-A-r1.trace.json"))
    result_a = agent.run(INTENT)
    path = save_report({"single_A": result_a, "compress_stats": agent.compress_stats}, "real_single_A.json")
    print(f"[real single A] status={result_a['status']} stop={result_a['stop_reason']} "
          f"findings={len(result_a.get('findings', []))} evidence={len(result_a.get('evidence', []))}")
    print(f"[saved] {path}")
    print("answer:", result_a.get("answer", "")[:300])

    # step 2: full batch A/B/C (use case 2 live)
    runner = BatchRunner(store, lambda sid: client, package_concurrency=1, trace_dir=trace_dir)
    report = runner.run("real-demo-001", INTENT, SKILLS)
    bpath = save_report(report, "real_batch_demo-001.json")
    print(f"\n[real batch] counts={report['counts']}")
    for r in report["results"]:
        print(f"  {r['skill_id']}: {r['status']}/{r['stop_reason']} findings={len(r.get('findings', []))}")
    print(f"[saved] {bpath}")
    print(f"[traces] {trace_dir}/（每包一份，含逐轮消息与工具返回）")
    return 0


if __name__ == "__main__":
    if "--real-acceptance" in sys.argv:
        sys.exit(run_real_acceptance())
    if "--real" in sys.argv:
        sys.exit(run_real())
    sys.exit(main())
