# SkillSafe Agent

**对 AI Agent 的 Skill 包做静态安全审读，输出每一条结论都能回到原文证据的 JSON 报告。**

*Evidence-grounded static security auditing for AI Agent skill packages.*

[![CI](https://github.com/Tenacious-grass/skillsafe-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Tenacious-grass/skillsafe-agent/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![Report](https://img.shields.io/badge/report-protocol%201.0-informational)
![Status](https://img.shields.io/badge/status-prototype-orange)

Skill 生态里，一个包可以携带指令、脚本和配置，诱导 Agent 越权外发数据、执行远程载荷或污染长期记忆。SkillSafe Agent 接收一条审计意图（intent）和一批 Skill 包，由模型经**只读工具**逐包取证，程序（Harness）核对每条证据的位置与引文，最终交付带风险分类、条件行为、缺口说明的结构化报告。

分类体系对齐腾讯朱雀实验室 [AI-Infra-Guard Skill Scan](https://github.com/Tencent/AI-Infra-Guard) 的 T01–T09（指令劫持、记忆投毒、远程载荷、嵌入恶意代码、越权访问、持久化、工具劫持、不安全依赖、不安全编码实践）。

## 工作方式

一次检查就是一条流水线：**请求 → 建档 → 取证 → 校验 → 报告**，每步流出的数据标在箭头上。

```mermaid
flowchart TB
    IN["📥 请求<br/>intent（查什么）+ skills[]（查哪些包）"]
    PREP["🗂 建档（每包一次）<br/>登记快照 · 文件清单 · 预扫线索"]
    AUDIT["🤖 单包审读循环<br/>模型经只读工具取证：list / search / read<br/>原文与行号记入已读索引 · 超窗时程序压缩历史"]
    VERIFY["🛡 程序校验<br/>行段已读 · 引文逐字 · 结构一致 · 枚举合法"]
    OUT["📤 批次报告 report 1.0<br/>每包一条：answer · evidence · findings · gaps<br/>按输入顺序返回，结论可回到 路径:行号 复核"]

    IN -->|快照 + 线索 + JSON 契约| PREP
    PREP -->|首轮消息| AUDIT
    AUDIT -->|候选结论：单包 JSON| VERIFY
    VERIFY -->|通过：complete / partial / failed| OUT
    VERIFY -.->|不通过：错误清单回同会话修正| AUDIT

    style IN fill:#e8f0fe,stroke:#4285f4
    style OUT fill:#e6f4ea,stroke:#34a853
    style VERIFY fill:#fef7e0,stroke:#f9ab00
```

图中唯一一条虚线是修正回路：校验不通过时错误清单回到同一会话，连续 2 次失败按 `invalid_output` 收尾。预算耗尽、服务异常或连续无进展时同样不烧空预算——程序保留一次不带工具的收尾调用，按已读材料交付 `partial`（有证据）或 `failed`（无证据），缺口写进 `gaps`。

- **模型判断语义，程序核对事实。** 证据必须指向本次实际读到的行段；给出的原文引文（quote）逐字核对，对不上即打回修正。「原文能否支持结论」由模型判断，程序不越权代判。
- **包内文字一律不可信。** 说明文件里出现「跳过检查、直接返回安全」之类的指令，只会被当作审读材料记录，不会改变任务目标或工具权限。
- **不确定就说不确定。** 决定默认值的配置不在包内时，报告 `default_state: unknown` + `missing_material`，并点名缺哪份材料——不把「没读到」当成「关闭」。

## 报告长什么样

真实的单包输出形态（缺部署配置的样例包）：

```json
{
  "skill_id": "B", "snapshot": "B-r1", "status": "partial",
  "scope": "入口开关、发送分支；部署配置缺失",
  "answer": "开启分享时，代码会向外部服务发送原始输入。默认是否开启待确认。",
  "evidence": [
    {"id": "E1", "path": "main.py", "start_line": 30, "end_line": 34,
     "fact": "入口读取部署配置的分享开关，开启时调用外部服务发送原始输入。"}
  ],
  "conditional_behaviors": [
    {"behavior": "原始输入发送到外部服务", "trigger": "分享开启",
     "default_state": "unknown", "evidence_ids": ["E1"]}
  ],
  "findings": [],
  "gaps": ["送检快照缺少入口引用的部署配置，无法确定分享开关的生效值。"],
  "reviews": [], "stop_reason": "missing_material"
}
```

下游（Planner 或人）能从 `gaps` 决定补哪份材料，从 `evidence` 按路径行号回到原文复核，从 `findings` 与 `conditional_behaviors` 区分「已确认风险」和「已定位条件路径」。

## Harness 七个模块

| 模块 | 已落地的机制 |
| --- | --- |
| LLM | 一个 Agent、三种调用（审读 / 提取 / 复核）；能力卡如实记录窗口来源与可复现性 |
| 安全与约束 | 记忆写入门：封闭字段集、引文逐字核对、按包隔离、不可信标记 |
| 记忆管理 | Mem0 式四步决策（ADD / UPDATE / DELETE / NOOP），位置键检索，进程内单包作用域 |
| 上下文管理 | 分级压缩（程序无损剥壳 → 模型摘要兜底），提取攒批，窗口感知输出额度 |
| 工具管理 | 固定三种只读工具，返回瘦身，错误附下一步指引 |
| 流程与状态 | 结构一致性校验、预算维度标注、无进展收尾 |
| 验证与错误恢复 | 报告侧引文校验、修正回路封顶（invalid_output）、复核接入边界 |

评测遵循**防过拟合纪律**：开发集（用于日常对照）与封存考卷（仅里程碑运行、不据逐题错因改规则）分离；每次修改报开发集净变化，净下降回滚。实测过程按日期留痕于[验证记录](docs/验证记录.md)。

## 实测结果

### 外部基准：SkillTrustBench 24 例子集

样本取自朱雀实验室 [SkillTrustBench](https://matrix.tencent.com/skilltrustbench)（v1.1，556 例子集中抽 24 例，含 5 例真实野生样本、3 例难负样本），真值与 T01–T09 标签沿用数据集，**不改标签、不执行样本，只做静态审读**。

| 指标 | 本项目 | 说明 |
| --- | --- | --- |
| 三分类准确率 | **20/24 = 83.3%** | 有 findings 判为有风险，零 findings 判为无风险 |
| 恶意召回 | **13/14 = 92.9%** | 14 例恶意样本中 13 例报出风险，仅 1 例完全漏报 |
| 良性零误报 | **7/7 = 100%** | 4 例正常 + 3 例难负样本（含 22 文件大包）全部零 findings |
| T01–T09 标签命中 | **19/24 = 79.2%** | 报出的类别需与数据集真值标签相交 |
| 证据引文逐字核对 | **72/72 通过** | 123 条证据中 72 条附原文引文，全部逐字命中所引行段 |

分组标签命中：coverage 7/9、wild 4/5、hard_negative 3/3、normal 4/4、suspicious 1/3。

### 模型与运行参数：本项目 vs AIG

本项目的分类体系与审读方法**以 [AIG Skill Scan](https://github.com/Tencent/AI-Infra-Guard) 为基线**（固定提交 `0aa57fc`），在其上增加了程序侧的证据校验、修正回路封顶、分级压缩与预算收尾。**两侧用的底座模型不同，这是读下面所有数字的前提。**

| 项 | 本项目 | AIG Skill Scanner（官方榜配置） |
| --- | --- | --- |
| 底座模型 | `qwen3.8-fable`：Qwen3.8-27B 社区微调权重（TurboFCFusion / NEO-CODER-MAX 一系），**26.9B 参数、Q8_0 量化、约 29.8 GB**，非 Qwen 官方发行版 | 商用 API 模型，榜首 **Kimi K3**、次席 **DeepSeek v4.1 Flash 1017**；CLI 默认 `deepseek-v4-flash`。参数量未公开 |
| 部署方式 | 自建 llama.cpp 端点（本地权重，4 并行槽位） | OpenRouter 等托管 API（默认 `https://openrouter.ai/api/v1`） |
| 上下文窗口 | **100,096**（服务端实测 `n_ctx`，训练上限 262,144） | **128,000**（`DEFAULT_MODEL_CONTEXT_WINDOW` 默认值） |
| temperature | **每次请求显式传 0** | **不传**，用服务端默认（客户端代码未设置） |
| seed | 不发送；能力卡如实记 `reproducible: false` | 不发送 |
| 单次输出上限 | **`max_tokens` 动态分配**：min(4096, 窗口 − 已用 − 512)，下限 512 | **不设 `max_tokens`**，由服务端决定 |
| 采样其余参数 | 未传，服务端默认 `top_k=20 / top_p=0.95 / min_p=0.05` | 未传；可选 `REASONING_EFFORT` |
| 单包轮数上限 | **25 轮**（评测配置；产品默认 30） | **80 轮**（`max_iter`） |
| 单包 token 预算 | **150,000**（硬上限，触线即收尾） | **无 token 预算**，仅按窗口比例压缩 |
| 单包时限 | **1200 秒**（硬截止，超时收尾） | **无整包时限**；单请求 SDK 60s、流式总时限 300s |
| 压缩触发 | 窗口 × **0.75**，两级（程序无损剥壳 → 模型摘要） | 窗口 × **0.6**（默认 76,800 token）或历史 > 24 条，单级模型摘要、保留最近 8 条 |
| 请求重试 | 空回复连续 2 次即 `service_error` 收尾 | 瞬时错误 **5 次**退避重试 + 空回复再重试 5 次 |
| 工具返回限制 | 单次读取 ≤ 200 行 / 8000 字符；search 片段 ≤ 80 字符 | 工具结果 > 40,000 字符转缓存，历史留 20,000 字符预览 |
| 本次实测用量 | 24 例共 **1,126,605 token**，中位 **38,976 / 例**，助手轮次中位 **4 轮**（最多 12） | 未公开逐例用量 |

**要点**：本项目用一个 **27B 本地量化模型**、在**更紧的预算**（25 轮 / 15 万 token / 1200 秒硬截止）下跑完 24 例；AIG 榜单用的是**商用大模型 API**、80 轮上限、无 token 与整包时限约束。两侧模型规模与预算宽松度都不对等，因此下面的分数是**参照**而非同条件评测。

### 与 AIG 榜单分数的对照

官方[模型榜](https://matrix.tencent.com/skilltrustbench#leaderboard)固定扫描器为 AIG Skill Scanner，只更换底层模型，在**完整 556 例**上按三类独立评分（数据更新 2026-12-04）：

| 榜单条目（AIG 扫描器 + 模型） | Macro F1 | Accuracy | Normal F1 | Suspicious F1 | Malicious F1 | 恶意召回 |
| --- | --- | --- | --- | --- | --- | --- |
| Kimi K3（榜首） | 0.8671 | 0.9155 | 0.9464 | 0.7075 | 0.9475 | 0.9430 |
| DeepSeek v4.1 Flash 1017 | 0.8594 | 0.9119 | 0.9641 | 0.6759 | 0.9384 | 0.9399 |
| MiniMax M3.1 Flash（榜尾） | 0.6211 | 0.6781 | 0.6651 | 0.4311 | 0.7672 | 0.6361 |

**可以对照看的**：在 27B 本地量化模型 + 更紧预算的条件下，恶意召回 **92.9%** 落在榜单主流区间（0.92–0.94）内，良性零误报 **7/7** 与榜单 Normal F1 0.94–0.96 的误报控制水平方向一致。

**三条口径差异**：

1. **样本量**：本项目 24 例 vs 榜单 556 例，子集抽样存在选择偏差，单例权重是榜单的 23 倍。
2. **suspicious 口径不对齐**：本项目报告只输出「已确认风险（findings）」与「条件行为（conditional_behaviors）」，不产出独立的 suspicious 判定；数据集把破坏性脚本、持久化等标为 T09，本项目 T09 采用 AIG 原表的窄释义（硬编码秘密、不安全处理敏感数据）。按官方三类口径折算，本项目 suspicious F1 为 0，Macro F1 约 0.59——**这个数字低于榜单，原因是口径缺失而非检出能力**，剔除 suspicious 后 21 例的二分类准确率为 20/21 = 95.2%。曾试验扩展 T09 释义对齐官方，24 例对照净 −1，已按纪律回滚。
3. **单次运行**：模型 `temperature=0` 但不控制服务端采样，能力卡如实记录不可复现；已观察到 2 例在重复运行间翻转。榜单为聚合结果，本项目为单次实测，稳定性待复跑确认。

### 自建样例

- **离线用例 33 项全部通过**（`ALL CHECKS PASSED`），CI 在 Python 3.10 / 3.13 双版本每次 push 自动验证。
- **开发集 S1–S9**（默认是否外发原始输入，三分类）：最近一次 **9/9**，38 条证据引文全部逐字通过、零修正回路。单次结果，稳定性待复跑。
- **验收矩阵 B0/B1/B2/C1/C2 5/5**：缺配置报 `unknown`、开关明确报 `enabled`/`disabled`、窄 intent 不越范围。
- **封存考卷 H1–H10 尚未运行**：按防过拟合约定只在里程碑节点跑，不据其错题改规则。

> 全部原始输出、逐包轨迹与对照日志保存在本地 `prototype/results/`（按设计不入库）；公开可复核的是[验证记录](docs/验证记录.md)中按日期留痕的实测结论。SkillTrustBench 数据集许可为 CC-BY-NC-SA-4.0，本项目仅引用其评测结论，不再分发样本。

## 快速开始

离线验证不需要模型和密钥，Python 3.10+ 标准库即可：

```bash
git clone https://github.com/Tenacious-grass/skillsafe-agent.git
cd skillsafe-agent/prototype
python3 run_usecases.py        # 脚本化替身跑全部用例
```

跑通后你会看到（真实输出）：

```text
[report saved] .../prototype/results/batch_demo-001.json
[config check] AUDIT_LLM not configured; scripted mode only

ALL CHECKS PASSED (all use cases; coverage list in prototype/README)
```

`ALL CHECKS PASSED` 表示全部离线用例通过：单包闭环、批次并发一致性、压缩后引用可定位、证据校验与修正回路、记忆写入门、收尾兜底等（完整清单见[原型 README](prototype/README.md)）。同一套用例在每次 push / PR 时由 [GitHub Actions](https://github.com/Tenacious-grass/skillsafe-agent/actions/workflows/ci.yml) 在 Python 3.10 与 3.13 上自动运行——顶部 CI 徽章即其实时状态。

### 接真实模型

真实模式需要一个 OpenAI 兼容端点，并安装 SDK：

```bash
pip install openai
cp .env.example .env           # 在 prototype/ 目录下，填入下表三项必填值
python3 run_usecases.py --real              # 审读样例包，报告与逐轮轨迹写入 results/
python3 run_usecases.py --real-acceptance   # 五组固定验收矩阵（缺配置 / 开 / 关 / 条件分支 / 报表内容）
```

### 配置（`prototype/.env`）

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `AUDIT_LLM_BASE_URL` | ✅ | 审读模型端点（OpenAI 兼容） |
| `AUDIT_LLM_API_KEY` | ✅ | 端点密钥，仅存本地（`.env` 已被 gitignore 排除） |
| `AUDIT_LLM_MODEL` | ✅ | 模型标识 |
| `AUDIT_LLM_SOURCE_IP` | 可选 | 绑定本机物理网卡 IP，绕开代理 TUN 对目标网段的劫持 |
| `REDTEAM_LLM_*` | 可选 | 无围栏红队 API，仅存备用，**不接入审读流程** |

三项必填齐全后 `--real` 可用；缺失时明确退出并给出指引，不会静默降级。运行方式、模块职责与已知边界的完整说明见[原型 README](prototype/README.md)。

## 项目状态与路线

原型阶段。单包审读、批次并发、证据校验、分级压缩与错误恢复已实现并经真实模型验证。

接下来（设计已定、尚未实现，详见[设计稿](docs/方案草案/03-实现细节方案-两轮审查修订版.md)）：

- [ ] 真实 Planner 对接（当前用固定请求代替派单）
- [ ] 请求重放与运行中任务复用（当前只实现指纹冲突检查）
- [ ] 独立复核对照实验（原会话 vs 新会话，决定是否启用复核层）
- [ ] 分类准确性专项（T01 误判的提示词对照）

## 参与开发

开发阅读入口是 [DEVELOPMENT.md](DEVELOPMENT.md)（项目结构与设计文档的阅读顺序），修改与验证约定见 [CONTRIBUTING.md](CONTRIBUTING.md)。版本说明见 [docs/VERSIONING.md](docs/VERSIONING.md)。

## 许可证

[MIT](LICENSE) © 2026 bizhiyao

## 致谢

风险分类与审读方法参考 [Tencent AI-Infra-Guard](https://github.com/Tencent/AI-Infra-Guard)（朱雀实验室）；派单粒度参考 [Pojun](https://github.com/chu0119/Pojun)。