# Council AI · 受限纯文本接口下的本地多模型议会协作系统

> 🌐 **在线项目展示页（60 秒交互演示）**：https://a747336684.github.io/council-ai/  
> 📝 **深度复盘文档（架构取舍 / 246 节点实证 / Case Studies）**：[docs/deep-dive.md](./docs/deep-dive.md)  
> 🔍 **CTO 脱敏运行样本（真实 SSE 轨迹与盲评 VETO）**：[samples/](./samples/README.md)

一款单人本地、零云端部署的**多模型专家议会工作台**（FastAPI 单进程 + SQLite + 零构建单文件 Claude 风格前端）。  
针对无原生 Function Calling、无 JSON Mode、采样参数被忽略且 `system` 消息易被上游丢弃的受限文本接口，系统动态调度 **8 大模型家族、16 个分工角色** 隔离作答，经匿名洗牌盲评、全故障跨模型自愈与流式综合，交付明显优于单模型的终稿。

![Council AI 真实运行界面：左侧 Star/Recents 侧栏、多家族专家状态芯片与流式 Markdown 终稿](./docs/assets/council-ui-preview.png)

---

## 核心特性与实测表现

- **受限文本网关硬化（`app/clients/`）**：集中剥离 11 项无效采样参数，按序拍平 `[全局协议 + 角色提示词 + 任务 JSON]` 为单条 `user` 消息防止指令被丢弃；全局异步信号量管控并发，指数退避休眠（尊重 `Retry-After`）移至信号量之外；自动识别上游工作区模板拒答并追加工程澄清重发。
- **16 角色多家族编排（`app/orchestration/` + `app/models/`）**：实探启用 **18 个模型（覆盖 Anthropic / OpenAI / Gemini / DeepSeek / xAI / Moonshot / Zhipu / SpaceXAI 共 8 大家族）**，强制候选覆盖 `≥ 2` 个模型家族，支持 **Balanced（默认） / Expert / Expert Council（1–4 轮或 `auto` 真并行 + Meta-Judge 跨轮优选）**。
- **混合双通道与匿名盲评**：内部控制节点（Router / Planner / Critic / Reviewer / Verifier / Judge / Auditor）强制输出带版本 JSON，经“平衡括号提取 → 字段强转 → 1 次纠偏重问”抢救；专家候选与终稿保持流式 Markdown。裁决前执行随机洗牌与匿名重命名（`C1..Cn`），在 4 次高危实战中 **4/4** 拦截了截断、开场白与虚构指标的残次候选。
- **全故障跨模型自愈 + 可续传 SSE**：任意节点无论遇到 504、传输中断、超时、空回还是 JSON 格式拒答，均自动沿 `ROLE_MODEL_LADDER` 切换下一模型重跑。所有 SSE 事件先持久化到 SQLite `events` 表再推送，支持 `Last-Event-ID` 断点续传与编辑历史原子重写。
- **实测效果**：
  - **质量增益**：经多家 LLM 多轮裁判盲评对比，相比单独调用最顶尖大模型综合质量提升约 **+10%**；
  - **工程可靠性**：本地 `21` 次运行（`246` 节点）统计中，全故障自愈上线后多 Agent 节点成功率从 **95.4%（144/151）** 提升至 **100%（69/69）**；
  - **并发提速**：将多轮 `Expert Council` 拆分为每轮独立 Client 后，3 轮 44 节点全议会耗时从 **50–60 分钟** 压降至 **32.8 分钟**。

---

## 16 角色与具体模型梯队（`ROLE_MODEL_LADDER`）

