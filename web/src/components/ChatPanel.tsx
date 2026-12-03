import { useEffect, useRef, useState } from "react";
import type {
  CreateChatResponse,
  LatestRunResponse,
  ModelProfile,
  ModelsResponse,
  RunGraphResponse,
  RunStatus,
  SSEEvent,
} from "../lib/api/contracts";
import { TERMINAL_STATUSES } from "../lib/api/contracts";
import { Markdown } from "../lib/markdown";
import { formatModelName } from "../lib/modelNames";

type AgentStatus =
  | "pending"
  | "running"
  | "done"
  | "failed"
  | "skipped"
  | "cancelled";

interface AgentView {
  taskId: string;
  role: string;
  name: string;
  model: string;
  status: AgentStatus;
  chars?: number;
}

interface Turn {
  runId: string;
  question: string;
  answer: string;
  status: RunStatus;
  model: string;
  createdAt: string;
  stage?: string;
  agents: AgentView[];
  error?: string;
}

const mutedStyle = { color: "#8b93a1" } as const;
const errStyle = { color: "#f87171" } as const;

// Fallback role labels for rebuilding a finished run from /graph (live runs
// carry the Chinese name in the event payload).
const ROLE_LABELS: Record<string, string> = {
  router: "路由器",
  planner: "规划器",
  chief_reasoner: "首席综合推理",
  expert_a: "通用专家 A",
  expert_b: "通用专家 B",
  expert_c: "通用专家 C",
  longform_zh: "中文长文专家",
  first_principles: "第一性原理/反方",
  lead_coder: "首席 Coder",
  module_coder: "模块 Coder",
  code_reviewer: "代码 Reviewer",
  critic: "Critic 批判者",
  judge: "Judge 盲评",
  synthesizer: "Synthesizer 综合者",
  auditor: "Final Auditor 终审",
  verifier: "Verifier 验证",
  solo: "单模型",
};

const STAGE_LABELS: Record<string, string> = {
  routing: "路由分析",
  planning: "任务规划",
  solving: "专家并行作答",
  critiquing: "批判",
  verifying: "验证",
  judging: "盲评",
  synthesizing: "综合终稿",
  auditing: "终审",
};

function roleName(role: string, name?: string): string {
  return name || ROLE_LABELS[role] || role;
}

function isTerminal(status: RunStatus): boolean {
  return TERMINAL_STATUSES.has(status);
}

function statusLabel(status: RunStatus): string {
  switch (status) {
    case "completed":
      return "完成";
    case "cancelled":
      return "已取消";
    case "failed":
      return "失败";
    case "partial":
      return "部分完成";
    default:
      return "生成中…";
  }
}

function isSameLocalDay(a: Date, b: Date): boolean {
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  );
}

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

