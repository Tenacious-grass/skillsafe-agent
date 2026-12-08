# skillsafe-agent 原型

项目版本基线为 Git 标签 `v1.0`，报告格式版本为 `1.0`。[版本说明](../docs/VERSIONING.md)

该原型实现单包审读，支持串行和并发 2 的批次处理。离线用例使用 Python 3.10 或更新版本的标准库，真实模型模式需要 OpenAI SDK 和 `.env` 配置。[实现细节方案](../docs/方案草案/03-实现细节方案-两轮审查修订版.md)

原型直接登记并读取送检目录。报告中的 `snapshot` 字段沿用既有格式，用作上游提供的版本标识。同一版本的证据能否复查取决于上游是否保留该版本。首轮 System 消息包含 AIG 的 T01–T09 分类释义及证据判定指导，User 消息包含 intent、包资料和 JSON 契约。

## 运行

```bash
cd prototype
python3.13 run_usecases.py          # 离线脚本化验证（全部用例，覆盖范围见下）
python3.13 run_usecases.py --real   # 真实模型模式（.env 配齐 AUDIT_LLM_* 后可用）
```

示例使用本机的 `python3.13`，也可用其他满足版本要求的 Python 命令。

脚本模式以 `ALL CHECKS PASSED` 为用例通过信号。`--real` 先审样例 A，再串行审 A/B/C，两份报告均写入 `results/`。只需要单包验收时，复用其中第一次 `PackageAgent.run(INTENT)` 的调用；核对报告中的状态、结论和原文证据，报告文件生成本身不代表验收通过。

`--real` 还会为每个包写一份 `results/traces/<skill_id>-<snapshot>.trace.json`，含逐轮消息、工具返回、最终提交正文、用量与失败原因；失败或收尾终止的包同样落盘。脚本模式不写轨迹。

`--real-acceptance` 单独跑五组固定验收：B0（缺配置）、B1（明确开启）、B2（明确关闭）、C1（默认分享分支）、C2（报表内容）。结果写入 `results/acceptance.json`，每组断言检查终态、stop_reason、findings 数、条件行为状态和关键证据路径。

评测样例分开发集与封存考卷两级（防过拟合约定见[实现细节方案 §8](../docs/方案草案/03-实现细节方案-两轮审查修订版.md)）：

```bash
python3.13 experiment_default.py --real        # 开发集 S1–S9 三组对照（日常调试用）
python3.13 holdout_exam.py --check             # 封存考卷离线自检（不调模型）
python3.13 holdout_exam.py --run --milestone   # 封存考卷 H1–H10，仅里程碑节点运行
```

开发集 = A/B/C、B0–B2 验收矩阵、S1–S9（`holdout_samples.py`，已参与过对照分析）。封存考卷 = H1–H10（`holdout_exam.py`，2026-12-07 构造后未跑过模型），`--run` 不带 `--milestone` 会拒绝执行；每次运行追加留痕到 `results/holdout_exam/runs.jsonl`，不据考卷逐题错因改规则。

需要回看具体样例、工具轨迹和复跑结果时，查阅[验证记录](../docs/验证记录.md)。

## 配置（.env）

- `AUDIT_LLM_BASE_URL / AUDIT_LLM_API_KEY / AUDIT_LLM_MODEL`：正式审读模型，三项齐全后 `--real` 可用。默认命令使用离线脚本替身；`--real` 缺少配置时明确退出，不自动切换为离线模式。
- `AUDIT_LLM_SOURCE_IP`：可选，绑定本机物理网卡 IPv4 以绕开代理 TUN。该地址不在本机时（例如 DHCP 续约后变化）客户端启动即报错并提示更新，不再等到建连时抛 `Errno 49`。留空表示不绑定。
- `REDTEAM_LLM_BASE_URL / REDTEAM_LLM_API_KEY / REDTEAM_LLM_MODEL`：无围栏红队 API，**仅存备用，不接入审读流程**（决策 1）；如需连通性冒烟须经用户确认，结果不作为提示词效果结论。
- `.env` 已被 `.gitignore` 排除；入库模板见 `.env.example`。

## 模块与草案对应

| 文件 | 草案章节 | 职责 |
| --- | --- | --- |
| `snapshot.py` | §2 送检目录与版本标识 | 登记送检目录、列出普通文件与跳过项 |
| `tools.py` | §4 三种只读工具 | list_files / search_files / read_file，游标绑定快照与工具，EOF/超长行/编码边界 |
| `agent.py` | §3 §5 单包会话 | 系统审计规则和 T01–T09 释义、目录与预扫首条消息、工具循环、压缩触发、最终 JSON 校验与修正、状态判定 |
| `compress.py` | §4 上下文压缩 | 触发估算、摘要生成、Harness 逐位置核对（已证实/待校正/待核实三分类） |
| `review.py` | §5 按需复核 | 结构化复核辅助函数，尚未接入主循环 |
| `verify.py` | §4 §5 §6 | 读段索引、证据核验（引用必须在已读行段内）、状态×停止原因矩阵、预扫规则 |
| `report.py` | §6 §7 | report_version 1.0 组装、counts（含 conditional_behaviors）、失败外壳、请求指纹 |
| `batch.py` | §7 | 包并发 1/2、指纹登记与冲突拒绝、单包异常隔离、批次指标 |
| `llm.py` | §7 | 配置驱动客户端（OpenAI 兼容）+ ScriptedClient 脚本替身 + SummarizingClient |
| `fixtures.py` | §6 示例 | A/B/C 样例包（行号对齐草案示例） |

