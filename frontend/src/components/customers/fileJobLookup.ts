export function fileJobLookup(input: string) {
  const term = input.trim();
  if (/^JOB-[0-9]{6,20}$/i.test(term)) return { job_number: term.toUpperCase() };
  if (!/^(?:[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$/i.test(term)) return;
  const hex = term.toLowerCase().replaceAll("-", "");
  return { job_id: [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-") };
}