| # | 角色 ID | 中文名称 | 阶段 | Index 0（首选） | Index 1（第一候补 / R2） | Index 2（第二候补 / R3） |
| :---: | :--- | :--- | :---: | :--- | :--- | :--- |
| 1 | `router` | Router 路由器 | 路由 | `gemini-3.5-flash` | `gpt-5.4` | `kimi-k2.6` |
| 2 | `planner` | Planner 规划器 | 规划 | `opus-4.8` | `gpt-5.6-sol` | `sonnet-5` |
| 3 | `chief_reasoner` | 首席综合推理 | 求解 | `gpt-5.6-sol` | `opus-4.8` | `deepseek-v4-pro` |
| 4 | `expert_a` | 通用专家 A | 求解 | `gpt-5.5` | `gpt-5.4` | `gpt-5.2` |
| 5 | `expert_b` | 通用专家 B | 求解 | `sonnet-5` | `sonnet-4.6` | `opus-4.6` |
| 6 | `expert_c` | 通用专家 C | 求解 | `gemini-3.1-pro` | `gemini-3.5-flash` | — |
| 7 | `longform_zh` | 中文长文专家 | 求解 | `glm-5.2` | `kimi-k2.6` | — |
| 8 | `first_principles` | 第一性原理 / 反方 | 求解 | `deepseek-v4-pro` | `grok-4.3` | `spacexai-4.5` |
| 9 | `lead_coder` | 首席 Coder | 求解 | `opus-4.8` | `gpt-5.6-sol` | `kimi-k2.7-code` |
| 10 | `module_coder` | 模块 Coder | 求解 | `kimi-k2.7-code` | `gpt-5.4` | `grok-build-0.1` |
| 11 | `code_reviewer` | 代码 Reviewer | 批判 | `sonnet-5` | `opus-4.7` | `deepseek-v4-pro` |
| 12 | `critic` | Critic 批判者 | 批判 | `opus-4.7` | `deepseek-v4-pro` | `glm-5.2` |
| 13 | `verifier` | Verifier 验证 | 验证 | `sonnet-4.6` | `gpt-5.4` | `deepseek-v4-pro` |
| 14 | `judge` | Judge Panel *(×2)* | 裁决 | `gpt-5.6-sol` | `opus-4.7` | `gemini-3.1-pro` |
| 15 | `synthesizer` | Synthesizer 综合 | 综合 | `opus-4.8` | `gpt-5.6-sol` | `sonnet-5` |
| 16 | `auditor` | Final Auditor 终审 | 终审 | `sonnet-4.6` | `gpt-5.4` | `gemini-3.5-flash` |

---

## 快速启动与离线复现

### 1. 零构建单进程运行（已内置预构建 `web/dist/index.html`）

```powershell
Copy-Item .env.example .env
# 在 .env 中填入你的 LLM_GATEWAY_BASE_URL 与 LLM_GATEWAY_API_KEY

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r app/requirements.txt

$env:PYTHONPATH = "."
uvicorn app.main:app --host 127.0.0.1 --port 8000
# 浏览器打开 http://127.0.0.1:8000
```

> macOS / Linux 可直接运行 `./scripts/dev-all.sh`，Windows 双端开发启动可用 `.\scripts\dev-all.ps1`。

### 2. 运行离线自动化测试（无 API 费用）

全部测试使用内存 SQLite 与 Mock Runner，不依赖外部模型网关：

```powershell
$env:PYTHONPATH = "."
pytest app/tests -v
# 预期输出：136 passed
```

---

## 目录结构

```text
├── app/
│   ├── api/            # HTTP + SSE 接口 (/api/chat, /api/conversations, /api/models, /api/prompts)
│   ├── clients/        # LLMGatewayClient (gateway.py) + 参数剥离与消息拍平 (sanitize.py)
│   ├── core/           # 配置与脱敏结构化日志
│   ├── db/             # SQLite 建表与持久化存储
│   ├── debug/          # 会话全量导出器 (JSON + Markdown)
│   ├── models/         # 8 大家族元数据与角色梯队选择
│   ├── orchestration/  # 16 角色注册表、路由、分配、DAG 与 Pipeline 引擎
│   ├── prompts/        # 混合协议提示词、17 份角色提示词与容错 JSON 解析器
│   ├── schemas/        # Pydantic 契约模型
│   ├── services/       # 多轮并行协调、后台任务与多轮历史拼接
│   └── tests/          # 13 个测试模块（136 条单元测试）
├── docs/               # GitHub Pages 展示页 (index.html + assets/)、深度复盘 (deep-dive.md) 与契约说明
├── samples/            # 脱敏真实运行日志样本 (Run #21 44 节点全轨迹 & Run #18 盲评 veto)
├── web/
│   ├── dist/index.html # 零构建自包含单文件前端（Claude 风格侧栏 + 实时专家芯片 + 流式终稿）
│   └── src/            # Vite + React + TypeScript 源码
└── scripts/            # Windows (.ps1) 与 Unix (.sh) 启动、测试、导出脚本
```

---

## 已知边界（坦诚说明）

1. 本仓库未保留 `Quick` 极速档，简单问候在 `Balanced` 模式下仍会走完整议会流程；
2. `router.py` 的编码意图识别采用关键词子串匹配，包含否定表述（如“不写实现代码”）的长文本可能误触 Coder 角色；
3. `Final Auditor` 在面对高质量长文终稿时偏向放行，实测中较少主动触发二次定向修复；
4. `+10%` 质量提升源于项目期多家 LLM 多轮裁判盲评对比，该次逐题原始评分表未留存在当前仓库的静态数据集内。
