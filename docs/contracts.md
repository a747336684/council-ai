# 核心契约（L0 冻结）

这 5 个 Schema 是整个系统的稳定接口，后续所有阶段都依赖它们的字段形状。改动需走版本号。

真源：`app/schemas/*.py`（Pydantic v2）。前端镜像：`web/src/lib/api/contracts.ts`。

## Run — 一次流水线执行

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | UUID | 运行 ID |
| conversation_id | UUID | 所属会话 |
| mode | enum | `balanced` / `expert` / `expert_council` |
| status | enum | created → … → completed/partial/failed/cancelled |
| user_query | str | 用户问题 |
| request_limit | int(>0) | 本次运行模型调用硬上限 |
| deadline_at | datetime | 截止时间 |
| selected_agents | str[] | 参与角色 |
| final_answer | str? | 最终答案 |
| created_at / updated_at | datetime | 时间戳 |

## TaskNode — DAG 节点

`id, run_id, role, objective, dependencies[UUID], acceptance_criteria[str], status, assigned_model?, prompt_version?`

## Artifact — 黑板产物

`id, run_id, task_id?, author_role, model, type, content, claims[str], evidence_ids[UUID], confidence?, created_at`

`type`：plan / candidate / critique / verification / judgement / synthesis / audit / tool_observation

## ModelProfile — 模型注册表项

`api_model`（**必须来自 /v1/models 实探**）、display_name、provider_family、enabled、available、group、
各项评分、capabilities、preferred_roles、fallback_models、max_concurrency、last_probe_at、consecutive_failures。

## SSEEvent — 流式事件

`id`（单调递增，支持 Last-Event-ID 断点续传）、`type`、`run_id`、`ts`、`data`。

type 覆盖：run.created / run.stage_changed / agent.* / artifact.created / tool.* / judge.completed / run.completed|failed|cancelled。
