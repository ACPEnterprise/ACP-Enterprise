import { Fragment } from "react";
import type { LiaStructuredBlock, LiaStructuredFormat } from "../../types/lia";

function renderInline(value: string) {
  return value.split(/(\*\*[^*]+\*\*)/g).map((part, index) =>
    part.startsWith("**") && part.endsWith("**") ? (
      <strong key={`${part}-${index}`}>{part.slice(2, -2)}</strong>
    ) : (
      <Fragment key={`${part}-${index}`}>{part}</Fragment>
    ),
  );
}

/** Question-independent rendering for governed LIA answer text. */
export function LiaResponseRenderer({ text }: { text: string }) {
  const blocks = text.split(/\n{2,}/).map((block) => block.trim()).filter(Boolean);
  return (
    <div className="space-y-3 leading-7">
      {blocks.map((block, blockIndex) => {
        const lines = block.split("\n").map((line) => line.trim()).filter(Boolean);
        if (lines.length > 1 && lines.every((line) => /^[-*]\s+/.test(line))) {
          return <ul className="list-disc space-y-1 pl-5" key={`list-${blockIndex}`}>
            {lines.map((line) => <li key={line}>{renderInline(line.replace(/^[-*]\s+/, ""))}</li>)}
          </ul>;
        }
        if (lines.length === 1 && /^#{1,3}\s+/.test(lines[0])) {
          return <h3 className="text-base font-semibold" key={`heading-${blockIndex}`}>{renderInline(lines[0].replace(/^#{1,3}\s+/, ""))}</h3>;
        }
        return <p key={`paragraph-${blockIndex}`}>
          {lines.map((line, index) => <Fragment key={`${line}-${index}`}>{index ? <br /> : null}{renderInline(line)}</Fragment>)}
        </p>;
      })}
    </div>
  );
}

const formatValue = (value: unknown, format: LiaStructuredFormat = "text") => {
  if (value === null || value === undefined || value === "") {
    return format === "text" ? "—" : "Unavailable";
  }
  if (format === "currency") {
    const amount = Number(value);
    return Number.isFinite(amount)
      ? new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(amount)
      : String(value);
  }
  if (format === "number") {
    const amount = Number(value);
    return Number.isFinite(amount) ? new Intl.NumberFormat("en-US").format(amount) : String(value);
  }
  if (format === "percent") {
    const amount = Number(value);
    return Number.isFinite(amount) ? `${new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 }).format(amount)}%` : String(value);
  }
  return String(value);
};

function renderStructuredBlock(block: LiaStructuredBlock, index: number) {
  if (block.type === "heading") {
    return <h3 className="text-lg font-semibold" key={`structured-heading-${index}`}>{renderInline(block.text)}</h3>;
  }
  if (block.type === "paragraph" || block.type === "recommendation") {
    return (
      <p className={block.type === "recommendation" ? "rounded-lg bg-surface-muted p-3" : ""} key={`structured-paragraph-${index}`}>
        {renderInline(block.text)}
      </p>
    );
  }
  if (block.type === "table") {
    return (
      <section className="space-y-2" aria-label={block.title} key={`structured-table-${index}`}>
        <h3 className="font-semibold">{block.title}</h3>
        <div className="overflow-x-auto rounded-lg border border-stroke">
          <table className="min-w-full text-sm">
            <thead className="bg-surface-muted text-left">
              <tr>{block.columns.map((column) => <th className="px-3 py-2 font-semibold" key={column.key}>{column.label}</th>)}</tr>
            </thead>
            <tbody>
              {block.rows.map((row, rowIndex) => (
                <tr className="border-t border-stroke" key={`row-${rowIndex}`}>
                  {block.columns.map((column) => <td className={column.format === "currency" || column.format === "number" || column.format === "percent" ? "whitespace-nowrap px-3 py-2 text-right tabular-nums" : "px-3 py-2"} key={column.key}>{formatValue(row[column.key], column.format)}</td>)}
                </tr>
              ))}
              {block.totals ? (
                <tr className="border-t-2 border-stroke bg-surface-muted font-semibold">
                  {block.columns.map((column, columnIndex) => <td className={column.format === "currency" || column.format === "number" || column.format === "percent" ? "whitespace-nowrap px-3 py-2 text-right tabular-nums" : "px-3 py-2"} key={column.key}>{columnIndex === 0 && block.totals?.label ? String(block.totals.label) : formatValue(block.totals?.[column.key], column.format)}</td>)}
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
        {block.missing_periods?.length ? <p className="text-sm text-content-muted">Incomplete periods: {block.missing_periods.join(", ")}.</p> : null}
      </section>
    );
  }
  if (block.type !== "chart") return null;
  return (
    <section className="space-y-2" aria-label={block.title} key={`structured-chart-${index}`}>
      <h3 className="font-semibold">{block.title}</h3>
      <div className="space-y-2">
        {block.data.map((row, rowIndex) => {
          const label = String(row[block.x_key] ?? "—");
          return <div className="grid grid-cols-[minmax(5rem,8rem)_1fr] items-center gap-3 text-sm" key={`chart-row-${rowIndex}`}><span>{label}</span><div className="space-y-1">{block.series.map((series) => { const numeric = Number(row[series.key]); const width = Number.isFinite(numeric) && numeric > 0 ? Math.min(100, Math.max(3, numeric)) : 3; return <div className="flex items-center gap-2" key={series.key}><div className="h-2 flex-1 overflow-hidden rounded-full bg-surface-muted"><div className="h-full rounded-full bg-action-primary" style={{ width: `${width}%` }} /></div><span className="w-28 text-right tabular-nums">{formatValue(row[series.key], series.format)}</span></div>; })}</div></div>;
        })}
      </div>
    </section>
  );
}

export function LiaStructuredResponseRenderer({ blocks }: { blocks: LiaStructuredBlock[] }) {
  return <div className="space-y-4">{blocks.map(renderStructuredBlock)}</div>;
}
