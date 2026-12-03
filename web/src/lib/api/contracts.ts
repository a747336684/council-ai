// Frontend contract types. Keep field-for-field aligned with app/schemas.

export type RunMode = "balanced" | "expert" | "expert_council";

export type RunStatus =
  | "created"
  | "routing"
  | "planning"
  | "solving"
  | "critiquing"
  | "verifying"
  | "judging"
  | "synthesizing"
  | "auditing"
  | "repairing"
  | "completed"
  | "partial"
  | "failed"
  | "cancelled";

export type ModelGroup = "fast" | "intelligent" | "unknown";

export type SSEEventType =
  | "run.created"
  | "run.stage_changed"
  | "agent.started"
  | "agent.delta"
  | "agent.completed"
  | "agent.failed"
  | "artifact.created"
  | "tool.started"
  | "tool.completed"
  | "judge.completed"
  | "run.completed"
  | "run.failed"
  | "run.cancelled";

export interface SSEEvent<T = unknown> {
  id: string;
  type: SSEEventType;
  runId: string;
  ts: string;
  data: T;
}

export interface HealthResponse {
  status: string;
  service: string;
  version: string;
  default_mode: RunMode;
}

export interface ModelProfile {
  api_model: string;
  display_name: string;
  provider_family: string;
  enabled: boolean;
  available: boolean;
  group: ModelGroup;
  speed_score: number | null;
  intelligence_score: number | null;
  cost_score: number | null;
  capabilities: string[];
  preferred_roles: string[];
  fallback_models: string[];
  max_concurrency: number | null;
  last_probe_at: string | null;
  consecutive_failures: number;
}

export interface ModelsResponse {
  count: number;
  models: ModelProfile[];
}

export interface RunSnapshot {
  id: string;
  conversation_id: string;
  mode: RunMode;
  status: RunStatus;
  user_query: string;
  request_limit: number;
  deadline_at: string;
  selected_agents: string[];
  final_answer: string | null;
  created_at: string;
  updated_at: string;
}

export interface ChatRequestBody {
  query: string;
  model?: string;
  mode?: RunMode;
  // Set to continue an existing conversation as a follow-up turn (prior turns
  // are threaded into the prompt). Omit to start a new conversation.
  conversation_id?: string;
}

export interface CreateChatResponse {
  run_id: string;
  conversation_id: string;
  model: string;
  mode?: RunMode;
  orchestrated?: "true" | "false";
}

// ---- Conversation history (sidebar) -------------------------------------

export interface ConversationSummary {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  run_count: number;
  last_run_id: string | null;
  last_status: RunStatus | null;
  last_mode: RunMode | null;
  preview: string;
}

export interface ConversationsResponse {
  conversations: ConversationSummary[];
}

export interface ConversationDetailResponse {
  conversation: {
    id: string;
    title: string;
    created_at: string;
    updated_at: string;
  };
  runs: RunSnapshot[];
}

export type NodeStatus =
  | "pending"
  | "ready"
  | "running"
  | "done"
  | "failed"
  | "skipped"
  | "cancelled";

export interface TaskNode {
  id: string;
  run_id: string;
  role: string;
  objective: string;
  dependencies: string[];
  acceptance_criteria: string[];
  status: NodeStatus;
  assigned_model: string | null;
  prompt_version: string | null;
}

export interface Artifact {
  id: string;
  run_id: string;
  task_id: string | null;
  author_role: string;
  model: string;
  type: string;
  content: string;
  claims: string[];
  evidence_ids: string[];
  confidence: number | null;
  created_at: string;
}

export interface RunGraphResponse {
  nodes: TaskNode[];
  artifacts: Artifact[];
}

export interface LatestRunResponse {
  run: RunSnapshot | null;
}

export const TERMINAL_STATUSES: ReadonlySet<RunStatus> = new Set<RunStatus>([
  "completed",
  "partial",
  "failed",
  "cancelled",
]);
