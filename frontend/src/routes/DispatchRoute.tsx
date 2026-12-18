import { SchedulingRoute } from "./SchedulingRoute";

/**
 * Dispatch and Scheduling share one calendar workspace. Keeping this route as
 * a thin entry point preserves existing links while preventing the legacy
 * technician-by-day board from rendering as a second operational screen.
 */
export function DispatchRoute() {
  return <SchedulingRoute initialPerspective="dispatch" />;
}
