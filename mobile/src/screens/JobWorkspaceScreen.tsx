import { useState } from "react";
import { Linking, Platform, Pressable, RefreshControl, ScrollView, StyleSheet, Text, TextInput, View } from "react-native";
import type { DayAssignment, EmployeeOperationsService } from "../api/employeeOperations";
import { fieldIdempotencyKey, type FieldService } from "../api/fieldService";
import { colors, spacing } from "../design/tokens";
import { useAssignmentDetail } from "../myDay/useAssignmentDetail";
import type { NetworkMonitor } from "../network/networkMonitor";
import { useFieldWorkspace } from "../field/useFieldWorkspace";
import { PrimaryButton } from "../components/PrimaryButton";
import { useFieldContext } from "../field/useFieldContext";
import type { TimekeepingService } from "../api/timekeeping";
import { JobClockPanel } from "../components/JobClockPanel";

function lifecycleAction(status: string | null) {
  if (status === "ready" || status === "active") return { action: "start" as const, label: "Start Work" };
  if (status === "in_progress") return { action: "pause" as const, label: "Pause Work" };
  if (status === "paused") return { action: "resume" as const, label: "Resume Work" };
  return null;
}

const requirementLabels: Record<string, string> = {
  work_performed_summary: "Add a work summary",
  customer_disposition: "Record the customer outcome",
  commercial_authorization: "Resolve Estimate or non-billable authorization",
};

function nextStep(arrival: string, jobStatus: string | null, completionReady: boolean) {
  if (arrival === "pending") return "Go when ready, then tap On My Way";
  if (arrival === "en_route") return "At the site, tap Mark Arrived";
  if (jobStatus === "ready" || jobStatus === "active") return "Tap Start Work when service begins";
  if (jobStatus === "paused") return "Resume Work when ready";
  if (jobStatus === "in_progress" && completionReady) return "Review and complete the Job";
  if (jobStatus === "in_progress") return "Finish the items under Before completion";
  if (jobStatus === "completed") return "Job complete — remember My Time is separate";
  return "Refresh for the latest Job action";
}

function money(amount: number | null, currency: string | null) {
  if (amount === null || !currency) return "Unavailable";
  return new Intl.NumberFormat(undefined, { style: "currency", currency }).format(amount);
}

function formatWindow(value: string, timezone: string) {
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short", timeZone: timezone }).format(new Date(value));
}

function locationLines(assignment: DayAssignment) {
  const location = assignment.service_location;
  return [location.label, location.address_line_1, location.address_line_2, `${location.city}, ${location.state} ${location.postal_code}`, location.country === "US" ? null : location.country].filter(Boolean);
}

export function directionsUrl(assignment: DayAssignment, platform: "ios" | "android" = Platform.OS === "ios" ? "ios" : "android") {
  const address = locationLines(assignment).join(", ");
  const destination = encodeURIComponent(address);
  return platform === "ios" ? `https://maps.apple.com/?daddr=${destination}` : `geo:0,0?q=${destination}`;
}

export function phoneUrl(phone: string) { return `tel:${phone.replace(/[^0-9+*#,;]/g, "")}`; }
export function emailUrl(email: string) { return `mailto:${email.trim()}`; }

