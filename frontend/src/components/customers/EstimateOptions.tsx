import type { EstimateOption } from "./validateEstimateOptions";

export function EstimateOptions({ options }: { options: EstimateOption[] }) {
  return <>
    {!options.length && <p>No option details available in the source.</p>}
    {options.map((option, index) => <div key={index} className="border-t border-stroke py-2">
      <p className="font-medium">{option.name || "Option " + (index + 1)}{option.id && " · " + option.id}</p>
      {option.status && <p>Option status · {option.status}</p>}
      {option.approval_status && <p>Approval · {option.approval_status}</p>}
      {option.notes.map((note, i) => <p key={i} className="whitespace-pre-wrap">Option note · {note}</p>)}
    </div>)}
  </>;
}
