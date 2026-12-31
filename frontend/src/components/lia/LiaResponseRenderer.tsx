import { Fragment } from "react";

function renderInline(value: string) {
  return value.split(/(\*\*[^*]+\*\*)/g).map((part, index) =>
    part.startsWith("**") && part.endsWith("**") ? (
      <strong key={`${part}-${index}`}>{part.slice(2, -2)}</strong>
    ) : (
      <Fragment key={`${part}-${index}`}>{part}</Fragment>
    ),
  );
}

function isTableRow(line: string) {
  return line.trim().startsWith("|") && line.trim().endsWith("|");
}

function tableCells(line: string) {
  return line.trim().slice(1, -1).split("|").map((cell) => cell.trim());
}

function isTableDivider(line: string) {
  return tableCells(line).every((cell) => /^:?-{3,}:?$/.test(cell));
}

/**
 * Renders the governed LIA answer contract without interpreting or inventing
 * business values. The backend remains responsible for the structured facts;
 * this component only presents headings, emphasis, lists and Markdown tables.
 */
export function LiaResponseRenderer({ text }: { text: string }) {
  const blocks = text.split(/\n{2,}/).map((block) => block.trim()).filter(Boolean);
  return (
    <div className="space-y-3 leading-7">
      {blocks.map((block, blockIndex) => {
        const lines = block.split("\n").map((line) => line.trim()).filter(Boolean);
        if (lines.length === 1 && /^#{1,3}\s+/.test(lines[0])) {
          return <h3 className="text-base font-semibold" key={`heading-${blockIndex}`}>{renderInline(lines[0].replace(/^#{1,3}\s+/, ""))}</h3>;
        }
        if (lines.length > 1 && lines.every((line) => /^[-*]\s+/.test(line))) {
          return <ul className="list-disc space-y-1 pl-5" key={`list-${blockIndex}`}>
            {lines.map((line) => <li key={line}>{renderInline(line.replace(/^[-*]\s+/, ""))}</li>)}
          </ul>;
        }
        if (lines.length >= 2 && lines.every(isTableRow)) {
          const rows = lines.filter((line) => !isTableDivider(line)).map(tableCells);
          const [header, ...body] = rows;
          if (header && header.length && body.every((row) => row.length === header.length)) {
            return <div className="overflow-x-auto" key={`table-${blockIndex}`}>
              <table className="min-w-full text-left text-sm">
                <thead><tr className="border-b border-stroke">{header.map((cell) => <th className="px-2 py-2 font-semibold" key={cell}>{renderInline(cell)}</th>)}</tr></thead>
                <tbody>{body.map((row, rowIndex) => <tr className="border-b border-stroke last:border-b-0" key={`${rowIndex}-${row.join("|")}`}>{row.map((cell, cellIndex) => <td className="px-2 py-2 tabular-nums" key={`${rowIndex}-${cellIndex}`}>{renderInline(cell)}</td>)}</tr>)}</tbody>
              </table>
            </div>;
          }
        }
        return <p key={`paragraph-${blockIndex}`}>
          {lines.map((line, index) => <Fragment key={`${line}-${index}`}>{index ? <br /> : null}{renderInline(line)}</Fragment>)}
        </p>;
      })}
    </div>
  );
}
