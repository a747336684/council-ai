import { useEffect, useState } from "react";
import type { ModelProfile, ModelsResponse } from "../lib/api/contracts";
import { formatModelName } from "../lib/modelNames";

const mutedStyle = { color: "#8b93a1" };
const errStyle = { color: "#f87171" };
const disabledRowStyle = { opacity: 0.4 };
const disabledBadge: React.CSSProperties = {
  fontSize: "0.7rem",
  background: "#2d1a1a",
  color: "#f87171",
  borderRadius: "4px",
  padding: "1px 5px",
  marginLeft: "6px",
  verticalAlign: "middle",
};

export function ModelsPanel() {
  const [models, setModels] = useState<ModelProfile[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showDisabled, setShowDisabled] = useState(false);

  useEffect(() => {
    let cancelled = false;
    fetch("/api/models")
      .then((r) => (r.ok ? (r.json() as Promise<ModelsResponse>) : null))
      .then((data) => {
        if (!cancelled && data) setModels(data.models);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  async function refresh() {
    setLoading(true);
    setError(null);
    try {
      const r = await fetch("/api/models/refresh", { method: "POST" });
      const data = (await r.json()) as ModelsResponse & { detail?: string };
      if (!r.ok) throw new Error(data.detail ?? `HTTP ${r.status}`);
      setModels(data.models);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }

  const enabled = models?.filter((m) => m.enabled) ?? [];
  const disabled = models?.filter((m) => !m.enabled) ?? [];
  const visible = showDisabled ? (models ?? []) : enabled;

  return (
    <div className="card">
      <div className="row">
        <strong>模型注册表</strong>
        <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
          {models !== null && disabled.length > 0 && (
            <button
              className="btn"
              style={{ background: "#374151", fontSize: "0.82rem" }}
              onClick={() => setShowDisabled((v) => !v)}
            >
              {showDisabled
                ? `隐藏非常规 (${disabled.length})`
                : `显示非常规 (${disabled.length})`}
            </button>
          )}
          <button className="btn" onClick={refresh} disabled={loading}>
            {loading ? "探测中…" : "刷新模型"}
          </button>
        </div>
      </div>

      {error && <p style={errStyle}>探测失败：{error}</p>}

      {models === null && !error && (
        <p style={mutedStyle}>还未探测。点“刷新模型”会调用你本地的 LLM Gateway。</p>
      )}

      {models !== null && models.length === 0 && (
        <p style={mutedStyle}>未返回模型。确认 LLM Gateway 已在 127.0.0.1:8787 运行。</p>
      )}

      {models !== null && models.length > 0 && (
        <>
          <p style={{ ...mutedStyle, fontSize: "0.85rem", margin: "10px 0 4px" }}>
            工作中 {enabled.length} 个（符合架构定稿）
            {disabled.length > 0 && `，暂停用 ${disabled.length} 个（不在架构定稿白名单内）`}
          </p>
          <table className="models">
            <thead>
              <tr>
                <th>模型</th>
                <th>家族</th>
                <th>分组</th>
                <th>智能</th>
                <th>建议角色</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((m) => (
                <tr key={m.api_model} style={m.enabled ? undefined : disabledRowStyle}>
                  <td>
                    <strong>{formatModelName(m.api_model, m.display_name)}</strong>
                    {!m.enabled && <span style={disabledBadge}>非常规</span>}
                  </td>
                  <td>{m.provider_family}</td>
                  <td>{m.group}</td>
                  <td>{m.intelligence_score ?? "-"}</td>
                  <td style={mutedStyle}>
                    {m.preferred_roles.length > 0 ? m.preferred_roles.join(", ") : "-"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}
