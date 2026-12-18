import {
  ChevronLeft,
  ChevronRight,
  RefreshCw,
  Settings,
} from "lucide-react";
import { Fragment, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import { getOperatorApiError } from "../api/errors";
import { useAuth, useHasPermission } from "../auth";
import { DispatchAssignmentPanel } from "../components/dispatch/DispatchAssignmentPanel";
import { DispatchRecommendationPanel } from "../components/dispatch/DispatchRecommendationPanel";
import { activeDispatchAssignment } from "../components/dispatch/dispatchOperations";
import { BookCustomerWorkPanel } from "../components/scheduling/BookCustomerWorkPanel";
import { quarterHourDropMinute } from "../components/scheduling/calendarDragDrop";
import {
  calendarIssues,
  CURRENT_CALENDAR_QUERY_RANGE,
  sortAppointments,
} from "../components/scheduling/calendarOperations";
import {
  NeedsSchedulingQueue,
  type QueueAssignmentFilter,
  type QueueSort,
} from "../components/scheduling/NeedsSchedulingQueue";
import { schedulingMutationRecovery, schedulingOverrideConstraints } from "../components/scheduling/schedulingRecovery";
import {
  dayRange,
  localDateValue,
  moveDate,
  operationalJobStatuses,
} from "../components/dispatch/dispatchPresentation";
import { useDispatchBoard } from "../hooks/useDispatch";
import { useCalendarPlacement } from "../hooks/useOperations";
import { useJobs } from "../hooks/useJobs";
import {
  useBranchCalendarRoster,
  useBranchSchedulingPolicy,
  useAppointments,
  useRescheduleAppointment,
} from "../hooks/useScheduling";
import {
  appointmentDetailPath,
  customerDetailPath,
  jobDetailPath,
  schedulingPath,
  withSchedulingReturn,
} from "../routing/paths";
import type { DispatchBoardItem } from "../types/dispatch";
import type { JobListItem, JobPriority, JobStatus } from "../types/jobs";
import type { SchedulingOverrideReason } from "../types/operations";
import type {
  AppointmentDetail,
  AppointmentStatus,
  BranchCalendarTechnician,
  BranchSchedulingPolicy,
} from "../types/scheduling";
import {
  Alert,
  Badge,
  Button,
  Card,
  ConfirmationDialog,
  Input,
  Select,
  Spinner,
} from "../ui";

const START_HOUR = 0;
const END_HOUR = 24;
const MINUTES_VISIBLE = (END_HOUR - START_HOUR) * 60;
const MONTH_VISIBLE_APPOINTMENTS = 3;
const DEFAULT_DAILY_ASSIGNMENT_TARGET = 4;
const TECHNICIAN_COLORS = ["#2563eb", "#0f766e", "#c2410c", "#7c3aed", "#be123c", "#4d7c0f"] as const;
const statuses: readonly AppointmentStatus[] = [
  "draft",
  "scheduled",
  "confirmed",
  "completed",
  "cancelled",
  "no_show",
];
type Perspective = "schedule" | "dispatch";
type View = "day" | "week" | "work_week" | "month" | "unassigned";
type CalendarQuickAction = "job" | "estimate" | "appointment";
type CalendarContext = {
  readonly date: string;
  readonly startMinute: number;
  readonly employeeId: string;
  readonly technicianLabel: string;
  readonly clientX: number;
  readonly clientY: number;
};
type PendingCalendarMove = {
  readonly appointment: AppointmentDetail;
  readonly employeeId: string;
  readonly technicianLabel: string;
  readonly startMinute: number;
  readonly date: string;
};
const views: readonly View[] = [
  "day",
  "week",
  "work_week",
  "month",
  "unassigned",
];

type SchedulingPreferences = {
  view?: View;
  branchId?: string;
  status?: AppointmentStatus | "";
  technician?: string;
  selectedTechnicianIds?: string[];
  serviceCategory?: string;
  compactAppointmentCards?: boolean;
};

const schedulingPreferencesKey = (companyId?: string) =>
  `twelve-hats:scheduling-preferences:${companyId ?? "default"}`;

function readSchedulingPreferences(companyId?: string): SchedulingPreferences {
  try {
    const value = window.localStorage.getItem(schedulingPreferencesKey(companyId));
    return value ? (JSON.parse(value) as SchedulingPreferences) : {};
  } catch {
    return {};
  }
}

const label = (value: string) => value.replaceAll("_", " ");
const technicianColor = (employeeId: string) => {
  let hash = 0;
  for (const character of employeeId) hash = (hash * 31 + character.charCodeAt(0)) >>> 0;
  return TECHNICIAN_COLORS[hash % TECHNICIAN_COLORS.length];
};
const time = (value: string | null) =>
  value
    ? new Date(value).toLocaleTimeString([], {
        hour: "numeric",
        minute: "2-digit",
      })
    : "Time unknown";
const zonedParts = (value: Date, timeZone: string) =>
  Object.fromEntries(
    new Intl.DateTimeFormat("en-CA", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    })
      .formatToParts(value)
      .filter((part) => part.type !== "literal")
      .map((part) => [part.type, part.value]),
  );
const zonedDateKey = (value: Date, timeZone: string) => {
  const parts = zonedParts(value, timeZone);
  return `${parts.year}-${parts.month}-${parts.day}`;
};
const zonedMinute = (value: Date, timeZone: string) => {
  const parts = zonedParts(value, timeZone);
  return Number(parts.hour) * 60 + Number(parts.minute);
};
const branchTime = (value: string | null, timeZone: string) =>
  value
    ? new Date(value).toLocaleTimeString([], { hour: "numeric", minute: "2-digit", timeZone })
    : "Time unknown";
const isCapacityUnreconciled = (item: AppointmentDetail) =>
  ["scheduled", "confirmed"].includes(item.status) &&
  item.capacity_state === "legacy_unreconciled";
const toLocalInput = (value: string | null) => {
  if (!value) return "";
  const date = new Date(value);
  const number = (part: number) => String(part).padStart(2, "0");
  return `${date.getFullYear()}-${number(date.getMonth() + 1)}-${number(date.getDate())}T${number(date.getHours())}:${number(date.getMinutes())}`;
};

function weekRange(date: string) {
  const selected = new Date(`${date}T12:00:00`);
  const start = new Date(selected);
  start.setDate(selected.getDate() - selected.getDay());
  const end = new Date(start);
  end.setDate(start.getDate() + 7);
  return {
    startAt: new Date(
      start.getFullYear(),
      start.getMonth(),
      start.getDate(),
    ).toISOString(),
    endAt: new Date(
      end.getFullYear(),
      end.getMonth(),
      end.getDate(),
    ).toISOString(),
  };
}

function calendarRange(date: string, view: View) {
  const safeDate = /^\d{4}-\d{2}-\d{2}$/.test(date)
    ? date
    : localDateValue(new Date());
  if (view === "day" || view === "unassigned") return dayRange(safeDate);
  if (view === "month") {
    const selected = new Date(`${safeDate}T12:00:00`);
    return {
      startAt: new Date(
        selected.getFullYear(),
        selected.getMonth(),
        1,
      ).toISOString(),
      endAt: new Date(
        selected.getFullYear(),
        selected.getMonth() + 1,
        1,
      ).toISOString(),
    };
  }
  return weekRange(safeDate);
}

function appointmentState(
  item: AppointmentDetail,
  dispatch?: DispatchBoardItem,
  job?: JobListItem,
) {
  const assignment = dispatch ? activeDispatchAssignment(dispatch) : null;
  if (item.status === "cancelled") return "CANCELED";
  if (item.status === "completed" || job?.status === "completed")
    return "COMPLETED";
  if (job?.status === "cancelled") return "CANCELED";
  if (job?.status === "in_progress") return "IN PROGRESS";
  if (job?.status === "paused") return "PAUSED";
  if (assignment?.arrival_state === "arrived") return "ARRIVED";
  if (assignment?.arrival_state === "en_route") return "EN ROUTE";
  return item.status === "draft"
    ? "NEEDS SCHEDULING"
    : assignment
      ? "SCHEDULED"
      : "UNASSIGNED";
}

const primaryTechnicianName = (dispatch?: DispatchBoardItem) =>
  dispatch ? activeDispatchAssignment(dispatch)?.primary_employee_name : null;

const assignedTechnicianNames = (dispatch?: DispatchBoardItem) => {
  const assignment = dispatch ? activeDispatchAssignment(dispatch) : null;
  return [
    assignment?.primary_employee_name,
    ...(assignment?.crew_members ?? []).map((member) => member.display_name),
  ].filter((name): name is string => Boolean(name));
};

type CalendarLane = {
  id: string;
  label: string;
  readiness: BranchCalendarTechnician["readiness"] | "UNASSIGNED";
  readinessReasons: readonly string[];
};

const UNASSIGNED_LANE: CalendarLane = {
  id: "__unassigned",
  label: "Unassigned",
  readiness: "UNASSIGNED",
  readinessReasons: [],
};

function calendarLanes(
  roster: readonly BranchCalendarTechnician[],
): CalendarLane[] {
  const lanes = new Map<string, CalendarLane>();
  for (const technician of roster) {
    lanes.set(technician.employee_id, {
      id: technician.employee_id,
      label: technician.display_name,
      readiness: technician.readiness,
      readinessReasons: technician.readiness_reasons,
    });
  }
  return [UNASSIGNED_LANE, ...Array.from(lanes.values()).sort((a, b) => a.label.localeCompare(b.label))];
}

