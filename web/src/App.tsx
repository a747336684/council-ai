import { useEffect, useState } from "react";
import { ChatPanel } from "./components/ChatPanel";
import { ModelsPanel } from "./components/ModelsPanel";
import type { HealthResponse } from "./lib/api/contracts";

type Status = "pending" | "ok" | "bad";

const errStyle = { color: "#f87171" };

export function App() {
  const [status, setStatus] = useState<Status>("pending");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetch("/healthz")
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json() as Promise<HealthResponse>;
      })
      .then((data) => {
        if (cancelled) return;
        setHealth(data);
        setStatus("ok");
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        setError(e instanceof Error ? e.message : String(e));
        setStatus("bad");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <div className="wrap">
      <h1>Council AI · 本地精简版</h1>
      <p className="sub">
        多专家议会 — L4 Balanced 多模型并行作答 + 综合，SSE 流式（单模型自动降级）。
      </p>

      <div className="card">
        <div>
          <span className={`dot ${status}`} />
          {status === "pending" && "正在检查后端…"}
          {status === "ok" && "后端连接正常"}
          {status === "bad" && "后端不可达"}
        </div>
        {health && (
          <p>
            服务 <code>{health.service}</code> · 版本 <code>{health.version}</code> ·
            默认模式 <code>{health.default_mode}</code>
          </p>
        )}
        {error && <p style={errStyle}>错误：{error}</p>}
      </div>

      <ChatPanel />

      <ModelsPanel />
    </div>
  );
}