## 离线脚本覆盖

以下编号是 `run_usecases.py` 的运行标签。与设计 §8 对照时，串行与并发报告一致性对应验收表的第 5 项，不代表第 9 项的同名输入与重放已验证。离线脚本使用预设回复。

- 用例 1：A 单包闭环——三处证据引用均通过程序核验，findings 1 条（category other）。
- 用例 2：B partial + missing_material（条件行为 default_state unknown）；C complete + 复核排除记录。
- 用例 5：压缩触发后，摘要中已证实引用全部可定位、无未匹配行段残留，压缩后仍产出完整结论。
- 用例 8（部分）：直接读取登记目录的当前内容，拒绝跟随包外符号链接。
- 用例 9（部分）：并发 1 与并发 2 两份报告逐包语义一致，counts 相同；指标写入 `results/concurrency_compare.json`。
- 字段类型：`scope` 为数组、`scope` 为空、`reviews[].decision` 不在四值内、`gaps` 元素为对象时均被拒绝；合规取值被接受。
- 分类枚举：`findings[].category` 只接受 T01–T09 或 `other`；`null`、越界代码、空串和「other: 事件类型」式自由文本均被拒绝。
- 类型修正回路：数组型 `scope` 被拒后，错误信息点名字段，同一会话重新提交合规结果并被接受。
- 收尾调用：预算耗尽时把预留的最后一轮用于收尾（不提供工具）。提交通过校验则保留其证据；未通过则退化为只含已读行段的外壳，`evidence` 保持为空。
- 空回复停止：连续两次空回复即按 `service_error` 收尾，不再重试到预算耗尽。
- 输出额度：窗口从服务端元数据读取，每次请求携带 `max_tokens`（取配置上限与「窗口 − 已用 − 余量」的较小值，下限 512）；压缩按「窗口 × 阈值」触发，已用量以 `prompt_tokens` 为准。
- 收尾一致性：收尾提交的 `stop_reason` 必须等于触发收尾的原因（`budget_exhausted` 或 `service_error`）；声称 `scope_complete` 等不一致取值时按收尾失败处理，退化为只含已读行段的外壳，并在 `gaps` 写明原因。合法的 `service_error` 收尾保留其证据，不覆盖模型自填的缺口。
- 收尾预算预留：轮数保留整轮，token 按一次输出上限预留；额度触线即进入收尾，不会先烧光预算再收尾。
- 收尾前压缩：历史接近窗口时先压缩再发收尾请求，避免超窗被拒。
- 窗口来源：服务端回报的窗口优先于配置值，服务端不回报时用配置值，都没有时用默认 16000；多模型端点按模型 id 匹配窗口。字段识别 `max_model_len` / `context_length` / `max_context_length`，以及 llama.cpp 的 `meta.n_ctx`（实际加载上下文，非训练上限 `n_ctx_train`）。
- 校验聚合：多处违规在一次校验中全部返回，修正回路不会因单条错误多绕几轮。
- 轨迹留档：每个包写出 trace JSON，含每轮工具返回与最终提交正文；失败、收尾终止的包同样落盘。
- 验收矩阵：B0/B1/B2 三组代码完全相同、只差 `runtime.json`；C 有独立的 `report.py` 并拆成两个 intent。`check_acceptance` 能拒绝错误 findings 与错误条件状态。
- 批次按输入顺序返回，counts 总和等于送检数。

## 已知边界

- 请求指纹登记在同一批次执行器实例内生效；相同请求仍会重新执行，尚未实现任务或结果复用（§7）。
- 模型可在原会话回读并填写报告的 `reviews`；程序尚未接入独立的结构化复核步骤或新会话对照。
- `--real` 在 AUDIT 配置缺失时给出明确指引并退出（exit 2），不会静默失败。
- 证据核验只校验「位置已读、可定位」；「原文能否支持该句话」由模型判断（草案 §5 复核分工）。
- 模型退化仍拦不住，但影响被限制在单次输出内：每次请求带 `max_tokens`，模型写飞时会被截断，历史不会一次性顶满窗口。窗口读不到服务端元数据时按默认 16000 分配额度；服务端不回报 `prompt_tokens` 时退回字符估算，该估算对中文偏低，压缩可能偏晚。复现与对比见[验证记录](../docs/验证记录.md) 2026-11-30。

