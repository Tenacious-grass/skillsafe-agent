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