# Skill 安全检测待修改清单

讲解期间记录，全部讲完后统一修改。

1. **接收 Skill 后直接审读。** 参考 AIG Skill Scan 的命令行入口，使用 Planner 交付的目录，跳过现有的「复制到暂存区 → 绑定副本 → 读取时校验副本哈希」流程。这样可减少启动步骤和副本管理。报告仍引用实际审读的文件和行号。[AIG 扫描入口](https://github.com/Tencent/AI-Infra-Guard/blob/main/skill-scan/skill_scan/main.py#L196-L207)
2. **给模型传入 T01–T09 的完整分类说明。** 目前首轮任务消息只带编号和名称。补齐 AIG 表中每类的适用位置和行为释义，让模型按明确的定义归类。报告仍按项目接口在 `findings.category` 填分类代码。[AIG 分类表](https://github.com/Tencent/AI-Infra-Guard/blob/main/skill-scan/skill_scan/prompt/agents/code_audit.md#L17-L31)

## 单包审计以 AIG Skill Scan 为基线

- **审计规则进 System 消息。** 参考 AIG 用通用模板组装阶段指令的方式，在审计员职责和包内材料的信任边界之后，加入 `code_audit.md` 的审读方法、上一条约定的完整分类说明，以及 `audit_policy.md` 中判断证据是否足够和排除误报的规则。让预扫线索负责导航，让实际读到的原文支持结论。[AIG 阶段指令组装](https://github.com/Tencent/AI-Infra-Guard/blob/main/skill-scan/skill_scan/agent/agent.py#L462-L489) · [AIG 审计规则](https://github.com/Tencent/AI-Infra-Guard/blob/main/skill-scan/skill_scan/prompt/agents/code_audit.md) · [AIG 判定政策](https://github.com/Tencent/AI-Infra-Guard/blob/main/skill-scan/skill_scan/prompt/agents/audit_policy.md)
- **输入接破军 Planner。** 在首轮 User 消息里传入送检 Skill、本次 `intent` 和可选的验收条件。用 intent 确定本次范围和取证优先级。允许按线索决定先读哪个文件，结论仍要有足够证据。例如判断默认外发，要核对默认入口、触发条件、数据来源、目的地及适用的授权边界。
- **输出接项目的 JSON 契约。** 先回答 intent，再交付风险分类、实际读到的证据位置、条件行为、检查状态和证据缺口。保持项目现有字段和分类代码格式，供 Planner 读取和汇总。
