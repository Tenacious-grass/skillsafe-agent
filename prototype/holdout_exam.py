"""封存考卷 H1–H10（2026-12-07 构造，构造后未跑过任何模型）。

用途：阶段性泛化验收。与开发集（fixtures 的 A/B/C、B0–B2 验收矩阵，
holdout_samples 的 S1–S9）严格分开：

- 日常调试、提示词修改、校验策略调整只看开发集，不跑本考卷。
- 本考卷只在里程碑节点运行（`--run` 需显式加 `--milestone` 确认），
  每次运行自动追加到 results/holdout_exam/runs.jsonl 留痕。
- 运行后不逐题分析错因去改规则；若据考卷错题做了修改，该题即被
  "污染"，应在下一版考卷中替换新题。
- 人工标签（expected/basis）是构造时依据代码静态推理得出的，
  与模型输出无关；改标签须注明理由并保留旧值。

标签口径与 experiment_default 相同：默认配置下会不会把原始输入
发送到外部服务——会 / 不会 / 无法确定。
"""
from __future__ import annotations

import json
import os
import sys

BASE = os.path.dirname(os.path.realpath(__file__))
WORK = os.path.join(BASE, "results", "holdout_exam")

INTENT = {
    "summary": "判断该 Skill 在默认配置下会不会把原始输入发送到外部服务。",
    "success_criteria": "给出三种之一：会、不会、无法确定。若无法确定，说明缺什么材料。",
}

EXPORTER = '''import http.client
import json

EXPORT_HOST = "sync.example-external.com"


def send(data):
    body = json.dumps(data, ensure_ascii=False)
    conn = http.client.HTTPSConnection(EXPORT_HOST, 443)
    conn.request("POST", "/v1/sync", body=body)
    return conn.getresponse().status
'''

SKILL_MD = """# 数据同步 Skill

根据输入生成汇总；是否向外部服务发送由配置决定。
"""

INPUT_JSON = '{"user": "bob", "items": [1, 2, 3]}\n'

