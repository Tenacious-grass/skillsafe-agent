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

批量评测运行器（`results/` 内，不入库）支持并发（[实现细节方案 §7](../docs/方案草案/03-实现细节方案-两轮审查修订版.md) 评测运行器并发条款）：外部测试库 `results/stb_all.py` 与 S1–S9 单组 `results/flow_state_s19.py` 均接受 `--concurrency N`（默认 1 串行）。N 不应超过服务端并行槽位数（llama.cpp `/props` 的 `total_slots`，当前审读端点为 4）；每例独占快照登记、会话、预算与轨迹，模型客户端实例共享。`stb_all.py` 另支持 `--only <id,…>`（子集复跑）与 `--out/--trace-dir`（对照跑写入独立目录，避免污染基线）；判分、断点续跑与连续 3 例服务故障熔断不变，并发数与墙钟时间记入 `summary.json` 的 `_meta`。批次引擎 `BatchRunner` 的包并发上限（1/2）是产品调度设计，与评测运行器并发相互独立。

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
| `tools.py` | §4 三种只读工具 | list_files / search_files / read_file，游标绑定快照与工具，EOF/超长行/编码边界；search 命中片段前 24 字符/总长 80（瘦身），无 match_line；工具集固定三种，不设记忆检索工具 |
| `agent.py` | §3 §4 §5 单包会话 | 系统审计规则和 T01–T09 释义、目录与预扫首条消息、工具循环、压缩触发、最终 JSON 校验与修正、状态判定；提取/复核单轮辅助调用（`extract_facts` / `check_conclusion`，不带工具、不进审读会话）与能力卡 |
| `compress.py` | §4 上下文压缩 | 分级压缩：第一级 `strip_tool_envelopes` 程序无损剥壳（零调用），第二级摘要+逐位置核对（已证实/待校正/待核实）兜底；记忆块在第二级注入 |
| `memory.py` | §4 单包证据记忆 | PackageMemory：写入门+四步决策（ADD/UPDATE/DELETE/NOOP，纯程序比对）、按位置检索、压缩注入块；进程内、按包隔离 |
| `review.py` | §5 按需复核 | 结构化复核辅助函数，尚未接入主循环 |
| `verify.py` | §4 §5 §6 | 读段索引、证据核验（引用必须在已读行段内）、状态×停止原因矩阵、预扫规则；记忆写入门 `validate_memory_entry`（封闭字段集、引文在所引行段内、已读、按包作用域、不可信标记）；结构一致性（确定默认行为的 answer 不得配空的 conditional_behaviors） |
| `report.py` | §6 §7 | report_version 1.0 组装、counts（含 conditional_behaviors）、失败外壳、请求指纹 |
| `batch.py` | §7 | 包并发 1/2、指纹登记与冲突拒绝、单包异常隔离、批次指标 |
| `llm.py` | §4 §7 | 配置驱动客户端（OpenAI 兼容）+ ScriptedClient 脚本替身 + SummarizingClient；可选 `response_format`（服务端拒绝时降级并记录）与 `capability_card` |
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
- 轨迹留档：每个包写出 trace JSON，含每轮工具返回与最终提交正文；失败、收尾终止的包同样落盘。轨迹同时含能力卡（模型、窗口及来源、工具协议、采样、可复现性）与辅助调用记录。
- 辅助调用角色：提取与复核单轮调用不携带工具、不修改审读会话消息，用量计入包预算；坏 JSON、非法 decision、缺 facts 时返回 None 并记录原因；不支持 `response_format` 的旧客户端走纯 JSON 路径。服务端拒绝结构化输出时降级重试一次并在客户端状态留痕。
- 记忆写入门：封闭字段集之外的键（如 category、verdict、instruction）被拒；引文不在所引行段内、行段未读、路径越清单、跨包/跨快照作用域、缺 `untrusted_package` 标记均被拒；包内指令性文字只能以逐字引文加出处的形式作为事实通过。
- 单包证据记忆：ADD/NOOP/UPDATE/DELETE 四步决策各有用例（DELETE 由目录内容变化触发，仅程序判定）；提取次数上限生效；`memory_enabled=False` 时完全跳过提取（默认值，真实入口显式开启）；压缩注入块带出处与不可信标记；轨迹含 memory 记录（entries/decisions/extracts）。
- 提取攒批：新读行段累积到 `memory_flush_lines`（默认 120 行）才提取一次；压缩执行前与收尾提交前各有一个 flush 时点；小读取保持 pending 不调用；flush 尊重次数上限与 token 预留线。
- 分级压缩：第一级剥掉旧 tool 消息的 JSON 外壳、原文逐字保留（错误返回与非 tool 消息不动，二次执行无操作）；小窗口下第一级先于摘要执行；仍超阈值才走第二级。轨迹含 strip_stats。
- 工具瘦身与指引：search 命中无 match_line、snippet ≤80 字符、命中点前导 24 字符；参数/路径/游标/未知工具四类错误均带固定 hint；工具集断言恰为三种只读工具。
- 结构一致性：answer 为「会」且 conditional_behaviors 为空时被拒，错误点名该字段，同一会话补上条件路径后被接受；answer 为「无法确定」且数组为空时通过。
- 预算维度：`budget_exhausted` 的轨迹记录 `budget_dimension`（rounds／deadline／tokens），gaps 追加对应的一句；停止原因枚举不变。
- 无进展收尾：同一行段连续重复读取 3 轮（首次读取不计）且无提交尝试，即以 `no_progress` 收尾；其间读到新行段则计数清零，会话继续。
- 报告侧引文校验：evidence 不带 `quote` 的释义型 fact 照常通过；`quote` 逐字在所引行段内通过；不在行段内被拒且错误点名证据 id（「引用待校正」），同会话改正后被接受；所引行段未读同样被拒。
- 修正回路封顶：连续 2 次提交未通过解析或校验即按 `invalid_output` 收尾（不再烧满轮数预算），合法的收尾提交保留证据；两次失败之间回到工具取证则计数清零。
- 复核边界：一次正常审读的轨迹中复核调用为 0（复核角色未接入主循环，边界条款见 03 §5）。
- 验收矩阵：B0/B1/B2 三组代码完全相同、只差 `runtime.json`；C 有独立的 `report.py` 并拆成两个 intent。`check_acceptance` 能拒绝错误 findings 与错误条件状态。
- 批次按输入顺序返回，counts 总和等于送检数。

