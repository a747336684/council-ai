# Council AI — Claude 风格网页界面

仿 Claude.ai 的对话界面：左侧**侧边栏保存对话记录**，主区流式对话，已接入本程序的真实后端。

## 立即运行（零构建，推荐）

界面已经预构建为一个**自包含单文件** `web/dist/index.html`（原生 JS，无任何依赖，无需 `npm install` / `vite build`）。
后端启动时会自动在 `/` 提供它：

```bash
cd council-ai
uvicorn app.main:app --reload            # 或你原来的启动脚本
# 浏览器打开 http://127.0.0.1:8000
```

打开即用，无需 Node、无需联网。

## 功能

- **左侧侧边栏**：`＋ 新建对话`、对话记录列表（标题 / 轮数 / 模式 / 最近活动排序）、悬停删除、点击载入整段历史。对话记录持久化在后端 SQLite。
- **主对话区**：Claude 风格气泡布局，SSE 流式增量输出、Markdown 渲染（标题/列表/代码块/表格/引用等）、多专家 chip（角色·模型·状态）、阶段提示、随时取消。
- **顶部**：对话模式（均衡·多专家 / 专家 / 专家议会）与降级单模型选择；后端健康状态与版本显示。
- **多轮记忆**：在同一对话里追问时，之前的问答会被压缩后拼进提示词（不污染路由），因此侧边栏里重开的对话具有上下文记忆。

## 接入的后端端点

| 用途 | 端点 |
| --- | --- |
| 发起 / 追问 | `POST /api/chat`（新增可选 `conversation_id`） |
| 对话列表（侧边栏） | `GET /api/conversations` |
| 载入某段对话 + 其所有轮次 | `GET /api/conversations/{id}` |
| 重命名 / 删除对话 | `PATCH` / `DELETE /api/conversations/{id}` |
| 流式事件 | `GET /api/runs/{id}/events`（SSE） |
| 重开时补齐专家 chip | `GET /api/runs/{id}/graph` |
| 取消 | `POST /api/runs/{id}/cancel` |
| 模型 / 健康 | `GET /api/models`、`GET /healthz` |

## 关于 React 源码（可选）

`web/src/` 下的 Vite + React 源码同样指向以上端点，`contracts.ts` 已补充对话历史相关类型。
**注意**：本环境无 `node_modules` 且无网络，无法在此执行 `npm run build`。
如果你之后重新构建（`npm install && npm run build`），会用 React 版本覆盖 `web/dist/index.html`。
若只想直接使用带侧边栏的界面，**无需构建**，保留当前预构建的 `dist/index.html` 即可。
