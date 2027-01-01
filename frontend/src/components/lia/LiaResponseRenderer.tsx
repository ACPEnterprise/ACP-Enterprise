import { Fragment } from "react";

function renderInline(value: string) {
  return value.split(/(\*\*[^*]+\*\*|\bUnavailable\b)/g).map((part, index) =>
    part === "Unavailable" ? (
      <span aria-label="Unavailable" className="font-medium text-content-muted" key={`${part}-${index}`}>
        Unavailable
      </span>
    ) : part.startsWith("**") && part.endsWith("**") ? (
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