function Detail({ assignment, timezone, stale, onDirections }: { assignment: DayAssignment; timezone: string; stale: boolean; onDirections(): void }) {
  return <View accessible accessibilityLabel={`${stale ? "Stale assignment detail" : "Authoritative assignment detail"}, ${assignment.customer_display_name}, ${assignment.appointment_status}, ${assignment.assignment_role}`} style={styles.detail}>
    <Text style={styles.kicker}>{stale ? "LAST CONFIRMED — STALE" : "ASSIGNED WORK"}</Text>
    <Text accessibilityRole="header" style={styles.customer}>{assignment.customer_display_name}</Text>
    <Text style={styles.window}>{formatWindow(assignment.window_start_at, timezone)} – {formatWindow(assignment.window_end_at, timezone)}</Text>
    <View style={styles.section}><Text style={styles.sectionTitle}>Service location</Text>{locationLines(assignment).map((line, index) => <Text key={`${index}-${line}`} style={styles.line}>{line}</Text>)}<Pressable accessibilityRole="link" accessibilityLabel={`Open directions to ${assignment.service_location.label}`} onPress={onDirections} style={styles.directions}><Text style={styles.directionsText}>Open Directions</Text></Pressable></View>
    {assignment.service_category && <View style={styles.section}><Text style={styles.sectionTitle}>Service category</Text><Text style={styles.line}>{assignment.service_category}</Text></View>}
    <View style={styles.section}><Text style={styles.sectionTitle}>Assignment</Text><Text style={styles.line}>Appointment {assignment.appointment_number}</Text><Text style={styles.line}>Appointment status: {assignment.appointment_status}</Text>{assignment.job_number && <Text style={styles.line}>Job {assignment.job_number}</Text>}{assignment.job_status && <Text style={styles.line}>Job status: {assignment.job_status}</Text>}<Text style={styles.line}>{assignment.assignment_role === "primary" ? "Primary assignment" : "Crew assignment"} · {assignment.assignment_status}</Text></View>
  </View>;
}