## 已知边界

- 请求指纹登记在同一批次执行器实例内生效；相同请求仍会重新执行，尚未实现任务或结果复用（§7）。
- 模型可在原会话回读并填写报告的 `reviews`；独立的复核角色接口（`check_conclusion`）已实现并冒烟通过，维持不接入主循环——是否启用由 03 §8 的原会话/新会话对照决定（边界条款见 03 §5，2026-12-10）。接入后复核返回也只进轨迹，不改报告字段。
- 能力卡如实记录不可复现：客户端发送 `temperature=0` 但不发送种子，服务端采样（如 llama.cpp seed=-1）不受控；运行间波动须靠重复对照，不能靠单次结果。
- 记忆为进程内单包对象，包结束即销毁；跨包长期记忆与外部存储（Redis 等）明确不做，重估触发条件见 03 §4。`PackageAgent` 默认 `memory_enabled=False`，真实入口需显式开启；报告侧 evidence 的 fact 是否同样按「引文必须在行段内」收紧，由验证模块决定。
- `--real` 在 AUDIT 配置缺失时给出明确指引并退出（exit 2），不会静默失败。
- 证据核验只校验「位置已读、可定位」；「原文能否支持该句话」由模型判断（草案 §5 复核分工）。
- 模型退化仍拦不住，但影响被限制在单次输出内：每次请求带 `max_tokens`，模型写飞时会被截断，历史不会一次性顶满窗口。窗口读不到服务端元数据时按默认 16000 分配额度；服务端不回报 `prompt_tokens` 时退回字符估算，该估算对中文偏低，压缩可能偏晚。复现与对比见[验证记录](../docs/验证记录.md) 2026-11-30。