const appointmentLaneId = (item: AppointmentDetail, dispatchByAppointment: Map<string, DispatchBoardItem>) => {
  const dispatch = dispatchByAppointment.get(item.id);
  return (dispatch ? activeDispatchAssignment(dispatch)?.primary_employee_id : null) ?? UNASSIGNED_LANE.id;
};

const renderLaneId = (
  item: AppointmentDetail,
  dispatchByAppointment: Map<string, DispatchBoardItem>,
  laneIds: ReadonlySet<string>,
) => {
  const laneId = appointmentLaneId(item, dispatchByAppointment);
  return laneIds.has(laneId) ? laneId : UNASSIGNED_LANE.id;
};

function policyMinutes(policy: BranchSchedulingPolicy | undefined, day: Date) {
  const dateKey = localDateValue(day);
  const exception = (policy?.exceptions ?? []).find((item) => item.exception_date === dateKey);
  const dayOfWeek = (day.getDay() + 6) % 7;
  const intervals = (policy?.weekly_intervals ?? []).filter((item) => item.day_of_week === dayOfWeek);
  const normal = intervals.length
    ? { start: Math.min(...intervals.map((item) => item.start_minute)), end: Math.max(...intervals.map((item) => item.end_minute)) }
    : { start: START_HOUR * 60, end: END_HOUR * 60 };
  if (!exception) return { ...normal, closed: Boolean(policy && !intervals.length) };
  if (exception.is_closed) return { ...normal, closed: true };
  return {
    start: exception.start_minute ?? normal.start,
    end: exception.end_minute ?? normal.end,
    closed: false,
  };
}

function LIAAvailabilitySummary({
  date,
  policy,
  roster,
  items,
  dispatchByAppointment,
  onSelectTechnician,
}: {
  readonly date: string;
  readonly policy?: BranchSchedulingPolicy;
  readonly roster?: { technicians: readonly BranchCalendarTechnician[] };
  readonly items: readonly AppointmentDetail[];
  readonly dispatchByAppointment: Map<string, DispatchBoardItem>;
  readonly onSelectTechnician: (displayName: string) => void;
}) {
  const activeDateItems = items.filter(
    (item) => item.arrival_window_start_at &&
      zonedDateKey(new Date(item.arrival_window_start_at), policy?.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone) === date,
  );
  return (
    <div className="flex min-h-7 items-center gap-2 overflow-x-auto whitespace-nowrap py-1 text-xs" aria-label="LIA advisory capacity">
      {roster?.technicians.length ? roster.technicians.map((technician, index) => {
        const assigned = activeDateItems.filter((item) => {
          const dispatch = dispatchByAppointment.get(item.id);
          return dispatch
            ? activeDispatchAssignment(dispatch)?.primary_employee_id === technician.employee_id
            : false;
        });
        const remaining = technician.readiness === "AVAILABLE"
          ? Math.max(0, DEFAULT_DAILY_ASSIGNMENT_TARGET - assigned.length)
          : "—";
        return (
          <Fragment key={technician.employee_id}>
            {index > 0 && <span aria-hidden="true" className="text-content-muted">|</span>}
            <span className="inline-flex items-center gap-1">
            <button
              type="button"
              className="font-medium hover:text-action-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus"
              onClick={() => onSelectTechnician(technician.display_name)}
              title={technician.readiness === "AVAILABLE" ? "Show technician detail" : "Coverage incomplete; open technician detail"}
            >
              {technician.display_name} - {remaining}
            </button>
            </span>
          </Fragment>
        );
      }) : <span className="text-content-muted">coverage incomplete</span>}
    </div>
  );
}

function CalendarContextMenu({
  context,
  onAction,
  onClose,
}: {
  readonly context: CalendarContext;
  readonly onAction: (action: CalendarQuickAction) => void;
  readonly onClose: () => void;
}) {
  const menuRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const onPointerDown = (event: PointerEvent) => {
      if (!menuRef.current?.contains(event.target as Node)) onClose();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [onClose]);
  return (
    <div
      ref={menuRef}
      role="menu"
      aria-label="New calendar item"
      className="fixed z-40 grid w-44 gap-1 rounded-lg border border-stroke bg-surface p-1 shadow-lg"
      style={{ left: Math.min(context.clientX, window.innerWidth - 190), top: Math.min(context.clientY, window.innerHeight - 170) }}
    >
      <button
        type="button"
        aria-label="Close calendar menu"
        className="absolute right-1 top-1 rounded p-1 text-content-muted hover:bg-surface-muted hover:text-content focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus"
        onClick={onClose}
      >
        ×
      </button>
      <p className="px-2 py-1 text-[11px] text-content-muted">
        {context.technicianLabel} · {new Date(`${context.date}T00:00:00`).toLocaleDateString()} · {new Date(2026, 0, 1, 0, context.startMinute).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}
      </p>
      {(["job", "estimate", "appointment"] as const).map((action) => (
        <button
          type="button"
          role="menuitem"
          key={action}
          className="rounded px-2 py-2 text-left text-sm hover:bg-surface-muted focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus"
          onClick={() => onAction(action)}
        >
          {action === "job" ? "New Job" : action === "estimate" ? "New Estimate" : "New Appointment"}
        </button>
      ))}
    </div>
  );
}