function formatTurnStamp(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const now = new Date();
  if (isSameLocalDay(date, now)) {
    return `${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
  }
  return `${date.getMonth() + 1}月${date.getDate()}日`;
}

const agentDot: Record<AgentStatus, string> = {
  pending: "#8b93a1",
  running: "#fbbf24",
  done: "#34d399",
  failed: "#f87171",
  skipped: "#8b93a1",
  cancelled: "#8b93a1",
};

function agentStatusText(s: AgentStatus): string {
  switch (s) {
    case "running":
      return "作答中";
    case "done":
      return "完成";
    case "failed":
      return "失败";
    case "skipped":
      return "跳过";
    case "cancelled":
      return "取消";
    default:
      return "待命";
  }
}

export function ChatPanel() {
  const [models, setModels] = useState<ModelProfile[]>([]);
  const [model, setModel] = useState<string>("");
  const [query, setQuery] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [running, setRunning] = useState(false);
  const [copiedRunId, setCopiedRunId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const esRef = useRef<EventSource | null>(null);
  const activeRunRef = useRef<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    fetch("/api/models")
      .then((r) => (r.ok ? (r.json() as Promise<ModelsResponse>) : null))
      .then((data) => {
        if (cancelled || !data) return;
        const usable = data.models.filter((m) => m.enabled && m.available);
        setModels(usable);
        if (usable.length > 0) setModel((prev) => prev || usable[0].api_model);
      })
      .catch(() => undefined);

    fetch("/api/runs/latest")
      .then((r) => (r.ok ? (r.json() as Promise<LatestRunResponse>) : null))
      .then((data) => {
        if (cancelled || !data?.run) return;
        const run = data.run;
        const usedModel = run.selected_agents[0] ?? "";
        if (isTerminal(run.status)) {
          setTurns([
            {
              runId: run.id,
              question: run.user_query,
              answer: run.final_answer ?? "",
              status: run.status,
              model: usedModel,
              createdAt: run.created_at,
              agents: [],
            },
          ]);
          void hydrateGraph(run.id);
        } else {
          setTurns([
            {
              runId: run.id,
              question: run.user_query,
              answer: "",
              status: run.status,
              model: usedModel,
              createdAt: run.created_at,
              agents: [],
            },
          ]);
          setRunning(true);
          attach(run.id, 0);
        }
      })
      .catch(() => undefined);

    return () => {
      cancelled = true;
      closeStream();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function closeStream() {
    esRef.current?.close();
    esRef.current = null;
  }

  function patchTurn(runId: string, patch: Partial<Turn>) {
    setTurns((prev) =>
      prev.map((t) => (t.runId === runId ? { ...t, ...patch } : t)),
    );
  }

  function appendAnswer(runId: string, text: string) {
    setTurns((prev) =>
      prev.map((t) =>
        t.runId === runId ? { ...t, answer: t.answer + text } : t,
      ),
    );
  }

  // Insert or update an agent chip for a turn, keyed by task id (or role).
  function upsertAgent(runId: string, agent: AgentView) {
    setTurns((prev) =>
      prev.map((t) => {
        if (t.runId !== runId) return t;
        const idx = t.agents.findIndex((a) => a.taskId === agent.taskId);
        if (idx === -1) return { ...t, agents: [...t.agents, agent] };
        const next = t.agents.slice();
        next[idx] = { ...next[idx], ...agent };
        return { ...t, agents: next };
      }),
    );
  }

  // Rebuild the agent view for an already-finished orchestrated run.
  async function hydrateGraph(runId: string) {
    try {
      const r = await fetch(`/api/runs/${runId}/graph`);
      if (!r.ok) return;
      const data = (await r.json()) as RunGraphResponse;
      if (!data.nodes?.length) return;
      const agents: AgentView[] = data.nodes.map((n) => ({
        taskId: n.id,
        role: n.role,
        name: roleName(n.role),
        model: n.assigned_model ?? "",
        status: (n.status as AgentStatus) ?? "pending",
      }));
      patchTurn(runId, { agents });
    } catch {
      // Non-fatal: the final answer is still shown.
    }
  }

  function attach(runId: string, fromSeq: number) {
    closeStream();
    activeRunRef.current = runId;
    const url = `/api/runs/${runId}/events?last_event_id=${fromSeq}`;
    const es = new EventSource(url);
    esRef.current = es;

    es.onmessage = (e: MessageEvent<string>) => {
      let ev: SSEEvent<Record<string, unknown>>;
      try {
        ev = JSON.parse(e.data);
      } catch {
        return;
      }
      const d = ev.data ?? {};
      switch (ev.type) {
        case "run.created": {
          const cands = Array.isArray(d.candidates) ? d.candidates : [];
          if (cands.length > 0) {
            const agents: AgentView[] = cands.map(
              (c: Record<string, unknown>) => ({
                taskId: String(c.task_id ?? c.role ?? ""),
                role: String(c.role ?? ""),
                name: roleName(String(c.role ?? ""), c.name as string | undefined),
                model: String(c.model ?? ""),
                status: "pending" as AgentStatus,
              }),
            );
            patchTurn(runId, { agents });
          }
          break;
        }
        case "run.stage_changed":
          patchTurn(runId, { stage: String(d.stage ?? "") });
          break;
        case "agent.started":
          upsertAgent(runId, {
            taskId: String(d.task_id ?? d.role ?? ""),
            role: String(d.role ?? ""),
            name: roleName(String(d.role ?? ""), d.name as string | undefined),
            model: String(d.model ?? ""),
            status: "running",
          });
          break;
        case "agent.completed":
          upsertAgent(runId, {
            taskId: String(d.task_id ?? d.role ?? ""),
            role: String(d.role ?? ""),
            name: roleName(String(d.role ?? ""), d.name as string | undefined),
            model: String(d.model ?? ""),
            status: "done",
            chars: typeof d.chars === "number" ? d.chars : undefined,
          });
          break;
        case "agent.failed":
          upsertAgent(runId, {
            taskId: String(d.task_id ?? d.role ?? ""),
            role: String(d.role ?? ""),
            name: roleName(String(d.role ?? ""), d.name as string | undefined),
            model: String(d.model ?? ""),
            status: "failed",
          });
          break;
        case "agent.delta":
          appendAnswer(runId, String(d.text ?? ""));
          break;
        case "run.completed":
          if (typeof d.answer === "string" && d.answer.length > 0) {
            patchTurn(runId, { answer: d.answer });
          }
          patchTurn(runId, { status: "completed", stage: undefined });
          finishStream();
          break;
        case "run.cancelled":
          patchTurn(runId, { status: "cancelled", stage: undefined });
          finishStream();
          break;
        case "run.failed":
          patchTurn(runId, {
            status: "failed",
            stage: undefined,
            error: String(d.error ?? "未知错误"),
          });
          finishStream();
          break;
        default:
          break;
      }
    };

    es.onerror = () => {
      if (activeRunRef.current !== runId) closeStream();
    };
  }

  function finishStream() {
    closeStream();
    activeRunRef.current = null;
    setRunning(false);
  }

  async function send() {
    const q = query.trim();
    if (!q || running) return;
    setError(null);
    setRunning(true);
    try {
      const r = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: q, model: model || undefined }),
      });
      const data = (await r.json()) as CreateChatResponse & { detail?: string };
      if (!r.ok) throw new Error(data.detail ?? `HTTP ${r.status}`);
      setTurns((prev) => [
        ...prev,
        {
          runId: data.run_id,
          question: q,
          answer: "",
          status: "solving",
          model: data.model,
          createdAt: new Date().toISOString(),
          agents: [],
        },
      ]);
      setQuery("");
      attach(data.run_id, 0);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setRunning(false);
    }
  }

  async function cancel() {
    const runId = activeRunRef.current;
    if (!runId) return;
    try {
      await fetch(`/api/runs/${runId}/cancel`, { method: "POST" });
    } catch {
      // The run.cancelled SSE event will still finalize the UI.
    }
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      void send();
    }
  }


  async function copyQuestion(runId: string, text: string) {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const el = document.createElement("textarea");
      el.value = text;
      el.setAttribute("readonly", "true");
      el.style.position = "fixed";
      el.style.left = "-9999px";
      document.body.appendChild(el);
      el.select();
      document.execCommand("copy");
      document.body.removeChild(el);
    }
    setCopiedRunId(runId);
    window.setTimeout(() => {
      setCopiedRunId((prev) => (prev === runId ? null : prev));
    }, 1200);
  }

  function editQuestion(text: string) {
    setQuery(text);
    window.setTimeout(() => {
      document.querySelector<HTMLTextAreaElement>(".composer textarea")?.focus();
    }, 0);
  }

  function scrollToTurnPart(runId: string, part: "question" | "answer") {
    document
      .getElementById(`${runId}-${part}`)
      ?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  return (
    <div className="card chat-card">
      <div className="row">
        <strong>多专家议会（L4 · Balanced）</strong>
        <select
          className="select"
          value={model}
          onChange={(e) => setModel(e.target.value)}
          disabled={running || models.length === 0}
          title="回退到单模型时使用；Balanced 模式会自动选多个候选模型"
        >
          {models.length === 0 && <option value="">无可用模型</option>}
          {models.map((m) => (
            <option key={m.api_model} value={m.api_model}>
              {formatModelName(m.api_model, m.display_name)} · {m.group}
            </option>
          ))}
        </select>
      </div>

      {turns.length > 0 && (
        <nav className="turn-nav" aria-label="聊天导航">
          {turns.map((t, idx) => (
            <div key={t.runId} className="turn-nav-pair">
              <button
                type="button"
                onClick={() => scrollToTurnPart(t.runId, "question")}
                title={`定位到第 ${idx + 1} 个问题`}
              >
                问
              </button>
              <button
                type="button"
                onClick={() => scrollToTurnPart(t.runId, "answer")}
                title={`定位到第 ${idx + 1} 个回复`}
              >
                答
              </button>
            </div>
          ))}
        </nav>
      )}

      <div className="chat-log">
        {turns.length === 0 && (
          <p style={mutedStyle}>
            提一个问题试试。Balanced 模式会派多位专家并行作答，再由综合者融合成终稿；
            回答流式返回，可随时取消，刷新页面会自动恢复。
          </p>
        )}
        {turns.map((t) => (
          <div key={t.runId} className="turn">
            <div id={`${t.runId}-question`} className="q scroll-target">
              <span className="tag">你</span>
              <div className="question-bubble">
                <span>{t.question}</span>
                <div className="question-actions" aria-label="问题操作">
                  <span className="question-stamp">{formatTurnStamp(t.createdAt)}</span>
                  <button
                    type="button"
                    className="icon-btn"
                    onClick={() => editQuestion(t.question)}
                    title="编辑问题"
                    aria-label="编辑问题"
                  >
                    ✎
                  </button>
                  <button
                    type="button"
                    className="icon-btn"
                    onClick={() => void copyQuestion(t.runId, t.question)}
                    title="复制问题"
                    aria-label="复制问题"
                  >
                    {copiedRunId === t.runId ? "✓" : "⧉"}
                  </button>
                </div>
              </div>
            </div>

            {t.agents.length > 0 && (
              <div className="agents">
                {t.stage && !isTerminal(t.status) && (
                  <div className="stage">
                    阶段：{STAGE_LABELS[t.stage] ?? t.stage}
                  </div>
                )}
                <div className="agent-chips">
                  {t.agents.map((a) => (
                    <span key={a.taskId} className="agent-chip">
                      <span
                        className="adot"
                        style={{ background: agentDot[a.status] }}
                      />
                      <span className="aname">{a.name}</span>
                      <span className="amodel">{formatModelName(a.model)}</span>
                      <span className="astatus">
                        {agentStatusText(a.status)}
                        {typeof a.chars === "number" && a.status === "done"
                          ? ` · ${a.chars}字`
                          : ""}
                      </span>
                    </span>
                  ))}
                </div>
              </div>
            )}

            <div id={`${t.runId}-answer`} className="a scroll-target">
              <span className="tag">
                {t.agents.length > 0 ? "终稿" : formatModelName(t.model) || "模型"}
                <em className={`st ${t.status}`}> · {statusLabel(t.status)}</em>
              </span>
              <div className="answer">
                {t.answer ? (
                  <Markdown content={t.answer} />
                ) : !isTerminal(t.status) ? (
                  "▍"
                ) : (
                  ""
                )}
                {t.error && <span style={errStyle}> {t.error}</span>}
              </div>
            </div>
          </div>
        ))}
      </div>

      {error && <p style={errStyle}>错误：{error}</p>}

      <div className="composer">
        <textarea
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder="输入问题… (Ctrl/⌘ + Enter 发送)"
          rows={3}
          disabled={running}
        />
        {running ? (
          <button className="btn cancel" onClick={() => void cancel()}>
            取消
          </button>
        ) : (
          <button
            className="btn"
            onClick={() => void send()}
            disabled={!query.trim() || !model}
          >
            发送
          </button>
        )}
      </div>
    </div>
  );
}
