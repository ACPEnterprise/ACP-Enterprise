export type EstimateOption = {
  id?: string; name?: string; status?: string; approval_status?: string; notes: string[];
};

export function validEstimateOptions(options: unknown): options is EstimateOption[] {
  const text = (value: unknown) => typeof value === "string" && !!value.trim();
  return Array.isArray(options) && options.every(option =>
    Array.isArray(option?.notes) && option.notes.every(text)
    && [option.id, option.name, option.status, option.approval_status].every(value => value === undefined || text(value)));
}
