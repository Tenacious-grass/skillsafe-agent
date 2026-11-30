# skillsafe-agent 原型

项目版本基线为 Git 标签 `v1.0`，报告格式版本为 `1.0`。[版本说明](../docs/VERSIONING.md)

该原型实现单包审读，支持串行和并发 2 的批次处理。离线用例使用 Python 3.10 或更新版本的标准库，真实模型模式需要 OpenAI SDK 和 `.env` 配置。[实现细节方案](../docs/方案草案/03-实现细节方案-两轮审查修订版.md)

原型直接登记并读取送检目录。报告中的 `snapshot` 字段沿用既有格式，用作上游提供的版本标识。同一版本的证据能否复查取决于上游是否保留该版本。首轮 System 消息包含 AIG 的 T01–T09 分类释义及证据判定指导，User 消息包含 intent、包资料和 JSON 契约。

## 运行

```bash
cd prototype
python3.13 run_usecases.py          # 离线脚本化验证（用例 1/2/5/8-部分/9-部分）
python3.13 run_usecases.py --real   # 真实模型模式（.env 配齐 AUDIT_LLM_* 后可用）
```

示例使用本机的 `python3.13`，也可用其他满足版本要求的 Python 命令。

通过条件：脚本模式输出 `ALL CHECKS PASSED`；真实模式输出单包 A 与整批报告并保存到 `results/`。

## 真实模式实测记录（2026-11-27）

- 端点：`.env` 中 AUDIT_LLM_*（当前临时使用用户提供的 vLLM 端点，模型 qwen3.5-4b-claude-4.6）。
- **网络**：代理 TUN（utun4）会截走发往 REDACTED-NET 的流量导致空回复；通过 `AUDIT_LLM_SOURCE_IP` 绑定物理网卡（httpx `local_address` + `trust_env=False`）绕行。
- **工具调用**：该 vLLM 未开 `--enable-auto-tool-choice`，客户端自动降级为文本协议（`<tool_call {...} </tool_call`），含未闭合/漂移格式的宽容解析（Qwen 原生风格）与出站消息归一化。
- **实测结果**：A complete（8 证据、1 finding：默认外发与声明冲突）；B partial/missing_material（条件外发 finding 保留、default_state=unknown、gaps 写明缺部署配置及影响）；C complete（复核排除、条件行为 disabled）——三包均与草案 §6 示例预期一致。
- **已知观察**：提示词第一轮迭代即生效——补「关键材料缺失必须 missing_material、数据外发不属 T08」规则后，B 从错误的 complete/T08 修正为 partial/missing_material。

## 配置（.env）

- `AUDIT_LLM_BASE_URL / AUDIT_LLM_API_KEY / AUDIT_LLM_MODEL`：正式审读模型，三项齐全后 `--real` 可用；未提供前一律脚本化替身（第二阶段计划决策 3）。
- `REDTEAM_LLM_BASE_URL / REDTEAM_LLM_API_KEY / REDTEAM_LLM_MODEL`：无围栏红队 API，**仅存备用，不接入审读流程**（决策 1）；如需连通性冒烟须经用户确认，结果不作为提示词效果结论。
- `.env` 已被 `.gitignore` 排除；入库模板见 `.env.example`。

## 模块与草案对应

| 文件 | 草案章节 | 职责 |
| --- | --- | --- |
| `snapshot.py` | §2 送检目录与版本标识 | 登记送检目录、列出普通文件与跳过项 |
| `tools.py` | §4 三种只读工具 | list_files / search_files / read_file，游标绑定快照与工具，EOF/超长行/编码边界 |
| `agent.py` | §3 §5 单包会话 | 系统审计规则和 T01–T09 释义、目录与预扫首条消息、工具循环、压缩触发、最终 JSON 校验与修正、状态判定 |
| `compress.py` | §4 上下文压缩 | 触发估算、摘要生成、Harness 逐位置核对（已证实/待校正/待核实三分类） |
| `review.py` | §5 按需复核 | 结构化复核输入输出、新证据核验、reviews 字段归一、new_session 对照桩 |
| `verify.py` | §4 §5 §6 | 读段索引、证据核验（引用必须在已读行段内）、状态×停止原因矩阵、预扫规则 |
| `report.py` | §6 §7 | report_version 1.0 组装、counts（含 conditional_behaviors）、失败外壳、请求指纹 |
| `batch.py` | §7 | 并发 1/2 调度（双上限）、指纹登记与冲突拒绝、单包异常隔离、对照指标 |
| `llm.py` | §7 | 配置驱动客户端（OpenAI 兼容）+ ScriptedClient 脚本替身 + SummarizingClient |
| `fixtures.py` | §6 示例 | A/B/C 样例包（行号对齐草案示例） |

## 已验证行为（对应 §8 验收表）

- 用例 1：A 单包闭环——三处证据引用均通过程序核验，findings 1 条（category null）。
- 用例 2：B partial + missing_material（条件行为 default_state unknown）；C complete + 复核排除记录。
- 用例 5：压缩触发后，摘要中已证实引用全部可定位、无未匹配行段残留，压缩后仍产出完整结论。
- 用例 8（部分）：直接读取登记目录的当前内容，拒绝跟随包外符号链接。
- 用例 9（部分）：并发 1 与并发 2 两份报告逐包语义一致，counts 相同；指标写入 `results/concurrency_compare.json`。
- 批次按输入顺序返回，counts 总和等于送检数。

## 已知边界（与草案/计划声明一致）

- 复用/重放语义仅覆盖当前进程生命周期（§7）。
- new_session 复核对照与指标待实现。上面的真实模型记录为修订前的历史记录。
- `--real` 在 AUDIT 配置缺失时给出明确指引并退出（exit 2），不会静默失败。
- 证据核验只校验「位置已读、可定位」；「原文能否支持该句话」由模型判断（草案 §5 复核分工）。

