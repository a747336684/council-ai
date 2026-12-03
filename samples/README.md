# 脱敏真实运行样本说明（`samples/`）

本目录包含从本地 SQLite 运行库（`21` 次运行、`246` 个任务节点）中抽样导出的 **2 份完全脱敏 JSON 轨迹**，用于直观验证多模型议会的真实调度时序、模型热切换与盲评拦截行为：

1. **[`sanitized-run21-council-trace.json`](./sanitized-run21-council-trace.json)**（`2026-08-05`，`expert_council` 3 轮真并行）：
   - 展示 `council.plan` 与 3 轮并发 `council.round_started` / `council.round_finished` 精确时间戳（全长 44 节点 `32.8 分钟` 100% 完成）；
   - 包含 2 条真实 `agent.model_switched` 自动救活事件（`sonnet-5` 拒吐 JSON 后自动切换 `opus-4.8` / `opus-4.7` 一次通过）。
2. **[`sanitized-run18-blind-veto.json`](./sanitized-run18-blind-veto.json)**（`2026-08-01`，`expert_council` 盲评拦截）：
   - 展示双裁判（`gpt-5.6-sol` 与 `opus-4.7`）在匿名盲评池中同时对 **文末截断（`C4`）** 与 **凭空虚构具体营收/DAU 数字（`C5`）** 触发 `veto` 否决的原始裁决内容。
