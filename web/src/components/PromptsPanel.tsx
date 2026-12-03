import { useState } from "react";
import type { PromptEntry, PromptsResponse } from "../lib/api/contracts";

const mutedStyle = { color: "#8b93a1" } as const;
const errStyle = { color: "#f87171" } as const;
const okStyle = { color: "#34d399" } as const;

const customBadge: React.CSSProperties = {
  fontSize: "0.7rem",
  background: "#12271b",
  color: "#34d399",
  borderRadius: "4px",
  padding: "1px 6px",
  marginLeft: "8px",
};
const defaultBadge: React.CSSProperties = {
  fontSize: "0.7rem",
  background: "#232734",
  color: "#8b93a1",
  borderRadius: "4px",
  padding: "1px 6px",
  marginLeft: "8px",
};

export function PromptsPanel() {
  const [open, setOpen] = useState(false);
  const [prompts, setPrompts] = useState<PromptEntry[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});

  async function load() {
    setLoading(true);
    setError(null);
    try {
      const r = await fetch("/api/prompts");
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const data = (await r.json()) as PromptsResponse;
      setPrompts(data.prompts);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }

  function toggleOpen() {
    const next = !open;
    setOpen(next);
    if (next && prompts === null) void load();
  }


  async function saveOne(role: string) {
    const content = drafts[role];
    if (content === undefined) return;
    setError(null);
    setNotice(null);
    try {
      const r = await fetch(`/api/prompts/${role}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content }),
      });
      if (!r.ok) {
        const d = (await r.json()) as { detail?: string };
        throw new Error(d.detail ?? `HTTP ${r.status}`);
      }
      setNotice(`已保存「${role}」的提示词。`);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function resetOne(role: string) {
    setError(null);
    setNotice(null);
    try {
      const r = await fetch(`/api/prompts/${role}`, { method: "DELETE" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      setNotice(`已将「${role}」重置为默认提示词。`);
      setDrafts((d) => {
        const next = { ...d };
        delete next[role];
        return next;
      });
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  const customCount = prompts?.filter((p) => p.source === "custom").length ?? 0;

  return (
    <div className="card">
      <div className="row">
        <strong>提示词设置</strong>
        <button className="btn ghost" onClick={toggleOpen}>
          {open ? "收起" : "展开"}
        </button>
      </div>
      <p style={mutedStyle}>
        每个角色都有内置默认提示词；你可以在这里逐个展开编辑。
        {prompts && `当前 ${customCount} 个角色使用自定义提示词。`}
      </p>

      {open && (
        <>
          {loading && <p style={mutedStyle}>加载中…</p>}
          {error && <p style={errStyle}>错误：{error}</p>}
          {notice && <p style={okStyle}>{notice}</p>}

          <div className="prompt-list">
            {prompts?.map((p) => {
              const isOpen = expanded === p.role;
              const draft = drafts[p.role] ?? p.content;
              return (
                <div key={p.role} className="prompt-row">
                  <div
                    className="prompt-head"
                    onClick={() => setExpanded(isOpen ? null : p.role)}
                  >
                    <span className="prompt-name">
                      {p.name}
                      <span
                        style={p.source === "custom" ? customBadge : defaultBadge}
                      >
                        {p.source === "custom" ? "自定义" : "默认"}
                      </span>
                    </span>
                    <code className="prompt-id">{p.role}</code>
                  </div>
                  {isOpen && (
                    <div className="prompt-body">
                      <textarea
                        value={draft}
                        onChange={(e) =>
                          setDrafts((d) => ({ ...d, [p.role]: e.target.value }))
                        }
                        rows={6}
                      />
                      <div className="row">
                        <button
                          className="btn"
                          onClick={() => void saveOne(p.role)}
                          disabled={draft.trim() === p.content.trim()}
                        >
                          保存
                        </button>
                        <button
                          className="btn ghost"
                          onClick={() => void resetOne(p.role)}
                          disabled={p.source !== "custom"}
                        >
                          重置为默认
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
}
