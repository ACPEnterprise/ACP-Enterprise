const labels = {
  customer: { primary_phone: "Primary phone", secondary_phone: "Secondary phone", email: "Email" },
  contact: { mobile_phone: "Mobile phone", office_phone: "Office phone", email: "Email" },
  imported: { mobile_number: "Mobile phone", home_number: "Home phone", work_number: "Work phone", phone: "Phone", email: "Email" },
};

// Search responses describe the field that matched, never a new recipient.
export function contactMatchText(source: keyof typeof labels, channels: unknown) {
  if (!Array.isArray(channels)) return "";
  return Object.entries(labels[source])
    .filter(([field]) => channels.includes(field))
    .map(([, name]) => name).join(", ");
}