export function SchedulingRoute({
  initialPerspective = "schedule",
}: {
  readonly initialPerspective?: Perspective;
} = {}) {
  const { activeCompany } = useAuth();
  const storedPreferences = useMemo(
    () => readSchedulingPreferences(activeCompany?.id),
    [activeCompany?.id],
  );
  const canReadScheduling = useHasPermission("COMPANY_SCHEDULING_READ");
  const canReadDispatch = useHasPermission("COMPANY_DISPATCH_READ");
  const canRead = canReadScheduling || (initialPerspective === "dispatch" && canReadDispatch);
  const canManage = useHasPermission("COMPANY_SCHEDULING_MANAGE");
  const canDispatch = useHasPermission("COMPANY_DISPATCH_READ");
  const canDispatchManage = useHasPermission("COMPANY_DISPATCH_MANAGE");
  const canReadJobs = useHasPermission("COMPANY_JOB_READ");
  const canManageJobs = useHasPermission("COMPANY_JOB_MANAGE");
  const canReadCustomers = useHasPermission("COMPANY_CUSTOMER_READ");
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const [date, setDate] = useState(() =>
    /^\d{4}-\d{2}-\d{2}$/.test(searchParams.get("date") ?? "")
      ? searchParams.get("date")!
      : localDateValue(new Date()),
  );
  const perspective: Perspective = searchParams.get("perspective") === "dispatch"
    ? "dispatch"
    : initialPerspective;
  const [view, setView] = useState<View>(() =>
    views.includes(searchParams.get("view") as View)
      ? (searchParams.get("view") as View)
      : storedPreferences.view && views.includes(storedPreferences.view)
        ? storedPreferences.view
        : "day",
  );
  const [branchId, setBranchId] = useState(
    () => searchParams.get("branch") ?? storedPreferences.branchId ?? activeCompany?.default_branch_id ?? activeCompany?.branches[0]?.id ?? "",
  );
  const [status, setStatus] = useState<AppointmentStatus | "">(() =>
    statuses.includes(searchParams.get("status") as AppointmentStatus)
      ? (searchParams.get("status") as AppointmentStatus)
      : storedPreferences.status ?? "",
  );
  const [technician, setTechnician] = useState(
    () => searchParams.get("technician") ?? storedPreferences.technician ?? "",
  );
  const [selectedTechnicianIds, setSelectedTechnicianIds] = useState<string[] | null>(
    () => storedPreferences.selectedTechnicianIds ?? null,
  );
  const [serviceCategory, setServiceCategory] = useState(
    () => searchParams.get("category") ?? storedPreferences.serviceCategory ?? "",
  );
  const search = searchParams.get("search") ?? "";
  const [queueJobStatus, setQueueJobStatus] = useState<JobStatus | "">(() =>
    (operationalJobStatuses as readonly JobStatus[]).includes(
      searchParams.get("jobStatus") as JobStatus,
    )
      ? (searchParams.get("jobStatus") as JobStatus)
      : "",
  );
  const [queuePriority, setQueuePriority] = useState<JobPriority | "">(() =>
    ["low", "normal", "high", "urgent", "emergency"].includes(
      searchParams.get("priority") ?? "",
    )
      ? (searchParams.get("priority") as JobPriority)
      : "",
  );
  const [queueAssignment, setQueueAssignment] = useState<QueueAssignmentFilter>(
    () =>
      ["needs_attention", "scheduled_unassigned", "assigned", "all"].includes(
        searchParams.get("queue") ?? "",
      )
        ? (searchParams.get("queue") as QueueAssignmentFilter)
        : "needs_attention",
  );
  const [queueSort, setQueueSort] = useState<QueueSort>(() =>
    ["oldest", "newest", "priority"].includes(searchParams.get("order") ?? "")
      ? (searchParams.get("order") as QueueSort)
      : "oldest",
  );
  const [selectedId, setSelectedId] = useState<string | null>(() =>
    searchParams.get("appointment"),
  );
  const [compactAppointmentCards, setCompactAppointmentCards] = useState(
    () => storedPreferences.compactAppointmentCards ?? true,
  );
  const [preferencesOpen, setPreferencesOpen] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const [booking, setBooking] = useState<CalendarContext | null>(null);
  const [calendarContext, setCalendarContext] = useState<CalendarContext | null>(null);
  const [pendingMove, setPendingMove] = useState<PendingCalendarMove | null>(null);
  const [dropError, setDropError] = useState<string | null>(null);
  const calendarPlacement = useCalendarPlacement();
  const range = calendarRange(date, view);
  const branchPolicy = useBranchSchedulingPolicy(branchId || undefined);
  const branchRoster = useBranchCalendarRoster(branchId || undefined, range.startAt, range.endAt);
  const queueAppointments = useAppointments(
    {
      ...CURRENT_CALENDAR_QUERY_RANGE,
      branchId: branchId || undefined,
      status: status ? [status] : undefined,
      page: 1,
      pageSize: 200,
      includeUnscheduled: true,
    },
    Boolean(activeCompany) && canRead,
  );
  const appointments = useAppointments(
    {
      startAt: range.startAt,
      endAt: range.endAt,
      branchId: branchId || undefined,
      status: status ? [status] : undefined,
      page: 1,
      pageSize: 100,
    },
    Boolean(activeCompany) && canRead,
  );
  const dispatch = useDispatchBoard(
    range.startAt,
    range.endAt,
    branchId || undefined,
    Boolean(activeCompany) && canDispatch,
  );
  const queueDispatch = useDispatchBoard(
    CURRENT_CALENDAR_QUERY_RANGE.startAt,
    CURRENT_CALENDAR_QUERY_RANGE.endAt,
    branchId || undefined,
    Boolean(activeCompany) && canDispatch,
  );
  const jobs = useJobs(
    {
      branchId: branchId || undefined,
      status: operationalJobStatuses,
      page: 1,
      pageSize: 100,
      sortField: "priority",
      sortDirection: "desc",
    },
    Boolean(activeCompany) && canReadJobs,
  );
  const queueJobs = useJobs(
    {
      branchId: branchId || undefined,
      status: operationalJobStatuses,
      page: 1,
      pageSize: 200,
      sortField: "priority",
      sortDirection: "desc",
    },
    Boolean(activeCompany) && canReadJobs,
  );
  const dispatchByAppointment = useMemo(
    () =>
      new Map(
        (dispatch.data?.items ?? []).map((item) => [item.appointment_id, item]),
      ),
    [dispatch.data?.items],
  );
  const jobsById = useMemo(
    () => new Map((jobs.data?.items ?? []).map((job) => [job.id, job])),
    [jobs.data?.items],
  );
  const queueDispatchByAppointment = useMemo(
    () =>
      new Map(
        (queueDispatch.data?.items ?? []).map((item) => [item.appointment_id, item]),
      ),
    [queueDispatch.data?.items],
  );
  const queueJobsById = useMemo(
    () => new Map((queueJobs.data?.items ?? []).map((job) => [job.id, job])),
    [queueJobs.data?.items],
  );
  const serviceCategories = useMemo(
    () =>
      Array.from(
        new Set(
          (jobs.data?.items ?? [])
            .map((job) => job.job_type_code)
            .filter((value): value is string => Boolean(value)),
        ),
      ).sort(),
    [jobs.data?.items],
  );
  const visible = useMemo(
    () =>
      sortAppointments(
        (appointments.data?.items ?? []).filter((item) => {
          const dispatchItem = dispatchByAppointment.get(item.id);
          const job = dispatchItem?.job_id
            ? jobsById.get(dispatchItem.job_id)
            : undefined;
          const haystack =
            `${item.appointment_number} ${job?.job_number ?? ""} ${job?.customer_display_name ?? ""} ${job?.service_location_label ?? ""}`.toLowerCase();
          const assignedNames = assignedTechnicianNames(dispatchItem);
          const matchesTechnician =
            !technician ||
            (technician === "__unassigned"
              ? !assignedNames.length
              : assignedNames.includes(technician));
          return (
            matchesTechnician &&
            (!serviceCategory || job?.job_type_code === serviceCategory) &&
            (!search.trim() || haystack.includes(search.trim().toLowerCase()))
          );
        }),
      ),
    [
      appointments.data?.items,
      dispatchByAppointment,
      jobsById,
      search,
      serviceCategory,
      technician,
    ],
  );
  const lanes = useMemo(
    () => calendarLanes(branchRoster.data?.technicians ?? []),
    [branchRoster.data?.technicians],
  );
  const allLaneIds = useMemo(() => new Set(lanes.map((lane) => lane.id)), [lanes]);
  const effectiveSelectedTechnicianIds = useMemo(
    () => new Set(
      selectedTechnicianIds === null
        ? lanes.map((lane) => lane.id)
        : selectedTechnicianIds,
    ),
    [lanes, selectedTechnicianIds],
  );
  const selectedLanes = useMemo(
    () => lanes.filter((lane) => effectiveSelectedTechnicianIds.has(lane.id)),
    [effectiveSelectedTechnicianIds, lanes],
  );
  const calendarVisible = useMemo(
    () => visible.filter((item) => effectiveSelectedTechnicianIds.has(renderLaneId(item, dispatchByAppointment, allLaneIds))),
    [allLaneIds, dispatchByAppointment, effectiveSelectedTechnicianIds, visible],
  );
  const issues = useMemo(
    () =>
      canDispatch && canReadJobs
        ? calendarIssues(visible, dispatchByAppointment, jobsById)
        : [],
    [canDispatch, canReadJobs, dispatchByAppointment, jobsById, visible],
  );
  const currentSelection = selectedId
    ? (appointments.data?.items.find((item) => item.id === selectedId) ?? null)
    : null;
  const selectedDispatch = currentSelection
    ? dispatchByAppointment.get(currentSelection.id)
    : undefined;
  const routeState = useMemo(() => {
    const params = new URLSearchParams({ date, view, perspective });
    if (branchId) params.set("branch", branchId);
    if (status) params.set("status", status);
    if (technician) params.set("technician", technician);
    if (serviceCategory) params.set("category", serviceCategory);
    if (search.trim()) params.set("search", search.trim());
    if (queueJobStatus) params.set("jobStatus", queueJobStatus);
    if (queuePriority) params.set("priority", queuePriority);
    if (queueAssignment !== "needs_attention")
      params.set("queue", queueAssignment);
    if (queueSort !== "oldest") params.set("order", queueSort);
    if (selectedId) params.set("appointment", selectedId);
    return params;
  }, [
    branchId,
    date,
    perspective,
    queueAssignment,
    queueJobStatus,
    queuePriority,
    queueSort,
    search,
    selectedId,
    serviceCategory,
    status,
    technician,
    view,
  ]);
  const returnTo = `${schedulingPath()}?${routeState.toString()}`;
  useEffect(() => {
    if (searchParams.toString() !== routeState.toString()) {
      setSearchParams(routeState, { replace: true });
    }
  }, [routeState, searchParams, setSearchParams]);

  useEffect(() => {
    try {
      window.localStorage.setItem(
        schedulingPreferencesKey(activeCompany?.id),
        JSON.stringify({
          view,
          branchId,
          status,
          technician,
          selectedTechnicianIds: selectedTechnicianIds ?? undefined,
          serviceCategory,
          compactAppointmentCards,
        } satisfies SchedulingPreferences),
      );
    } catch {
      // Browser storage is optional and must never block Dispatch.
    }
  }, [
    activeCompany?.id,
    branchId,
    compactAppointmentCards,
    serviceCategory,
    selectedTechnicianIds,
    status,
    technician,
    view,
  ]);

  const setTechnicianSelection = (ids: string[]) => {
    setTechnician("");
    setSelectedTechnicianIds(ids);
  };

  const selectAppointment = (appointment: AppointmentDetail) =>
    setSelectedId(appointment.id);

  const openCalendarContext = (context: CalendarContext) => {
    setCalendarContext(context);
    setSelectedId(null);
  };

  const chooseCalendarAction = (action: CalendarQuickAction) => {
    if (!calendarContext) return;
    const context = calendarContext;
    setCalendarContext(null);
    if (action === "estimate") {
      const params = new URLSearchParams({
        branchId: branchId || "",
        dispatchDate: context.date,
        dispatchMinute: String(context.startMinute),
        technicianId: context.employeeId,
        technicianName: context.technicianLabel,
        returnTo,
      });
      navigate(`/estimates?${params.toString()}`);
      return;
    }
    setBooking(context);
  };

  const refreshCalendar = async () => {
    setRefreshing(true);
    setRefreshError(null);
    try {
      await Promise.all([
        appointments.refetch(),
        branchRoster.refetch(),
        queueAppointments.refetch(),
        canDispatch ? dispatch.refetch() : Promise.resolve(),
        canDispatch ? queueDispatch.refetch() : Promise.resolve(),
        canReadJobs ? jobs.refetch() : Promise.resolve(),
        canReadJobs ? queueJobs.refetch() : Promise.resolve(),
      ]);
    } catch {
      setRefreshError("Calendar refresh failed. The prior authoritative view remains visible.");
    } finally {
      setRefreshing(false);
    }
  };

  const moveAppointment = async (
    appointment: AppointmentDetail,
    employeeId: string,
    startMinute: number,
    targetDate: string,
  ) => {
    setDropError(null);
    if (appointment.capacity_state === "legacy_unreconciled") {
      setDropError("Imported Appointment has no reconciled capacity reservation and cannot be moved.");
      return;
    }
    const currentStart = appointment.arrival_window_start_at
      ? new Date(appointment.arrival_window_start_at)
      : null;
    const currentEnd = appointment.arrival_window_end_at
      ? new Date(appointment.arrival_window_end_at)
      : null;
    if (!currentStart || !currentEnd) {
      setDropError("Appointment has no authoritative arrival window.");
      return;
    }
    const startAt = new Date(`${targetDate}T00:00:00`);
    startAt.setMinutes(startMinute);
    const endAt = new Date(startAt.getTime() + (currentEnd.getTime() - currentStart.getTime()));
    try {
      if (employeeId === UNASSIGNED_LANE.id) {
        setDropError("Use the accessible Release assignment control to move work back to Unassigned.");
        return;
      }
      const dispatchItem = dispatchByAppointment.get(appointment.id);
      const assignment = dispatchItem ? activeDispatchAssignment(dispatchItem) : null;
      const placed = await calendarPlacement.mutateAsync({
        appointmentId: appointment.id,
        input: {
          request_id: crypto.randomUUID(),
          expected_appointment_version: appointment.concurrency_version,
          expected_assignment_version: assignment?.version ?? null,
          employee_id: employeeId,
          arrival_window_start_at: startAt.toISOString(),
          arrival_window_end_at: endAt.toISOString(),
          expected_duration_minutes: appointment.expected_duration_minutes ?? 60,
          capacity_units: appointment.capacity_units ?? "1.00",
          reason: "Calendar drag/drop",
        },
      });
      setSelectedId(placed.appointment.id);
      setPendingMove(null);
    } catch (error) {
      setDropError(schedulingMutationRecovery(error, "appointment move").message);
    }
  };

  const requestMove = (
    appointment: AppointmentDetail,
    employeeId: string,
    technicianLabel: string,
    startMinute: number,
    targetDate: string,
  ) => {
    setPendingMove({ appointment, employeeId, technicianLabel, startMinute, date: targetDate });
  };

  if (!activeCompany)
    return (
      <Alert variant="danger" title="Company scope unavailable">
        Select an accessible Company before opening Scheduling.
      </Alert>
    );
  if (!canRead)
    return (
      <Alert variant="danger">You are not authorized to view Scheduling.</Alert>
    );
  const move = (amount: number) => {
    if (view === "month") {
      const selectedDate = new Date(`${date}T12:00:00`);
      selectedDate.setMonth(selectedDate.getMonth() + amount);
      setDate(localDateValue(selectedDate));
      return;
    }
    setDate(
      moveDate(date, amount * (["week", "work_week"].includes(view) ? 7 : 1)),
    );
  };

  return (
    <div className="min-w-0 space-y-3 pb-12">
      {booking && (
        <BookCustomerWorkPanel
          onClose={() => setBooking(null)}
          returnTo={returnTo}
          initialStartAt={new Date(`${booking.date}T00:00:00`)}
          initialStartMinute={booking.startMinute}
          dispatchTechnicianLabel={booking.technicianLabel}
        />
      )}
      {calendarContext && (
        <CalendarContextMenu
          context={calendarContext}
          onAction={chooseCalendarAction}
          onClose={() => setCalendarContext(null)}
        />
      )}
      {pendingMove && (
        <ConfirmationDialog
          title="Update this appointment?"
          description="Scheduling will revalidate time, technician readiness, capacity, equipment, conflicts, and the current appointment version before saving."
          confirmLabel="Confirm calendar change"
          pending={calendarPlacement.isPending}
          onCancel={() => setPendingMove(null)}
          onConfirm={() => void moveAppointment(pendingMove.appointment, pendingMove.employeeId, pendingMove.startMinute, pendingMove.date)}
        >
          <p><strong>{pendingMove.appointment.appointment_number}</strong></p>
          <p>{new Date(`${pendingMove.date}T00:00:00`).toLocaleDateString()} at {new Date(2026, 0, 1, 0, pendingMove.startMinute).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })} · {pendingMove.technicianLabel}</p>
          <p>No change is saved until you confirm.</p>
        </ConfirmationDialog>
      )}
      {dropError && <Alert variant="danger" title="Calendar move not saved">{dropError} The board has refreshed authoritative state.</Alert>}
      <div className="relative border-b border-stroke pb-2" aria-label="Calendar toolbar">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1">
              <Button variant="outline" aria-label={`Previous ${view}`} onClick={() => move(-1)}>
                <ChevronLeft size={18} />
              </Button>
              <Button variant="outline" onClick={() => setDate(localDateValue(new Date()))}>Today</Button>
              <Button variant="outline" aria-label={`Next ${view}`} onClick={() => move(1)}>
                <ChevronRight size={18} />
              </Button>
              <Input className="w-[9.5rem]" aria-label="Service date" type="date" value={date} onChange={(event) => setDate(event.target.value)} />
            </div>
            <div className="flex items-center gap-1">
              {canManage && canManageJobs && canReadCustomers && (
                <Button aria-label="Book customer work" onClick={() => setBooking({ date, startMinute: 8 * 60, employeeId: UNASSIGNED_LANE.id, technicianLabel: "Unassigned", clientX: 0, clientY: 0 })}>Book Job</Button>
              )}
              <Button variant="outline" aria-label="Refresh calendar" title="Refresh calendar" loading={refreshing} onClick={() => void refreshCalendar()}>
                <RefreshCw size={16} />
              </Button>
              <Button variant="outline" aria-label="Calendar preferences" title="Calendar preferences" aria-expanded={preferencesOpen} onClick={() => setPreferencesOpen((open) => !open)}>
                <Settings size={16} />
              </Button>
            </div>
          </div>
          {preferencesOpen && (
            <div className="absolute right-0 top-full z-20 mt-2 grid w-[min(30rem,calc(100vw-2rem))] gap-3 rounded-xl border border-stroke bg-surface p-4 shadow-lg" aria-label="Calendar preferences">
              <label className="text-sm font-medium">
                Calendar view
                <Select className="mt-1" aria-label="Calendar view" value={view} onChange={(event) => setView(event.target.value as View)}>
                  <option value="day">Day</option>
                  <option value="week">Week</option>
                  <option value="work_week">Work Week</option>
                  <option value="month">Month</option>
                  <option value="unassigned">Needs Scheduling</option>
                </Select>
              </label>
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="text-sm font-medium">
                  Branch
                  <Select className="mt-1" aria-label="Branch" value={branchId} onChange={(event) => setBranchId(event.target.value)}>
                    <option value="">All accessible Branches</option>
                    {activeCompany.branches.map((branch) => <option key={branch.id} value={branch.id}>{branch.name}</option>)}
                  </Select>
                </label>
                <label className="text-sm font-medium">
                  Status
                  <Select className="mt-1" aria-label="Appointment status" value={status} onChange={(event) => setStatus(event.target.value as AppointmentStatus | "")}>
                    <option value="">All statuses</option>
                    {statuses.map((value) => <option key={value} value={value}>{label(value)}</option>)}
                  </Select>
                </label>
                <label className="text-sm font-medium">
                  Service category
                  <Select className="mt-1" aria-label="Service category" value={serviceCategory} onChange={(event) => setServiceCategory(event.target.value)}>
                    <option value="">All categories</option>
                    {serviceCategories.map((value) => <option key={value} value={value}>{label(value)}</option>)}
                  </Select>
                </label>
              </div>
              <fieldset className="grid gap-2 text-sm">
                <legend className="font-medium">Technicians</legend>
                <label className="inline-flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={selectedLanes.length === lanes.length}
                    onChange={(event) => setTechnicianSelection(event.target.checked ? lanes.map((lane) => lane.id) : [])}
                  />
                  Select All
                </label>
                <div className="grid gap-2 sm:grid-cols-2">
                  {lanes.map((lane) => (
                    <label className="inline-flex items-center gap-2" key={lane.id}>
                      <input
                        type="checkbox"
                        checked={effectiveSelectedTechnicianIds.has(lane.id)}
                        onChange={(event) => {
                          const next = new Set(effectiveSelectedTechnicianIds);
                          if (event.target.checked) next.add(lane.id); else next.delete(lane.id);
                          setTechnicianSelection(Array.from(next));
                        }}
                      />
                      {lane.label}
                    </label>
                  ))}
                </div>
              </fieldset>
              <div className="flex flex-wrap gap-4 text-sm">
                <label className="inline-flex items-center gap-2"><input type="checkbox" checked={compactAppointmentCards} onChange={(event) => setCompactAppointmentCards(event.target.checked)} />Compact cards</label>
              </div>
            </div>
          )}
        </div>
        <LIAAvailabilitySummary
          date={date}
          policy={branchPolicy.data}
          roster={branchRoster.data}
          items={visible}
          dispatchByAppointment={dispatchByAppointment}
          onSelectTechnician={setTechnician}
        />
        {refreshError && <Alert variant="warning">{refreshError}</Alert>}
      {(appointments.isLoading || dispatch.isLoading) && (
        <Card className="p-8">
          <Spinner label="Loading calendar" />
        </Card>
      )}
      {(appointments.isError || (canDispatch && dispatch.isError)) && (
        <Alert
          variant="danger"
          title="Schedule unavailable"
          action={
            <Button
              variant="outline"
              onClick={() => {
                void appointments.refetch();
                if (canDispatch) void dispatch.refetch();
              }}
            >
              Retry schedule
            </Button>
          }
        >
          {
            getOperatorApiError(
              appointments.error ?? dispatch.error,
              "Schedule",
            ).message
          }
        </Alert>
      )}
      {canReadJobs && jobs.isError && (
        <Alert
          variant="warning"
          title="Customer and Job context is temporarily unavailable"
          action={
            <Button variant="outline" onClick={() => void jobs.refetch()}>
              Retry Job context
            </Button>
          }
        >
          Appointment times remain authoritative and usable. Customer, Location,
          Job status, and related navigation may be incomplete until this
          projection refreshes.
        </Alert>
      )}
      {branchPolicy.isLoading && (
        <Card className="p-8"><Spinner label="Checking Branch scheduling readiness" /></Card>
      )}
      {branchPolicy.isError && (
        <Alert variant="danger" title="Branch scheduling readiness unavailable">
          The operating calendar cannot be trusted until the selected Branch policy can be read.
        </Alert>
      )}
      {branchPolicy.data?.readiness === "SCHEDULING_SETUP_REQUIRED" && (
        <Alert
          variant="warning"
          title="SCHEDULING SETUP REQUIRED"
          action={<Link className="font-semibold text-action-primary underline" to="/administration">Administration → Branch Scheduling Setup</Link>}
        >
          This Branch is not configured for live scheduling. A normal empty-day calendar is intentionally unavailable.
        </Alert>
      )}
      {branchPolicy.data?.readiness === "SCHEDULING_READY" && branchRoster.isError && (
        <Alert variant="danger" title="Technician roster unavailable">
          Appointment evidence remains intact, but the office calendar cannot represent available technician lanes safely.
        </Alert>
      )}
      {!appointments.isLoading &&
        !appointments.isError &&
        branchPolicy.data?.readiness === "SCHEDULING_READY" &&
        !branchRoster.isError &&
        (view === "unassigned" ? (
          <NeedsSchedulingQueue
            jobs={queueJobs.data?.items ?? []}
            appointments={queueAppointments.data?.items ?? []}
            dispatchByAppointment={queueDispatchByAppointment}
            jobsById={queueJobsById}
            branches={activeCompany.branches}
            search={search}
            serviceCategory={serviceCategory}
            jobStatus={queueJobStatus}
            priority={queuePriority}
            assignmentFilter={queueAssignment}
            sort={queueSort}
            returnTo={returnTo}
            onJobStatusChange={setQueueJobStatus}
            onPriorityChange={setQueuePriority}
            onAssignmentFilterChange={setQueueAssignment}
            onSortChange={setQueueSort}
            onSelect={selectAppointment}
          />
        ) : view === "day" ? (
          <DayCalendar
            date={date}
            items={calendarVisible}
            lanes={selectedLanes}
            policy={branchPolicy.data}
            dispatchByAppointment={dispatchByAppointment}
            jobsById={jobsById}
            onSelect={selectAppointment}
            canManage={canManage && canDispatchManage}
            onMove={requestMove}
            onEmpty={openCalendarContext}
            compactAppointmentCards={compactAppointmentCards}
          />
        ) : view === "month" ? (
          <MonthCalendar
            date={date}
            items={visible}
            dispatchByAppointment={dispatchByAppointment}
            jobsById={jobsById}
            onSelect={selectAppointment}
            onOpenDay={(day) => {
              setDate(localDateValue(day));
              setView("day");
            }}
          />
        ) : (
          <WeekCalendar
            date={date}
            workWeek={view === "work_week"}
            items={calendarVisible}
            lanes={selectedLanes}
            policy={branchPolicy.data}
            dispatchByAppointment={dispatchByAppointment}
            jobsById={jobsById}
            onSelect={selectAppointment}
            canManage={canManage && canDispatchManage}
            onMove={requestMove}
            onEmpty={openCalendarContext}
            compactAppointmentCards={compactAppointmentCards}
          />
        ))}
      {issues.length > 0 && (
        <Alert
          variant="warning"
          title={`${issues.length} calendar condition${issues.length === 1 ? "" : "s"} require review`}
        >
          <ul className="list-disc space-y-1 pl-5">
            {issues.slice(0, 8).map((issue) => <li key={issue.key}>{issue.message}</li>)}
          </ul>
          {issues.length > 8 && <p className="mt-2">{issues.length - 8} additional conditions remain in the current filtered scope.</p>}
        </Alert>
      )}
      {appointments.data && appointments.data.total_count > appointments.data.items.length && (
        <Alert variant="warning" title="Calendar result is partial">
          Showing {appointments.data.items.length} of {appointments.data.total_count} appointments in this range. Narrow the Branch, status, technician, or date scope before making an operational decision.
        </Alert>
      )}
      {currentSelection && (
        <section className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_24rem]">
          <AppointmentPanel
            key={`${currentSelection.id}:${currentSelection.concurrency_version}:${currentSelection.status}:${currentSelection.capacity_state}:${currentSelection.arrival_window_start_at}:${currentSelection.arrival_window_end_at}:${currentSelection.expected_duration_minutes}`}
            appointment={currentSelection}
            dispatchItem={selectedDispatch}
            job={
              selectedDispatch?.job_id
                ? jobsById.get(selectedDispatch.job_id)
                : undefined
            }
            canManage={canManage}
            canAssignTechnician={canDispatchManage}
            returnTo={returnTo}
            onClose={() => setSelectedId(null)}
          />
        </section>
      )}
      {selectedDispatch && canDispatchManage && (
        <DispatchAssignmentPanel
          item={selectedDispatch}
          onPlaceUnassigned={
            currentSelection?.arrival_window_start_at &&
            currentSelection.arrival_window_end_at
              ? (employeeId, reason, overrideReason) =>
                  calendarPlacement.mutateAsync({
                    appointmentId: currentSelection.id,
                    input: {
                      request_id: crypto.randomUUID(),
                      expected_appointment_version:
                        currentSelection.concurrency_version,
                      expected_assignment_version: null,
                      employee_id: employeeId,
                      arrival_window_start_at:
                        currentSelection.arrival_window_start_at!,
                      arrival_window_end_at:
                        currentSelection.arrival_window_end_at!,
                      expected_duration_minutes:
                        currentSelection.expected_duration_minutes ?? 60,
                      capacity_units: currentSelection.capacity_units ?? "1.00",
                      reason,
                      override_reason_code: overrideReason ?? null,
                    },
                  })
              : undefined
          }
          onClose={() => setSelectedId(null)}
        />
      )}
      {selectedDispatch && canDispatch && (
        <DispatchRecommendationPanel item={selectedDispatch} />
      )}
    </div>
  );
}

