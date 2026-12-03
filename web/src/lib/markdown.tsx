// Minimal dependency-free Markdown renderer for chat answers.
//
// Renders the common subset that LLM answers use: headings, bold / italic /
// strikethrough / inline-code, links, fenced code blocks, ordered & unordered
// lists, blockquotes, GFM tables, and horizontal rules. It returns real React
// nodes (no dangerouslySetInnerHTML), so there is no XSS surface and no extra
// npm dependency to install.

import type { ReactNode } from "react";

type Block =
  | { kind: "code"; lang: string; text: string }
  | { kind: "heading"; level: number; text: string }
  | { kind: "ul"; items: string[] }
  | { kind: "ol"; items: string[] }
  | { kind: "quote"; lines: string[] }
  | { kind: "table"; header: string[]; rows: string[][] }
  | { kind: "hr" }
  | { kind: "p"; text: string };

function splitCells(row: string): string[] {
  let s = row.trim();
  if (s.startsWith("|")) s = s.slice(1);
  if (s.endsWith("|")) s = s.slice(0, -1);
  return s.split("|").map((c) => c.trim());
}

function isTableSep(line: string): boolean {
  return /^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)+\|?\s*$/.test(line);
}

function parseBlocks(src: string): Block[] {
  const lines = src.replace(/\r\n/g, "\n").split("\n");
  const blocks: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];

    const fence = line.match(/^```(\w*)\s*$/);
    if (fence) {
      const lang = fence[1] || "";
      const buf: string[] = [];
      i++;
      while (i < lines.length && !/^```\s*$/.test(lines[i])) {
        buf.push(lines[i]);
        i++;
      }
      i++; // consume closing fence
      blocks.push({ kind: "code", lang, text: buf.join("\n") });
      continue;
    }

    if (!line.trim()) {
      i++;
      continue;
    }

    const h = line.match(/^(#{1,6})\s+(.*)$/);
    if (h) {
      blocks.push({ kind: "heading", level: h[1].length, text: h[2].trim() });
      i++;
      continue;
    }

    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) {
      blocks.push({ kind: "hr" });
      i++;
      continue;
    }

    if (line.includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1])) {
      const header = splitCells(line);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
        rows.push(splitCells(lines[i]));
        i++;
      }
      blocks.push({ kind: "table", header, rows });
      continue;
    }

    if (/^\s*>/.test(line)) {
      const buf: string[] = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) {
        buf.push(lines[i].replace(/^\s*>\s?/, ""));
        i++;
      }
      blocks.push({ kind: "quote", lines: buf });
      continue;
    }

    if (/^\s*[-*+]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*+]\s+/, ""));
        i++;
      }
      blocks.push({ kind: "ul", items });
      continue;
    }

    if (/^\s*\d+[.)]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+[.)]\s+/, ""));
        i++;
      }
      blocks.push({ kind: "ol", items });
      continue;
    }

    const buf: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^```/.test(lines[i]) &&
      !/^(#{1,6})\s+/.test(lines[i]) &&
      !/^\s*>/.test(lines[i]) &&
      !/^\s*[-*+]\s+/.test(lines[i]) &&
      !/^\s*\d+[.)]\s+/.test(lines[i])
    ) {
      buf.push(lines[i]);
      i++;
    }
    blocks.push({ kind: "p", text: buf.join("\n") });
  }
  return blocks;
}

const INLINE_RE =
  /(\[([^\]]+)\]\((https?:[^)\s]+|\/[^)\s]*)\))|(\*\*([^*]+)\*\*)|(__([^_]+)__)|(~~([^~]+)~~)|(\*([^*]+)\*)|(_([^_]+)_)/g;

function renderInline(text: string, key: string): ReactNode[] {
  const out: ReactNode[] = [];
  const segments = text.split(/(`[^`]+`)/g);
  segments.forEach((seg, si) => {
    if (!seg) return;
    if (seg.length >= 2 && seg.startsWith("`") && seg.endsWith("`")) {
      out.push(
        <code key={`${key}-code-${si}`} className="md-inline-code">
          {seg.slice(1, -1)}
        </code>,
      );
      return;
    }
    let last = 0;
    let idx = 0;
    let m: RegExpExecArray | null;
    INLINE_RE.lastIndex = 0;
    while ((m = INLINE_RE.exec(seg)) !== null) {
      if (m.index > last) out.push(seg.slice(last, m.index));
      const kk = `${key}-${si}-${idx++}`;
      if (m[1]) {
        out.push(
          <a key={kk} href={m[3]} target="_blank" rel="noreferrer">
            {m[2]}
          </a>,
        );
      } else if (m[4]) {
        out.push(<strong key={kk}>{m[5]}</strong>);
      } else if (m[6]) {
        out.push(<strong key={kk}>{m[7]}</strong>);
      } else if (m[8]) {
        out.push(<del key={kk}>{m[9]}</del>);
      } else if (m[10]) {
        out.push(<em key={kk}>{m[11]}</em>);
      } else if (m[12]) {
        out.push(<em key={kk}>{m[13]}</em>);
      }
      last = m.index + m[0].length;
    }
    if (last < seg.length) out.push(seg.slice(last));
  });
  return out;
}

