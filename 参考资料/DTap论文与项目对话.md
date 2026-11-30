# DTap 论文与项目阅读记录

## 论文原文

DecodingTrust-Agent Platform (DTap): A Controllable and Interactive Red-Teaming Platform for AI Agents，arXiv:2605.04808v1。[原文（从引言开始）](https://arxiv.org/html/2605.04808v1#S1) · [第 4 节 DTap-Red](https://arxiv.org/html/2605.04808v1#S4) · [PDF](https://arxiv.org/pdf/2605.04808v1)

## 项目对话《论文参考》

回看位置：ChatGPT → skillsafe-agent → 论文参考，2026-11-27。以下为对话摘要。

- **阅读重点**：讨论 DTap-Red 如何使用 Skill 库、可选动作、执行框架和记忆，以及如何利用评判结果决定继续或结束一轮测试。
- **两类 Skill**：对话比较了提供专业知识的 Skill 与提供可执行算法的 Skill，并追问为什么要拆开组织、能否把算法放进知识类 Skill 的脚本目录。
- **证据边界**：讨论中追问了两类 Skill 各有多少、能否在 GitHub 查到具体文件。对于专门面向 Skill 的测试，完整清单、数量和脚本内容仍待源码核实。
- **与本项目的关系**：DTap-Red 可用于理解如何根据运行行为和反馈进行评估。设计包级静态审计时，仍以 AIG Skill Scan 作为直接实现参考。