function DayCalendar({
  date,
  items,
  lanes,
  policy,
  dispatchByAppointment,
  jobsById,
  onSelect,
  canManage,
  onMove,
  onEmpty,
  compactAppointmentCards,
}: {
  readonly date: string;
  readonly items: readonly AppointmentDetail[];
  readonly lanes: readonly CalendarLane[];
  readonly policy: BranchSchedulingPolicy;
  readonly dispatchByAppointment: Map<string, DispatchBoardItem>;
  readonly jobsById: Map<string, JobListItem>;
  readonly onSelect: (item: AppointmentDetail) => void;
  readonly canManage: boolean;
  readonly onMove: (item: AppointmentDetail, employeeId: string, technicianLabel: string, startMinute: number, date: string) => void;
  readonly onEmpty: (context: CalendarContext) => void;
  readonly compactAppointmentCards: boolean;
}) {
  const selectedDay = new Date(`${date}T12:00:00`);
  const operating = policyMinutes(policy, selectedDay);
  const startMinuteOfDay = START_HOUR * 60;
  const visibleMinutes = MINUTES_VISIBLE;
  const laneCount = Math.max(1, lanes.length);
  const laneIds = new Set(lanes.map((lane) => lane.id));
  const calendarViewportRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (calendarViewportRef.current) calendarViewportRef.current.scrollTop = operating.start;
  }, [date, operating.start]);
  const now = new Date();
  const currentMinute =
    zonedDateKey(now, policy.timezone) === date
      ? zonedMinute(now, policy.timezone) - startMinuteOfDay
      : null;
  return (
    <>
      {operating.closed && (
        <Alert variant="warning" title="Branch closed by scheduling exception">
          Existing Appointment evidence remains visible, but this date has no configured open capacity.
        </Alert>
      )}
      <section aria-label="Day agenda" className="space-y-2 md:hidden">
        {!items.length && <Card className="p-5"><h2 className="font-semibold">No scheduled appointments</h2><p className="mt-1 text-sm text-content-muted">The Branch is scheduling-ready. Available technician lanes remain visible on desktop.</p></Card>}
        {items.map((item) => {
          const dispatch = dispatchByAppointment.get(item.id);
          const job = dispatch?.job_id
            ? jobsById.get(dispatch.job_id)
            : undefined;
          return (
            <button
              type="button"
              onClick={() => onSelect(item)}
              className="w-full rounded-xl border border-stroke bg-surface p-4 text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus"
              key={item.id}
            >
              <span className="flex items-center justify-between gap-3">
                <strong>{branchTime(item.arrival_window_start_at, policy.timezone)}</strong>
                <Badge>{appointmentState(item, dispatch, job)}</Badge>
              </span>
              <span className="mt-2 block font-semibold">
                {job?.job_number ?? item.appointment_number}
              </span>
              <span className="block truncate text-sm">
                {job?.customer_display_name ?? "Customer context unavailable"}
              </span>
              <span className="block truncate text-xs text-content-muted">
                {job?.service_location_label ?? "Location context unavailable"}{" "}
                · {primaryTechnicianName(dispatch) ?? "Unassigned"}
              </span>
              {isCapacityUnreconciled(item) && (
                <Badge variant="warning">IMPORTED / NOT YET CAPACITY-RECONCILED</Badge>
              )}
            </button>
          );
        })}
      </section>
      <section
        aria-label="Day calendar"
        className="hidden h-[calc(100vh-14rem)] min-h-[32rem] min-w-0 flex-col overflow-hidden rounded-xl border border-stroke bg-surface md:flex"
      >
        <div className="shrink-0 border-b border-stroke bg-surface-subtle px-3 py-2 text-sm font-semibold">
          {selectedDay.toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" })}
        </div>
        <div ref={calendarViewportRef} className="relative min-h-0 flex-1 overflow-auto">
          <div className="relative" style={{ minWidth: lanes.length > 3 ? `${Math.max(760, lanes.length * 12 * 16 + 80)}px` : undefined, height: `${visibleMinutes}px` }}>
            {!operating.closed && operating.start > 0 && <div className="pointer-events-none absolute inset-x-0 top-0 z-0 bg-slate-100/80" style={{ height: `${operating.start}px` }} aria-hidden="true" />}
            {!operating.closed && operating.end < visibleMinutes && <div className="pointer-events-none absolute inset-x-0 bottom-0 z-0 bg-slate-100/80" style={{ height: `${visibleMinutes - operating.end}px` }} aria-hidden="true" />}
            {operating.closed && <div className="pointer-events-none absolute inset-0 z-0 bg-slate-100/80" aria-hidden="true" />}
            {canManage && lanes.map((lane, laneIndex) => (
              <div
                key={`drop-${lane.id}`}
                aria-label={`Drop Appointment on ${lane.label}`}
                className="absolute inset-y-0 z-[1]"
                style={{
                  left: `calc(5rem + ${laneIndex} * ((100% - 5rem) / ${laneCount}))`,
                  width: `calc((100% - 5rem) / ${laneCount})`,
                }}
                onDragOver={(event) => event.preventDefault()}
                onClick={(event) => {
                  const rect = event.currentTarget.getBoundingClientRect();
                  const startMinute = quarterHourDropMinute(startMinuteOfDay, visibleMinutes, event.clientY - rect.top);
                  onEmpty({ date, startMinute, employeeId: lane.id, technicianLabel: lane.label, clientX: event.clientX, clientY: event.clientY });
                }}
                onDrop={(event) => {
                  event.preventDefault();
                  const appointment = items.find((item) => item.id === event.dataTransfer.getData("text/appointment-id"));
                  if (!appointment) return;
                  const rect = event.currentTarget.getBoundingClientRect();
                  const quarterHour = quarterHourDropMinute(
                    startMinuteOfDay,
                    visibleMinutes,
                    event.clientY - rect.top,
                  );
                  onMove(appointment, lane.id, lane.label, quarterHour, date);
                }}
              />
            ))}
            {Array.from({ length: visibleMinutes / 15 + 1 }, (_, index) => {
              const offset = index * 15;
              const minute = (startMinuteOfDay + offset) % 60;
              const isHour = minute === 0;
              return (
              <div
                className={`absolute inset-x-0 border-t ${isHour ? "border-stroke" : "border-stroke/40"}`}
                style={{ top: `${offset}px` }}
                key={index}
              >
                <span className={`sticky left-0 z-[3] inline-flex w-20 -translate-y-1/2 items-center bg-surface pr-2 text-content-muted ${isHour ? "text-xs" : "text-[10px]"}`}>
                  {isHour
                    ? new Date(2026, 0, 1, 0, startMinuteOfDay + offset).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
                    : `:${String(minute).padStart(2, "0")}`}
                </span>
              </div>
              );
            })}
            {currentMinute !== null &&
              currentMinute >= 0 &&
              currentMinute <= visibleMinutes && (
                <div
                  aria-label="Current time"
                  className="pointer-events-none absolute right-0 z-10 border-t-2 border-status-danger"
                  style={{ left: "5rem", top: `${currentMinute}px` }}
                >
                  <span className="absolute -left-20 -translate-y-1/2 bg-status-danger px-1 text-[10px] font-semibold text-content-inverse">
                    Now
                  </span>
                </div>
              )}
            {items.map((item) => {
              const dispatch = dispatchByAppointment.get(item.id);
              const lane = Math.max(0, lanes.findIndex((candidate) => candidate.id === renderLaneId(item, dispatchByAppointment, laneIds)));
              const start = item.arrival_window_start_at
                ? new Date(item.arrival_window_start_at)
                : null;
              const startMinutes = start
                ? zonedMinute(start, policy.timezone) - startMinuteOfDay
                : 0;
              const duration = Math.max(
                45,
                item.expected_duration_minutes ??
                  (item.arrival_window_start_at && item.arrival_window_end_at
                    ? (new Date(item.arrival_window_end_at).getTime() -
                        new Date(item.arrival_window_start_at).getTime()) /
                      60000
                    : 60),
              );
              const job = dispatch?.job_id
                ? jobsById.get(dispatch.job_id)
                : undefined;
              return (
                <button
                  type="button"
                  aria-label={`${item.appointment_number}, ${branchTime(item.arrival_window_start_at, policy.timezone)}, ${primaryTechnicianName(dispatch) ?? "unassigned"}, ${appointmentState(item, dispatch, job)}`}
                  onClick={() => onSelect(item)}
                  draggable={canManage && !isCapacityUnreconciled(item)}
                  onDragStart={(event) => {
                    event.dataTransfer.setData("text/appointment-id", item.id);
                    event.dataTransfer.effectAllowed = "move";
                  }}
                  key={item.id}
                  className={`${compactAppointmentCards ? "p-1.5" : "p-2"} absolute z-[2] overflow-hidden rounded-lg border-2 text-left shadow-sm hover:brightness-95 focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus`}
                  style={{
                    top: `${Math.max(0, startMinutes)}px`,
                    height: `${Math.max(24, Math.min(duration, visibleMinutes - Math.max(0, startMinutes)))}px`,
                    left: `calc(5rem + ${lane} * ((100% - 5rem) / ${laneCount}) + .25rem)`,
                    width: `calc((100% - 5rem) / ${laneCount} - .5rem)`,
                    borderColor: technicianColor(lanes[lane]?.id ?? "unassigned"),
                    backgroundColor: `${technicianColor(lanes[lane]?.id ?? "unassigned")}18`,
                  }}
                >
                  <strong className="block truncate text-sm">
                    {job?.job_number ?? item.appointment_number}
                  </strong>
                  <span className="block truncate text-xs">
                    {job?.customer_display_name ??
                      "Customer context unavailable"}
                  </span>
                  <span className="block truncate text-xs text-content-muted">
                    {job?.service_location_label ?? "Service address unavailable"}
                  </span>
                  <span className="block truncate text-xs text-content-muted">
                    {primaryTechnicianName(dispatch) ?? "Unassigned"} · {job?.job_type_code ?? "Service"}
                  </span>
                  <span className="block truncate text-[10px] text-content-muted">
                    {branchTime(item.arrival_window_start_at, policy.timezone)} · {appointmentState(item, dispatch, job)}
                  </span>
                  {isCapacityUnreconciled(item) && (
                    <span className="block truncate text-[10px] font-semibold text-status-warning">
                      IMPORTED / CAPACITY NOT RECONCILED
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </div>
      </section>
    </>
  );
}

function MonthCalendar({
  date,
  items,
  dispatchByAppointment,
  jobsById,
  onSelect,
  onOpenDay,
}: {
  readonly date: string;
  readonly items: readonly AppointmentDetail[];
  readonly dispatchByAppointment: Map<string, DispatchBoardItem>;
  readonly jobsById: Map<string, JobListItem>;
  readonly onSelect: (item: AppointmentDetail) => void;
  readonly onOpenDay: (day: Date) => void;
}) {
  const [expandedDays, setExpandedDays] = useState<Set<string>>(
    () => new Set(),
  );
  const selected = new Date(`${date}T12:00:00`);
  const first = new Date(selected.getFullYear(), selected.getMonth(), 1);
  const gridStart = new Date(first);
  gridStart.setDate(first.getDate() - first.getDay());
  const days = Array.from({ length: 42 }, (_, index) => {
    const day = new Date(gridStart);
    day.setDate(gridStart.getDate() + index);
    return day;
  });
  return (
    <section
      aria-label="Month calendar"
      className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-7"
    >
      {days.map((day) => {
        const dayKey = localDateValue(day);
        const rows = items.filter(
          (item) =>
            item.arrival_window_start_at &&
            new Date(item.arrival_window_start_at).toDateString() ===
              day.toDateString(),
        );
        const expanded = expandedDays.has(dayKey);
        const displayedRows = expanded
          ? rows
          : rows.slice(0, MONTH_VISIBLE_APPOINTMENTS);
        return (
          <Card
            className={`min-h-36 p-2 ${day.getMonth() === selected.getMonth() ? "" : "opacity-50"}`}
            key={dayKey}
          >
            <div className="flex items-center justify-between gap-2">
              <button
                type="button"
                className="min-h-9 text-left text-sm font-semibold hover:text-action-primary"
                onClick={() => onOpenDay(day)}
                aria-label={`Open ${day.toLocaleDateString()} day schedule`}
              >
                {day.toLocaleDateString([], {
                  weekday: "short",
                  day: "numeric",
                })}
              </button>
              <span
                className="text-xs text-content-muted"
                aria-label={`${rows.length} appointments`}
              >
                {rows.length}
              </span>
            </div>
            <div className="mt-2 space-y-1">
              {displayedRows.map((item) => {
                const dispatch = dispatchByAppointment.get(item.id);
                const job = dispatch?.job_id
                  ? jobsById.get(dispatch.job_id)
                  : undefined;
                return (
                  <button
                    type="button"
                    className="block w-full rounded border border-stroke p-1.5 text-left text-xs hover:border-action-primary"
                    onClick={() => onSelect(item)}
                    key={item.id}
                    aria-label={`${item.appointment_number}, ${time(item.arrival_window_start_at)}, ${appointmentState(item, dispatch, job)}`}
                  >
                    <strong className="block truncate">
                      {time(item.arrival_window_start_at)} ·{" "}
                      {job?.job_number ?? item.appointment_number}
                    </strong>
                    <span className="block truncate">
                      {job?.customer_display_name ?? "Customer unavailable"}
                    </span>
                    <span className="block truncate text-content-muted">
                      {primaryTechnicianName(dispatch) ?? "Unassigned"} ·{" "}
                      {appointmentState(item, dispatch, job)}
                    </span>
                  </button>
                );
              })}
              {rows.length > MONTH_VISIBLE_APPOINTMENTS && (
                <button
                  type="button"
                  className="min-h-9 w-full rounded border border-dashed border-stroke px-2 text-left text-xs font-semibold text-action-primary hover:border-action-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus"
                  onClick={() =>
                    setExpandedDays((current) => {
                      const next = new Set(current);
                      if (next.has(dayKey)) next.delete(dayKey);
                      else next.add(dayKey);
                      return next;
                    })
                  }
                  aria-expanded={expanded}
                  aria-label={`${expanded ? "Collapse" : "Show"} all ${rows.length} appointments for ${day.toLocaleDateString()}`}
                >
                  {expanded
                    ? "Show fewer"
                    : `+${rows.length - MONTH_VISIBLE_APPOINTMENTS} more`}
                </button>
              )}
              {!rows.length && (
                <p className="text-xs text-content-muted">No appointments</p>
              )}
            </div>
          </Card>
        );
      })}
    </section>
  );
}

function WeekCalendar({
  date,
  workWeek,
  items,
  lanes,
  policy,
  dispatchByAppointment,
  jobsById,
  onSelect,
  canManage,
  onMove,
  onEmpty,
  compactAppointmentCards,
}: {
  readonly date: string;
  readonly workWeek: boolean;
  readonly items: readonly AppointmentDetail[];
  readonly lanes: readonly CalendarLane[];
  readonly policy: BranchSchedulingPolicy;
  readonly dispatchByAppointment: Map<string, DispatchBoardItem>;
  readonly jobsById: Map<string, JobListItem>;
  readonly onSelect: (item: AppointmentDetail) => void;
  readonly canManage: boolean;
  readonly onMove: (item: AppointmentDetail, employeeId: string, technicianLabel: string, startMinute: number, date: string) => void;
  readonly onEmpty: (context: CalendarContext) => void;
  readonly compactAppointmentCards: boolean;
}) {
  const days = Array.from({ length: workWeek ? 5 : 7 }, (_, index) => {
    const selected = new Date(`${date}T12:00:00`);
    const day = new Date(selected);
    day.setDate(selected.getDate() - selected.getDay() + index + (workWeek ? 1 : 0));
    return day;
  });
  const laneCount = Math.max(1, lanes.length);
  const laneIds = new Set(lanes.map((lane) => lane.id));
  const dayWidth = lanes.length > 3 ? Math.max(320, lanes.length * 96) : 320;
  const timeGutter = 4 * 16;
  const calendarWidth = timeGutter + days.length * dayWidth;
  const viewportRef = useRef<HTMLDivElement>(null);
  const openingMinute = days
    .map((day) => policyMinutes(policy, day))
    .find((value) => !value.closed)?.start ?? 8 * 60;
  const horizontalScrollRef = useRef<HTMLDivElement>(null);
  const [horizontalScrollLeft, setHorizontalScrollLeft] = useState(0);
  useEffect(() => {
    if (viewportRef.current) viewportRef.current.scrollTop = openingMinute;
  }, [date, openingMinute]);
  return (
    <section aria-label={workWeek ? "Work Week calendar" : "Week calendar"} className="flex h-[calc(100vh-14rem)] min-h-[32rem] min-w-0 flex-col overflow-hidden rounded-xl border border-stroke bg-surface">
      <div className="grid shrink-0 overflow-hidden border-b border-stroke bg-surface-subtle" style={{ gridTemplateColumns: `${timeGutter}px repeat(${days.length}, ${dayWidth}px)` }}>
        <div aria-hidden="true" />
        {days.map((day) => (
          <h2 className="px-3 py-2 text-sm font-semibold transition-transform" style={{ transform: `translateX(-${horizontalScrollLeft}px)` }} key={localDateValue(day)}>
            {day.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" })}
          </h2>
        ))}
      </div>
      <div ref={viewportRef} className="relative min-h-0 flex-1 overflow-x-hidden overflow-y-auto">
        <div className="relative" style={{ width: `${calendarWidth}px`, minWidth: `${calendarWidth}px`, height: `${MINUTES_VISIBLE}px` }}>
          {days.map((day, dayIndex) => {
            const operating = policyMinutes(policy, day);
            const left = timeGutter + dayIndex * dayWidth;
            return (
              <div key={localDateValue(day)} className="pointer-events-none absolute z-0 bg-slate-100/80" aria-hidden="true" style={{ left, width: dayWidth, top: operating.closed ? 0 : operating.end, height: operating.closed ? MINUTES_VISIBLE : Math.max(0, MINUTES_VISIBLE - operating.end) }} />
            );
          })}
          {canManage && days.flatMap((day, dayIndex) => lanes.map((lane, laneIndex) => {
            const dayKey = localDateValue(day);
            const laneWidth = dayWidth / laneCount;
            return (
              <div
                key={`drop-${dayKey}-${lane.id}`}
                aria-label={`Drop Appointment on ${lane.label} ${day.toLocaleDateString()}`}
                className="absolute z-[1]"
                style={{ left: timeGutter + dayIndex * dayWidth + laneIndex * laneWidth, top: 0, width: laneWidth, height: MINUTES_VISIBLE }}
                onDragOver={(event) => event.preventDefault()}
                onClick={(event) => {
                  const rect = event.currentTarget.getBoundingClientRect();
                  const startMinute = quarterHourDropMinute(START_HOUR * 60, MINUTES_VISIBLE, event.clientY - rect.top);
                  onEmpty({ date: dayKey, startMinute, employeeId: lane.id, technicianLabel: lane.label, clientX: event.clientX, clientY: event.clientY });
                }}
                onDrop={(event) => {
                  event.preventDefault();
                  const appointment = items.find((item) => item.id === event.dataTransfer.getData("text/appointment-id"));
                  if (!appointment) return;
                  const rect = event.currentTarget.getBoundingClientRect();
                  const startMinute = quarterHourDropMinute(START_HOUR * 60, MINUTES_VISIBLE, event.clientY - rect.top);
                  onMove(appointment, lane.id, lane.label, startMinute, dayKey);
                }}
              />
            );
          }))}
          {days.map((day, dayIndex) => {
            const operating = policyMinutes(policy, day);
            const left = timeGutter + dayIndex * dayWidth;
            return !operating.closed && operating.start > 0 ? (
              <div key={`before-${localDateValue(day)}`} className="pointer-events-none absolute z-0 bg-slate-100/80" aria-hidden="true" style={{ left, width: dayWidth, top: 0, height: operating.start }} />
            ) : null;
          })}
          {Array.from({ length: MINUTES_VISIBLE / 15 + 1 }, (_, index) => {
            const offset = index * 15;
            const minute = offset % 60;
            const isHour = minute === 0;
            return (
              <div className={`absolute border-t ${isHour ? "border-stroke" : "border-stroke/40"}`} style={{ left: timeGutter, right: 0, top: offset }} key={index}>
                <span className={`sticky left-0 z-[3] inline-flex w-16 -translate-y-1/2 justify-end bg-surface pr-1 text-content-muted ${isHour ? "text-xs" : "text-[10px]"}`}>
                  {isHour ? new Date(2026, 0, 1, 0, offset).toLocaleTimeString([], { hour: "numeric" }) : `:${String(minute).padStart(2, "0")}`}
                </span>
              </div>
            );
          })}
          {days.map((day, dayIndex) => {
            const dayKey = localDateValue(day);
            const currentMinute = zonedDateKey(new Date(), policy.timezone) === dayKey ? zonedMinute(new Date(), policy.timezone) : null;
            return currentMinute !== null ? <div aria-label="Current time" className="pointer-events-none absolute z-10 border-t-2 border-status-danger" style={{ left: timeGutter + dayIndex * dayWidth, width: dayWidth, top: currentMinute }} key={`now-${dayKey}`} /> : null;
          })}
          {items.map((item) => {
            if (!item.arrival_window_start_at) return null;
            const dispatch = dispatchByAppointment.get(item.id);
            const job = dispatch?.job_id ? jobsById.get(dispatch.job_id) : undefined;
            const dayIndex = days.findIndex((day) => zonedDateKey(new Date(item.arrival_window_start_at!), policy.timezone) === localDateValue(day));
            if (dayIndex < 0) return null;
            const lane = Math.max(0, lanes.findIndex((candidate) => candidate.id === renderLaneId(item, dispatchByAppointment, laneIds)));
            const startMinutes = zonedMinute(new Date(item.arrival_window_start_at), policy.timezone) - START_HOUR * 60;
            const duration = Math.max(45, item.expected_duration_minutes ?? 60);
            const laneWidth = dayWidth / laneCount;
            const left = timeGutter + dayIndex * dayWidth + lane * laneWidth + 4;
            return (
              <button type="button" key={item.id} onClick={() => onSelect(item)} aria-label={`${item.appointment_number}, ${branchTime(item.arrival_window_start_at, policy.timezone)}, ${primaryTechnicianName(dispatch) ?? "Unassigned"}`} draggable={canManage && !isCapacityUnreconciled(item)} onDragStart={(event) => { event.dataTransfer.setData("text/appointment-id", item.id); event.dataTransfer.effectAllowed = "move"; }} className={`${compactAppointmentCards ? "p-1.5" : "p-2"} absolute z-[2] overflow-hidden rounded-lg border-2 text-left text-xs hover:brightness-95`} style={{ top: Math.max(0, startMinutes), left, width: Math.max(32, laneWidth - 8), height: Math.max(24, Math.min(duration, MINUTES_VISIBLE - Math.max(0, startMinutes))), borderColor: technicianColor(lanes[lane]?.id ?? "unassigned"), backgroundColor: `${technicianColor(lanes[lane]?.id ?? "unassigned")}18` }}>
                <strong className="block truncate">{branchTime(item.arrival_window_start_at, policy.timezone)} · {job?.job_number ?? item.appointment_number}</strong>
                <span className="block truncate">{job?.customer_display_name ?? "Customer unavailable"}</span>
                <span className="block truncate text-content-muted">{job?.service_location_label ?? "Service address unavailable"} · {primaryTechnicianName(dispatch) ?? "Unassigned"} · {job?.job_type_code ?? "Service"}</span>
                {isCapacityUnreconciled(item) && <Badge variant="warning">Capacity not reconciled</Badge>}
              </button>
            );
          })}
      </div>
    </div>
      <div
        ref={horizontalScrollRef}
        aria-label="Week calendar horizontal scroll"
        className="shrink-0 overflow-x-auto overflow-y-hidden border-t border-stroke bg-surface-subtle"
        onScroll={(event) => {
          setHorizontalScrollLeft(event.currentTarget.scrollLeft);
        }}
      >
        <div aria-hidden="true" className="h-3" style={{ width: `${calendarWidth}px` }} />
      </div>
    </section>
  );
}

function AppointmentPanel({
  appointment,
  dispatchItem,
  job,
  canManage,
  canAssignTechnician,
  returnTo,
  onClose,
}: {
  readonly appointment: AppointmentDetail;
  readonly dispatchItem?: DispatchBoardItem;
  readonly job?: JobListItem;
  readonly canManage: boolean;
  readonly canAssignTechnician: boolean;
  readonly returnTo: string;
  readonly onClose: () => void;
}) {
  const mutation = useRescheduleAppointment();
  const mutationError = mutation.error
    ? schedulingMutationRecovery(mutation.error, "appointment move")
    : null;
  const [start, setStart] = useState(() =>
    toLocalInput(appointment.arrival_window_start_at),
  );
  const [end, setEnd] = useState(() =>
    toLocalInput(appointment.arrival_window_end_at),
  );
  const [duration, setDuration] = useState(
    appointment.expected_duration_minutes ?? 60,
  );
  const [confirmMove, setConfirmMove] = useState(false);
  const [overrideReason, setOverrideReason] = useState<SchedulingOverrideReason | "">("");
  const overrideConstraints = schedulingOverrideConstraints(mutation.error);
  const canReschedule = ["scheduled", "confirmed"].includes(appointment.status);
  const capacityReconciled = !isCapacityUnreconciled(appointment);
  const validWindow = Boolean(start && end && new Date(end) > new Date(start));
  const requestMove = (event: FormEvent) => {
    event.preventDefault();
    if (validWindow) setConfirmMove(true);
  };
  const submit = () => {
    const startAt = new Date(start);
    const endAt = new Date(end);
    mutation.mutate(
      {
        appointmentId: appointment.id,
        input: {
          expected_version: appointment.concurrency_version,
          arrival_window_start_at: startAt.toISOString(),
          arrival_window_end_at: endAt.toISOString(),
          expected_duration_minutes: duration,
          capacity_units: appointment.capacity_units ?? "1.00",
          reason_code: "operational_adjustment",
          override_reason_code: overrideReason || null,
        },
      },
      {
        onSuccess: () => setConfirmMove(false),
        onError: () => setConfirmMove(false),
      },
    );
  };
  return (
    <Card className="p-4">
      <div className="flex justify-between gap-3">
        <div>
          <p className="text-sm text-action-primary">
            {appointment.appointment_number}
          </p>
          <h2 className="text-lg font-semibold">
            {job?.job_number ?? "Appointment details"}
          </h2>
        </div>
        <Button variant="ghost" onClick={onClose}>
          Close
        </Button>
      </div>
      <dl className="mt-4 grid gap-3 text-sm">
        <div>
          <dt className="text-content-muted">Customer</dt>
          <dd>
            {job?.customer_display_name ?? "Customer context unavailable"}
          </dd>
        </div>
        <div>
          <dt className="text-content-muted">Service Location</dt>
          <dd>
            {job?.service_location_label ?? "Location context unavailable"}
          </dd>
        </div>
        <div>
          <dt className="text-content-muted">Technician</dt>
          <dd>{primaryTechnicianName(dispatchItem) ?? "Unassigned"}</dd>
          {canAssignTechnician && dispatchItem && (
            <dd className="text-xs text-content-muted">
              Change the technician through the governed Dispatch assignment controls below.
            </dd>
          )}
        </div>
        <div>
          <dt className="text-content-muted">Operational state</dt>
          <dd>{appointmentState(appointment, dispatchItem, job)}</dd>
        </div>
      </dl>
      <div className="mt-4 flex flex-wrap gap-2">
        <Link
          className="inline-flex min-h-11 items-center rounded-lg border border-stroke px-3"
          to={withSchedulingReturn(
            appointmentDetailPath(appointment.id),
            returnTo,
          )}
        >
          Open Appointment
        </Link>
        {job && (
          <Link
            className="inline-flex min-h-11 items-center rounded-lg border border-stroke px-3"
            to={withSchedulingReturn(jobDetailPath(job.id), returnTo)}
          >
            Open Job
          </Link>
        )}
        <Link
          className="inline-flex min-h-11 items-center rounded-lg border border-stroke px-3"
          to={withSchedulingReturn(
            customerDetailPath(appointment.customer_id),
            returnTo,
          )}
        >
          Open Customer
        </Link>
      </div>
      {canManage && !canReschedule && (
        <Alert className="mt-5" variant="warning" title="Appointment cannot be moved">
          This Appointment is {appointment.status.replaceAll("_", " ")}. Only scheduled or confirmed Appointments can be rescheduled; its history remains available from Appointment detail.
        </Alert>
      )}
      {canManage && canReschedule && !capacityReconciled && (
        <Alert className="mt-5" variant="warning" title="IMPORTED / NOT YET CAPACITY-RECONCILED">
          This source-backed Appointment remains visible, but Scheduling cannot safely move it until OM2C&apos;s canonical capacity reconciliation supplies reservation authority. No capacity is assumed or fabricated.
        </Alert>
      )}
      {canManage && canReschedule && capacityReconciled && (
        <form
          className="mt-5 space-y-3 border-t border-stroke pt-4"
          onSubmit={requestMove}
        >
          <h3 className="font-semibold">Move appointment</h3>
          <p className="text-xs text-content-muted">
            Uses the authoritative Scheduling conflict, capacity, Branch,
            version, audit, and Event contract.
          </p>
          <label className="block text-sm font-medium">
            New start
            <Input
              className="mt-1"
              required
              type="datetime-local"
              step={900}
              value={start}
              onChange={(event) => setStart(event.target.value)}
            />
          </label>
          <label className="block text-sm font-medium">
            New arrival-window end
            <Input
              className="mt-1"
              required
              type="datetime-local"
              step={900}
              min={start || undefined}
              value={end}
              onChange={(event) => setEnd(event.target.value)}
            />
          </label>
          {!validWindow && (
            <p className="text-sm text-status-danger">
              Arrival window must end after it starts.
            </p>
          )}
          <label className="block text-sm font-medium">
            Duration in minutes
            <Input
              className="mt-1"
              required
              type="number"
              min={15}
              step={15}
              value={duration}
              onChange={(event) => setDuration(Number(event.target.value))}
            />
          </label>
          {mutationError && (
            <Alert variant={overrideConstraints.length ? "warning" : "danger"} title={mutationError.title}>
              <strong>{mutationError.state.replaceAll("_", " ")}</strong> —{" "}
              {mutationError.message}
            </Alert>
          )}
          {overrideConstraints.length > 0 && (
            <div className="space-y-2 rounded-lg border border-status-warning/40 bg-status-warning/10 p-3">
              <p className="font-semibold">Continue with governed override</p>
              <p className="text-sm">{overrideConstraints.map((item) => item.replaceAll("_", " ")).join(" · ")}. Select a reason, then review the time again.</p>
              <Select aria-label="Scheduling override reason" value={overrideReason} onChange={(event) => setOverrideReason(event.target.value as SchedulingOverrideReason)}>
                <option value="">Select override reason</option><option value="emergency_service">Emergency service</option><option value="customer_requested">Customer requested</option><option value="dispatcher_override">Dispatcher override</option><option value="owner_override">Owner override</option><option value="after_hours_call">After-hours call</option><option value="other">Other</option>
              </Select>
            </div>
          )}
          {mutation.isSuccess && (
            <Alert variant="success">
              Appointment moved. Calendar and Dispatch evidence are refreshing.
            </Alert>
          )}
          <Button
            type="submit"
            loading={mutation.isPending}
            disabled={!validWindow || duration < 15 || duration % 15 !== 0 || (overrideConstraints.length > 0 && !overrideReason)}
          >
            Review new time
          </Button>
        </form>
      )}
      {confirmMove && (
        <ConfirmationDialog
          title="Move this appointment?"
          description="Scheduling will revalidate Branch, capacity, conflicts, and the current appointment version before saving."
          confirmLabel="Confirm new time"
          pending={mutation.isPending}
          onCancel={() => setConfirmMove(false)}
          onConfirm={submit}
        >
          <p>
            <strong>{appointment.appointment_number}</strong>
          </p>
          <p>
            {new Date(start).toLocaleString()}–
            {new Date(end).toLocaleTimeString([], {
              hour: "numeric",
              minute: "2-digit",
            })}{" "}
            arrival window · {duration} minutes expected work
          </p>
          <p>No Dispatch Intelligence proposal is accepted automatically.</p>
        </ConfirmationDialog>
      )}
    </Card>
  );
}