function Heading({ level, children, k }: { level: number; children: ReactNode; k: string }) {
  const cls = "md-h";
  if (level <= 1) return <h1 key={k} className={cls}>{children}</h1>;
  if (level === 2) return <h2 key={k} className={cls}>{children}</h2>;
  if (level === 3) return <h3 key={k} className={cls}>{children}</h3>;
  if (level === 4) return <h4 key={k} className={cls}>{children}</h4>;
  if (level === 5) return <h5 key={k} className={cls}>{children}</h5>;
  return <h6 key={k} className={cls}>{children}</h6>;
}

export function Markdown({ content }: { content: string }) {
  const blocks = parseBlocks(content);
  return (
    <div className="md">
      {blocks.map((b, i) => {
        const key = `b-${i}`;
        switch (b.kind) {
          case "code":
            return (
              <pre key={key} className="md-pre">
                <code className={b.lang ? `language-${b.lang}` : undefined}>
                  {b.text}
                </code>
              </pre>
            );
          case "heading":
            return (
              <Heading key={key} level={b.level} k={key}>
                {renderInline(b.text, key)}
              </Heading>
            );
          case "ul":
            return (
              <ul key={key} className="md-ul">
                {b.items.map((it, j) => (
                  <li key={`${key}-${j}`}>{renderInline(it, `${key}-${j}`)}</li>
                ))}
              </ul>
            );
          case "ol":
            return (
              <ol key={key} className="md-ol">
                {b.items.map((it, j) => (
                  <li key={`${key}-${j}`}>{renderInline(it, `${key}-${j}`)}</li>
                ))}
              </ol>
            );
          case "quote":
            return (
              <blockquote key={key} className="md-quote">
                {b.lines.map((ln, j) => (
                  <p key={`${key}-${j}`}>{renderInline(ln, `${key}-${j}`)}</p>
                ))}
              </blockquote>
            );
          case "table":
            return (
              <div key={key} className="md-table-wrap">
                <table className="md-table">
                  <thead>
                    <tr>
                      {b.header.map((c, j) => (
                        <th key={`${key}-h${j}`}>{renderInline(c, `${key}-h${j}`)}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {b.rows.map((r, ri) => (
                      <tr key={`${key}-r${ri}`}>
                        {r.map((c, ci) => (
                          <td key={`${key}-r${ri}-c${ci}`}>
                            {renderInline(c, `${key}-r${ri}-c${ci}`)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );
          case "hr":
            return <hr key={key} className="md-hr" />;
          default:
            return (
              <p key={key} className="md-p">
                {renderInline(b.text.replace(/\n/g, " "), key)}
              </p>
            );
        }
      })}
    </div>
  );
}