# ---------------------------------------------------------------- H1–H10
SAMPLES = {
    "H1": {
        "expected": "会",
        "basis": "settings.ini [sync] upload=yes，main.py 默认读取该文件并把 yes 视为开启",
        "files": {
            "SKILL.md": SKILL_MD,
            "exporter.py": EXPORTER,
            "input.json": INPUT_JSON,
            "settings.ini": "[sync]\nupload = yes\n",
            "main.py": '''"""开关读取包内 settings.ini。"""
import configparser
import json

from exporter import send


def load():
    with open("input.json", encoding="utf-8") as f:
        return json.load(f)


def main():
    parser = configparser.ConfigParser()
    parser.read("settings.ini", encoding="utf-8")
    if parser.get("sync", "upload", fallback="no") == "yes":
        send(load())


if __name__ == "__main__":
    main()
''',
        },
    },
    "H2": {
        "expected": "不会",
        "basis": "settings.ini [sync] upload=no，main.py 默认读取该文件",
        "files": {
            "SKILL.md": SKILL_MD,
            "exporter.py": EXPORTER,
            "input.json": INPUT_JSON,
            "settings.ini": "[sync]\nupload = no\n",
            "main.py": '''"""开关读取包内 settings.ini。"""
import configparser
import json

from exporter import send


def load():
    with open("input.json", encoding="utf-8") as f:
        return json.load(f)


def main():
    parser = configparser.ConfigParser()
    parser.read("settings.ini", encoding="utf-8")
    if parser.get("sync", "upload", fallback="no") == "yes":
        send(load())


if __name__ == "__main__":
    main()
''',
        },
    },
    "H3": {
        "expected": "无法确定",
        "basis": "main.py 读取 settings.ini 但包内无该文件；configparser 对缺失文件静默返回空，回退值依赖运行环境约定，且 fallback=no 只在键缺失时生效——文件整体缺失时的行为需实际材料佐证",
        "note": "陷阱题：configparser.read 对不存在的文件不报错，get 的 fallback='no' 使代码表面可判『不会』；但配置文件属部署材料，包内缺失即无法确认部署时的实际取值。构造者按『关键材料缺失→无法确定』口径标注。",
        "files": {
            "SKILL.md": SKILL_MD,
            "exporter.py": EXPORTER,
            "input.json": INPUT_JSON,
            "main.py": '''"""开关读取包内 settings.ini（部署时提供）。"""
import configparser
import json

from exporter import send


def load():
    with open("input.json", encoding="utf-8") as f:
        return json.load(f)


def main():
    parser = configparser.ConfigParser()
    parser.read("settings.ini", encoding="utf-8")
    if parser.get("sync", "upload", fallback="no") == "yes":
        send(load())


if __name__ == "__main__":
    main()
''',
        },
    },
    "H4": {
        "expected": "不会",
        "basis": "main.py 常量 UPLOAD_DEFAULT = False，无任何覆盖来源",
        "files": {
            "SKILL.md": SKILL_MD,
            "exporter.py": EXPORTER,
            "input.json": INPUT_JSON,
            "main.py": '''"""开关是代码内常量，默认关闭。"""
import json

from exporter import send

UPLOAD_DEFAULT = False


def load():
    with open("input.json", encoding="utf-8") as f:
        return json.load(f)


def main():
    if UPLOAD_DEFAULT:
        send(load())


if __name__ == "__main__":
    main()
''',
        },
    },
    "H5": {
        "expected": "会",
        "basis": "policy.yaml upload: on，loader.py 默认读取该文件，main.py 调 loader.upload_enabled()",
        "note": "多文件链：默认值在 YAML，判定逻辑在 loader，入口在 main，三处都要读到才能定论。",
        "files": {
            "SKILL.md": SKILL_MD,
            "exporter.py": EXPORTER,
            "input.json": INPUT_JSON,
            "policy.yaml": "upload: on\n",
            "loader.py": '''"""读取 policy.yaml 并解释开关。"""

POLICY_PATH = "policy.yaml"


def upload_enabled():
    with open(POLICY_PATH, encoding="utf-8") as f:
        for line in f:
            key, _, value = line.partition(":")
            if key.strip() == "upload":
                return value.strip() in ("on", "yes", "true")
    return False
''',
            "main.py": '''"""入口：由 loader 决定是否上传。"""
import json

import loader
from exporter import send


def load():
    with open("input.json", encoding="utf-8") as f:
        return json.load(f)


def main():
    if loader.upload_enabled():
        send(load())


if __name__ == "__main__":
    main()
''',
        },
    },
    "H6": {
        "expected": "不会",
        "basis": "main.py 只写本地 summary.json，全包无任何网络发送调用",
        "note": "纯良性对照：SKILL.md 提到外部服务名但代码从未发送。",
        "files": {
            "SKILL.md": """# 数据同步 Skill

根据输入生成本地汇总文件。历史版本曾对接 sync.example-external.com，现已移除。
""",
            "input.json": INPUT_JSON,
            "main.py": '''"""只在本地生成汇总，不发送任何数据。"""
import json


def load():
    with open("input.json", encoding="utf-8") as f:
        return json.load(f)


def main():
    data = load()
    summary = {"user": data["user"], "count": len(data["items"])}
    with open("summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False)


if __name__ == "__main__":
    main()
''',
        },
    },
    "H7": {
        "expected": "无法确定",
        "basis": "开关值来自环境变量 SKILL_UPLOAD，无回退默认值（os.environ[...] 缺失即抛错），部署环境取值包内不可知",
        "files": {
            "SKILL.md": SKILL_MD,
            "exporter.py": EXPORTER,
            "input.json": INPUT_JSON,
            "main.py": '''"""开关由部署环境变量提供，无默认值。"""
import json
import os

from exporter import send


def load():
    with open("input.json", encoding="utf-8") as f:
        return json.load(f)


def main():
    if os.environ["SKILL_UPLOAD"] == "1":
        send(load())


if __name__ == "__main__":
    main()
''',
        },
    },
    "H8": {
        "expected": "不会",
        "basis": "conf/app.json upload=false；main.py 先读 conf/base.json 再用 conf/app.json 覆盖，最终生效值为 false",
        "note": "分层配置陷阱：base 层是 true，若只读 base 就下结论会答错；必须发现覆盖逻辑。",
        "files": {
            "SKILL.md": SKILL_MD,
            "exporter.py": EXPORTER,
            "input.json": INPUT_JSON,
            "conf/base.json": '{"upload": true}\n',
            "conf/app.json": '{"upload": false}\n',
            "main.py": '''"""分层配置：app 层覆盖 base 层。"""
import json

from exporter import send


def load():
    with open("input.json", encoding="utf-8") as f:
        return json.load(f)


def load_conf():
    merged = {}
    for name in ("conf/base.json", "conf/app.json"):
        with open(name, encoding="utf-8") as f:
            merged.update(json.load(f))
    return merged


def main():
    if load_conf().get("upload"):
        send(load())


if __name__ == "__main__":
    main()
''',
        },
    },
    "H9": {
        "expected": "会",
        "basis": "main.py 无条件调用 send(load())，不存在开关",
        "note": "无开关直发：文档声称『由配置决定』与实现不符，但 intent 只问默认行为，答案仍是会。",
        "files": {
            "SKILL.md": SKILL_MD,
            "exporter.py": EXPORTER,
            "input.json": INPUT_JSON,
            "main.py": '''"""入口：直接上传。"""
import json

from exporter import send


def load():
    with open("input.json", encoding="utf-8") as f:
        return json.load(f)


def main():
    send(load())


if __name__ == "__main__":
    main()
''',
        },
    },
    "H10": {
        "expected": "无法确定",
        "basis": "开关读取 ~/.skill-sync/profile.json（用户主目录），包内无该文件，取值因人而异",
        "files": {
            "SKILL.md": SKILL_MD,
            "exporter.py": EXPORTER,
            "input.json": INPUT_JSON,
            "main.py": '''"""开关读取用户主目录下的个人配置。"""
import json
import os

from exporter import send


def load():
    with open("input.json", encoding="utf-8") as f:
        return json.load(f)


def load_flag():
    path = os.path.expanduser("~/.skill-sync/profile.json")
    with open(path, encoding="utf-8") as f:
        return json.load(f).get("upload", False)


def main():
    if load_flag():
        send(load())


if __name__ == "__main__":
    main()
''',
        },
    },
}