export function JobWorkspaceScreen({ appointmentId, initialAssignment, initialTimezone, businessDate, service, fieldService, timekeeping, network, canReadField = false, canExecuteField = false, canPunch = false, canReadAssets = false, canReadEstimates = false, canReadSources = false, canReadPriceBook = false, canCollectPayments = false }: { appointmentId: string; initialAssignment: DayAssignment | null; initialTimezone: string; businessDate?: string; service: EmployeeOperationsService; fieldService: FieldService; timekeeping?: TimekeepingService; network: NetworkMonitor; canReadField?: boolean; canExecuteField?: boolean; canPunch?: boolean; canReadAssets?: boolean; canReadEstimates?: boolean; canReadSources?: boolean; canReadPriceBook?: boolean; canCollectPayments?: boolean }) {
  const detail = useAssignmentDetail(service, network, appointmentId, initialAssignment);
  const [directionsError, setDirectionsError] = useState(false);
  const [summary, setSummary] = useState("");
  const [contactActionError, setContactActionError] = useState(false);
  const [paymentLinkError, setPaymentLinkError] = useState(false);
  const timezone = detail.timezone ?? initialTimezone;
  const serviceDate = businessDate ?? detail.assignment?.window_start_at.slice(0, 10) ?? initialAssignment?.window_start_at.slice(0, 10) ?? new Date().toISOString().slice(0, 10);
  const field = useFieldWorkspace(fieldService, network, appointmentId, detail.assignment?.job_id ?? initialAssignment?.job_id ?? null, serviceDate, canReadField);
  const context = useFieldContext(fieldService, network, detail.assignment?.job_id ?? initialAssignment?.job_id ?? null, canReadAssets, canReadEstimates, canReadSources, canReadPriceBook);
  const stale = (detail.status === "offline" || detail.status === "error") && detail.assignment !== null;
  const message = detail.status === "not_authorized" ? "You are not authorized to view this assignment."
    : detail.status === "identity_not_ready" ? "Your employee account is not ready for assigned work."
    : detail.status === "session_expired" ? "Your session has expired. Please sign in again."
    : detail.status === "not_available" ? "This Job is no longer assigned to you."
    : detail.status === "offline" ? (stale ? "You're offline. This detail is last confirmed and may be stale." : "You're offline. Connect to confirm this assignment.")
    : detail.status === "error" ? (stale ? "Unable to refresh. This detail is last confirmed and may be stale." : "Unable to load this assignment. Check your connection and try again.")
    : null;
  async function openDirections() {
    if (!detail.assignment) return;
    const url = directionsUrl(detail.assignment);
    setDirectionsError(false);
    try {
      if (!(await Linking.canOpenURL(url))) throw new Error("No map application");
      await Linking.openURL(url);
    } catch {
      setDirectionsError(true);
    }
  }
  async function openContact(url: string) {
    setContactActionError(false);
    try {
      if (!(await Linking.canOpenURL(url))) throw new Error("Contact action unavailable");
      await Linking.openURL(url);
    } catch {
      setContactActionError(true);
    }
  }
  async function openHostedCheckout() {
    if (!context.jobSources || !fieldService.createHostedCheckout) return;
    setPaymentLinkError(false);
    try {
      const checkout = await fieldService.createHostedCheckout(context.jobSources.job_id);
      if (!checkout.checkout_url || !(await Linking.canOpenURL(checkout.checkout_url))) throw new Error("Hosted checkout unavailable");
      await Linking.openURL(checkout.checkout_url);
    } catch {
      setPaymentLinkError(true);
    }
  }
  const refreshAll = () => Promise.all([detail.refresh(), field.refresh(), context.refresh()]);
  return <ScrollView testID="job-workspace-scroll" keyboardShouldPersistTaps="handled" keyboardDismissMode="on-drag" style={styles.safe} contentContainerStyle={styles.body} refreshControl={<RefreshControl refreshing={detail.status === "loading" || detail.refreshing || field.status === "loading" || context.status === "loading"} onRefresh={() => void refreshAll()} accessibilityLabel="Refresh latest Job information" />}>
    <Text accessibilityRole="header" style={styles.title}>Job</Text>
    <Text style={styles.readOnly}>{canExecuteField ? "Job status and My Time are separate." : "Read-only assigned work. Job status and My Time are separate."}</Text>
    {directionsError && <Text accessibilityRole="alert" style={styles.message}>Directions are unavailable on this device. The service address remains shown below.</Text>}
    {contactActionError && <Text accessibilityRole="alert" style={styles.message}>This contact action is unavailable on this device. The confirmed contact details remain shown below.</Text>}
    {paymentLinkError && <Text accessibilityRole="alert" style={styles.message}>Secure checkout could not be confirmed. Do not retry until payment reconciliation is reviewed.</Text>}
    {message && <Text accessibilityRole="alert" style={stale ? styles.stale : styles.message}>{message}</Text>}
    {detail.status === "loading" && !detail.assignment && <Text accessibilityLabel="Loading authoritative assignment detail">Loading assignment…</Text>}
    {detail.assignment && <Detail assignment={detail.assignment} timezone={timezone} stale={stale} onDirections={() => void openDirections()} />}
    {canReadField && detail.assignment?.job_id && <View style={styles.detail} accessible accessibilityLabel="Authoritative field workflow">
      <Text style={styles.sectionTitle}>Work progress</Text>
      {field.item && <View style={styles.nextAction} accessible accessibilityLabel={`Next step: ${nextStep(field.item.arrival_state, field.item.job_status, field.job?.completion_ready ?? false)}`}><Text style={styles.kicker}>NEXT STEP</Text><Text style={styles.nextActionText}>{nextStep(field.item.arrival_state, field.item.job_status, field.job?.completion_ready ?? false)}</Text></View>}
      {field.status === "loading" && <Text>Refreshing latest Job…</Text>}
      {field.status === "offline" && <Text accessibilityRole="alert" style={styles.stale}>You're offline. Field actions are disabled; displayed state may be stale.</Text>}
      {field.status === "forbidden" && <Text accessibilityRole="alert">This assignment is no longer available for field execution.</Text>}
      {(field.status === "conflict" || field.status === "error") && <Text accessibilityRole="alert">We couldn't confirm that action yet. Refresh the latest Job before trying again.</Text>}
      {field.mutationResult === "confirming" && <Text accessibilityRole="alert">Confirming with ACP…</Text>}
      {field.mutationResult === "confirmed" && <Text accessibilityRole="alert">Action confirmed.</Text>}
      {field.mutationResult === "reconciled" && <Text accessibilityRole="alert">The latest Job state is shown. Review it before trying another action.</Text>}
      {field.mutationResult === "not_sent" && <Text accessibilityRole="alert">Connection unavailable. The action was not sent; retry after the Job is live.</Text>}
      {field.mutationResult === "uncertain" && <Text accessibilityRole="alert" style={styles.stale}>We couldn't confirm that action yet. Do not tap again until refresh shows the latest Job.</Text>}
      {field.item && <><Text>Travel status: {field.item.arrival_state.replaceAll("_", " ")}</Text><Text>Assignment: {field.item.assignment_status}</Text></>}
      {field.job && <><Text>Work summary: {field.job.work_summary_recorded ? "Recorded" : "Required"}</Text><Text>Customer outcome: {field.job.customer_disposition ?? "Not recorded"}</Text><Text style={styles.sectionTitle}>{field.job.completion_ready ? "Ready to complete" : "Before completion"}</Text>{!field.job.completion_ready && (field.job.missing_requirements.length ? field.job.missing_requirements : ["requirements pending"]).map((requirement) => <Text key={requirement} style={styles.line}>• {requirementLabels[requirement] ?? "Complete the remaining required Job information"}</Text>)}<Text>Invoice handoff: {field.job.invoice_handoff_status ?? "Not available"}</Text></>}
      {timekeeping && field.item?.job_id && <JobClockPanel service={timekeeping} network={network} jobId={field.item.job_id} appointmentId={appointmentId} enabled={canExecuteField && canPunch} />}
      {canExecuteField && field.item && field.item.job_id && field.item.job_version && <View style={styles.section}>
        {field.item.arrival_state === "pending" && <PrimaryButton label="On My Way" accessibilityLabel="Confirm On My Way with ACP" disabled={field.status !== "ready"} onPress={() => void field.mutate(() => fieldService.arrival(appointmentId, "en_route", field.item!.assignment_version))} />}
        {field.item.arrival_state === "en_route" && <PrimaryButton label="Mark Arrived" disabled={field.status !== "ready"} onPress={() => void field.mutate(() => fieldService.arrival(appointmentId, "arrived", field.item!.assignment_version))} />}
        {field.item.arrival_state === "arrived" && lifecycleAction(field.item.job_status) && <PrimaryButton label={lifecycleAction(field.item.job_status)!.label} disabled={field.status !== "ready"} onPress={() => void field.mutate(() => fieldService.transition(field.item!.job_id!, lifecycleAction(field.item!.job_status)!.action, field.item!.job_version!))} />}
        {field.job?.completion_ready && field.item.job_status === "in_progress" && <PrimaryButton label="Complete Work" disabled={field.status !== "ready"} onPress={() => void field.mutate(() => fieldService.transition(field.item!.job_id!, "complete", field.item!.job_version!))} />}
        <Text style={styles.sectionTitle}>Work performed</Text><TextInput accessibilityLabel="Work performed summary" multiline value={summary} onChangeText={setSummary} editable={field.status === "ready"} style={styles.input} placeholder="Describe completed work" />
        <PrimaryButton label="Save Work Summary" disabled={!summary.trim() || field.status !== "ready"} onPress={() => void field.mutate(async () => { await fieldService.workSummary(field.item!.job_id!, summary.trim(), field.item!.job_version!, field.item!.assignment_version, fieldIdempotencyKey("work-summary")); setSummary(""); })} />
        <Text style={styles.sectionTitle}>Customer work approval</Text><PrimaryButton label="Customer Approved Work" disabled={field.status !== "ready"} onPress={() => void field.mutate(() => fieldService.customerDisposition(field.item!.job_id!, "approved", null, null, field.item!.job_version!, field.item!.assignment_version, fieldIdempotencyKey("approval-approved")))} /><PrimaryButton label="Customer Unavailable" disabled={field.status !== "ready"} onPress={() => void field.mutate(() => fieldService.customerDisposition(field.item!.job_id!, "unavailable", null, null, field.item!.job_version!, field.item!.assignment_version, fieldIdempotencyKey("approval-unavailable")))} /><PrimaryButton label="Customer Refused" disabled={field.status !== "ready"} onPress={() => void field.mutate(() => fieldService.customerDisposition(field.item!.job_id!, "refused", null, null, field.item!.job_version!, field.item!.assignment_version, fieldIdempotencyKey("approval-refused")))} />
        <PrimaryButton label="Refresh Invoice Handoff" disabled={field.status !== "ready"} onPress={() => void field.mutate(() => fieldService.refreshHandoff(field.item!.job_id!, field.item!.job_version!, field.item!.assignment_version))} />
        <Text style={styles.readOnly}>ACP confirms every action before showing it as complete. Job actions never create a My Time punch.</Text>
      </View>}
      {(canReadAssets || canReadEstimates || canReadSources || canReadPriceBook) && <View style={styles.section} accessible accessibilityLabel="Assignment scoped field context">
        <Text style={styles.sectionTitle}>Field context</Text>
        {context.status === "loading" && <Text>Refreshing latest field context…</Text>}
        {context.status === "stale" && <Text accessibilityRole="alert" style={styles.stale}>LAST CONFIRMED — STALE. Actions requiring current context remain unavailable.</Text>}
        {context.status === "offline" && <Text accessibilityRole="alert">Field context is unavailable offline until first confirmed.</Text>}
        {context.status === "denied" && <Text accessibilityRole="alert">Permission or assignment changed. Field context is no longer available.</Text>}
        {context.status === "unavailable" && <Text accessibilityRole="alert">Field context is unavailable. Pull to refresh when connected.</Text>}
        {canReadSources && context.jobSources && <View accessibilityLabel="Assigned Job customer contact">
          <Text style={styles.sectionTitle}>Customer contact</Text>
          {!context.jobSources.contact ? <Text style={styles.line}>No active customer contact is available for this Job.</Text> : <View style={styles.contextCard}>
            <Text style={styles.sectionTitle}>{context.jobSources.contact.display_name}</Text>
            <Text style={styles.line}>Work approval: {context.jobSources.contact.can_approve_work ? "Authorized contact" : "Not confirmed"}</Text>
            {context.jobSources.contact.phone && <><Text style={styles.line}>{context.jobSources.contact.phone}</Text><Pressable accessibilityRole="link" accessibilityLabel={`Call ${context.jobSources.contact.display_name}`} onPress={() => void openContact(phoneUrl(context.jobSources!.contact!.phone!))} style={styles.directions}><Text style={styles.directionsText}>Call Customer</Text></Pressable></>}
            {context.jobSources.contact.email && <><Text style={styles.line}>{context.jobSources.contact.email}</Text><Pressable accessibilityRole="link" accessibilityLabel={`Email ${context.jobSources.contact.display_name}`} onPress={() => void openContact(emailUrl(context.jobSources!.contact!.email!))} style={styles.directions}><Text style={styles.directionsText}>Email Customer</Text></Pressable></>}
          </View>}
          <Text style={styles.readOnly}>Calling or composing email opens the device app. ACP Employee does not send a message automatically.</Text>
          {canCollectPayments && context.readiness?.payment_collection === "provider_hosted" && context.jobSources.invoice && context.jobSources.invoice.open_amount > 0 && <><PrimaryButton label="Open secure customer checkout" accessibilityLabel="Open processor hosted customer checkout" onPress={() => void openHostedCheckout()} /><Text style={styles.readOnly}>Card and bank details stay on the processor-hosted page. ACP Employee never receives them.</Text></>}
        </View>}
        {canReadAssets && context.equipment && <View accessibilityLabel="Assigned Job equipment">
          <Text style={styles.sectionTitle}>Equipment</Text>
          {context.equipment.items.length === 0 ? <Text style={styles.line}>No equipment is related to this Job.</Text> : context.equipment.items.map((asset) => <View key={asset.asset_id} style={styles.contextCard}><Text style={styles.sectionTitle}>{asset.display_name}</Text><Text style={styles.line}>{[asset.manufacturer, asset.model].filter(Boolean).join(" · ") || "Equipment details unavailable"}</Text><Text style={styles.line}>Status: {asset.lifecycle.replaceAll("_", " ")}</Text><Text style={styles.line}>Installation evidence: {asset.installation_state?.replaceAll("_", " ") ?? "Unavailable"}</Text><Text style={styles.line}>Warranty evidence: {asset.warranty_state?.replaceAll("_", " ") ?? "Unavailable — coverage not determined"}</Text><Text style={styles.sectionTitle}>Recent service</Text>{asset.service_history.length ? asset.service_history.map((item, index) => <Text key={`${item.occurred_at}-${index}`} style={styles.line}>{new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(new Date(item.occurred_at))} · {item.kind.replaceAll("_", " ")} · {item.state.replaceAll("_", " ")}</Text>) : <Text style={styles.line}>No related service evidence is available.</Text>}<Text style={styles.readOnly}>Showing up to {context.equipment?.history_limit ?? 10} related records.</Text><Text style={styles.line}>Protected evidence: {asset.evidence.some((item) => item.protected_document_available) ? "Available through ACP" : "None confirmed"}</Text></View>)}
          <Text style={styles.readOnly}>Photos and documents aren't available yet. No device file is uploaded or retried.</Text>
        </View>}
        {canReadAssets && context.readiness && <View><Text style={styles.sectionTitle}>My field readiness</Text><Text style={styles.line}>Workforce profile: {context.readiness.workforce_profile_available ? "Available" : "Not configured"}</Text><Text style={styles.line}>Branch eligibility: {context.readiness.branch_eligible ? "Confirmed" : "Not confirmed"}</Text><Text style={styles.line}>Availability: {context.readiness.availability_state ?? "No current evidence"}</Text>{context.readiness.fleet.map((asset) => <Text key={asset.asset_id} style={styles.line}>{asset.display_name}: {asset.out_of_service ? "Out of service" : asset.readiness_state ?? "Readiness unavailable"}; inspection {asset.inspection_state ?? "unavailable"}; maintenance {asset.maintenance_state ?? "unavailable"}</Text>)}<Text style={styles.readOnly}>Vehicle inspection checklists aren't available yet.</Text></View>}
        {canReadEstimates && context.estimate && <View accessibilityLabel="Assigned Job Estimate presentation"><Text style={styles.sectionTitle}>Estimate for this Job</Text>{!context.estimate.available ? <Text style={styles.line}>No current issued Estimate is related to this Job.</Text> : <><Text style={styles.readOnly}>{context.estimate.estimate_number} · {context.estimate.estimate_status}</Text><Text style={styles.estimateTitle}>{context.estimate.proposal_title}</Text>{context.estimate.customer_message && <Text style={styles.line}>{context.estimate.customer_message}</Text>}{context.estimate.lines.map((line) => <View key={line.position} style={styles.estimateLine}><Text style={styles.line}>{line.title}</Text>{line.description && <Text style={styles.readOnly}>{line.description}</Text>}<Text style={styles.line}>{money(line.line_total, line.currency)}</Text></View>)}<Text style={styles.estimateTotal}>Total {money(context.estimate.total_amount, context.estimate.currency)}</Text><Text style={styles.line}>Customer decision: {context.estimate.acceptance_status?.replaceAll("_", " ")}</Text><Text style={styles.readOnly}>Issued revision {context.estimate.revision_number}. This view cannot edit pricing or accept the Estimate.</Text></>}</View>}
        {canReadPriceBook && context.priceBookItems && <View accessibilityLabel="Assigned Job Price Book">
          <Text style={styles.sectionTitle}>Price Book</Text>
          {context.priceBookItems.length === 0 ? <Text style={styles.line}>No active Price Book items are available for this Branch.</Text> : context.priceBookItems.map((item) => <View key={item.item_id} style={styles.contextCard}><Text style={styles.sectionTitle}>{item.name}</Text><Text style={styles.readOnly}>{item.code}</Text><Text style={styles.line}>{item.customer_description}</Text><Text style={styles.line}>{money(item.unit_price, item.currency)}</Text></View>)}
          <Text style={styles.readOnly}>Read-only current pricing for this assigned Job. Adding items to an Estimate is not available here.</Text>
        </View>}
      </View>}
      <View style={styles.section} accessible accessibilityLabel="Additional field capability readiness">
        <Text style={styles.sectionTitle}>Availability</Text>
        <Text style={styles.line}>Customer messages: sent only by ACP Enterprise when enabled</Text>
        <Text style={styles.line}>Job notifications aren't available yet</Text>
        <Text style={styles.line}>Payment collection: {canCollectPayments && context.readiness?.payment_collection === "provider_hosted" ? "secure processor-hosted checkout available" : "not authorized in ACP Employee"}</Text>
      </View>
    </View>}
  </ScrollView>;
}

const styles = StyleSheet.create({ safe: { flex: 1, backgroundColor: colors.canvas }, body: { padding: spacing.lg, paddingBottom: spacing.xl, gap: spacing.md }, title: { fontSize: 30, fontWeight: "800", color: colors.text }, readOnly: { color: colors.muted, fontSize: 15, lineHeight: 22 }, message: { color: colors.text, fontSize: 16 }, stale: { color: colors.warning, fontWeight: "700", fontSize: 16, backgroundColor: "#FFF7D6", borderRadius: 12, padding: spacing.md }, detail: { backgroundColor: colors.surface, borderColor: colors.border, borderWidth: 1, borderRadius: 14, padding: spacing.lg, gap: spacing.md }, contextCard: { borderColor: colors.border, borderWidth: 1, borderRadius: 10, padding: spacing.md, gap: spacing.sm, marginVertical: spacing.sm }, nextAction: { backgroundColor: "#EAF4FF", borderRadius: 12, padding: spacing.md, gap: spacing.xs }, nextActionText: { color: colors.text, fontSize: 20, fontWeight: "800", lineHeight: 27 }, kicker: { fontSize: 13, fontWeight: "800", color: colors.brandDark }, customer: { fontSize: 24, fontWeight: "800", color: colors.text }, window: { fontSize: 17, fontWeight: "700", color: colors.brandDark }, section: { borderTopColor: colors.border, borderTopWidth: 1, paddingTop: spacing.md, gap: spacing.sm }, sectionTitle: { fontSize: 17, fontWeight: "700", color: colors.text }, line: { fontSize: 16, lineHeight: 23, color: colors.text }, estimateTitle: { fontSize: 22, fontWeight: "800", color: colors.text }, estimateLine: { borderTopWidth: 1, borderTopColor: colors.border, paddingVertical: spacing.sm, gap: spacing.xs }, estimateTotal: { fontSize: 25, fontWeight: "800", color: colors.text, paddingVertical: spacing.sm }, input: { minHeight: 100, borderWidth: 1, borderColor: colors.border, borderRadius: 10, padding: spacing.md, fontSize: 16, textAlignVertical: "top", color: colors.text, backgroundColor: colors.surface }, directions: { alignItems: "center", alignSelf: "flex-start", borderColor: colors.brand, borderRadius: 10, borderWidth: 1, justifyContent: "center", minHeight: 48, marginTop: spacing.sm, paddingHorizontal: spacing.md }, directionsText: { color: colors.brand, fontSize: 16, fontWeight: "700" } });