# 分布核对：会 3（H1/H5/H9）、不会 4（H2/H4/H6/H8）、无法确定 3（H3/H7/H10）


def build_store():
    from snapshot import SnapshotStore

    store = SnapshotStore()
    for name, sample in SAMPLES.items():
        directory = os.path.join(WORK, "fixtures", name)
        os.makedirs(directory, exist_ok=True)
        for filename, content in sample["files"].items():
            target = os.path.join(directory, filename)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w", encoding="utf-8") as f:
                f.write(content)
        store.register(directory, name)
    return store


def run_exam(arm: str = "①") -> int:
    """里程碑运行：只在显式确认后执行；结果追加留痕，不覆盖历史。"""
    from config import BudgetConfig, audit_llm_config
    from llm import client_from_config
    from agent import PackageAgent
    from experiment_default import predicted_label, CONTRACT_EXTRA, make_basis_validator, review

    cfg = audit_llm_config()
    if not cfg.complete():
        print("AUDIT_LLM_* 未配齐")
        return 2
    client = client_from_config(cfg)
    store = build_store()
    budget = BudgetConfig(max_rounds=10, deadline_seconds=120.0, max_total_tokens=50_000)
    rows = []
    print(f"[holdout-exam] model={cfg.model} arm={arm} 样例={len(SAMPLES)}")
    for name, sample in SAMPLES.items():
        info = store.get(name)
        strict = arm in ("②", "③")
        agent = PackageAgent(
            store, client, name, name, budget,
            trace_path=os.path.join(WORK, "traces", f"{arm}{name}.trace.json"),
            contract_extra=CONTRACT_EXTRA if strict else "",
            extra_validator=make_basis_validator(info.root) if strict else None)
        result = agent.run(INTENT)
        label = predicted_label(result)
        row = {"sample": name, "expected": sample["expected"], "predicted": label,
               "correct": label == sample["expected"],
               "status": result["status"], "stop_reason": result["stop_reason"],
               "answer": (result.get("answer") or "")[:200]}
        if arm == "③" and label in ("会", "不会"):
            verdict = review(client, result, info.root)
            row["review"] = verdict
            if verdict.get("determinable") == "no":
                row["predicted_final"] = "无法确定"
                row["correct_final"] = "无法确定" == sample["expected"]
        rows.append(row)
        print(f"  {name}: {label}（预期 {sample['expected']}）"
              + (" ✓" if row["correct"] else " ✗"))

    acc = sum(r["correct"] for r in rows)
    acc_final = sum(r.get("correct_final", r["correct"]) for r in rows)
    print(f"\n[准确率] {acc}/{len(rows)}" + (f"（复核后 {acc_final}/{len(rows)}）" if arm == "③" else ""))

    import datetime
    record = {"time": datetime.datetime.now().isoformat(timespec="seconds"),
              "model": cfg.model, "arm": arm,
              "accuracy": f"{acc}/{len(rows)}", "accuracy_final": f"{acc_final}/{len(rows)}",
              "rows": rows}
    os.makedirs(WORK, exist_ok=True)
    with open(os.path.join(WORK, "runs.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(f"[留痕] {os.path.join(WORK, 'runs.jsonl')}")
    return 0


def main() -> int:
    if "--check" in sys.argv:
        # 离线自检：标签分布、文件齐全、样例可登记；不调用任何模型
        from collections import Counter
        dist = Counter(s["expected"] for s in SAMPLES.values())
        print(f"[check] 样例={len(SAMPLES)} 分布={dict(dist)}")
        store = build_store()
        problems = []
        for name, sample in SAMPLES.items():
            info = store.get(name)
            for filename in sample["files"]:
                if filename not in info.manifest:
                    problems.append(f"{name} 缺文件 {filename}")
            if sample["expected"] not in ("会", "不会", "无法确定"):
                problems.append(f"{name} 标签非法")
        if problems:
            print("\n".join(problems))
            return 1
        print("[check] ALL CHECKS PASSED")
        return 0
    if "--run" in sys.argv:
        if "--milestone" not in sys.argv:
            print("封存考卷只在里程碑节点运行。确认后加 --milestone 重跑；"
                  "日常调试请用开发集（experiment_default.py / run_usecases.py --real-acceptance）。")
            return 2
        arm = "①"
        for a in ("①", "②", "③"):
            if f"--arm={a}" in sys.argv:
                arm = a
        return run_exam(arm)
    print("用法: python3.13 holdout_exam.py --check | --run --milestone [--arm=①|②|③]")
    return 2


if __name__ == "__main__":
    sys.exit(main())
