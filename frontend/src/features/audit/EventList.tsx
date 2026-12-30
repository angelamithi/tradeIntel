import { StatusBadge } from "@/components/ui/page";
import { formatDateTime } from "@/components/utils";
import { useTenant } from "@/security/session";
import type { Schemas } from "@/services/api";
import { describeAction, describeChanges } from "./describe";

type Event = Schemas["AuditEventOut"];

const actor = (e: Event) =>
  e.actor_type === "platform" ? "TradeIntel support" : (e.actor_email ?? (e.actor_type === "system" ? "System" : "Unknown person"));

export function EventList({ events }: { events: Event[] }) {
  const { timezone } = useTenant();
  return (
    <ol className="border-t">
      {events.map((e) => (
        <li key={e.id} className="grid gap-x-6 gap-y-1 border-b py-3 md:grid-cols-[11rem_1fr]">
          <time dateTime={e.created_at} className="text-muted">
            {formatDateTime(e.created_at, timezone)}
          </time>
          <div>
            <p className="font-medium">
              {describeAction(e.action)} {e.outcome !== "success" && <StatusBadge status={e.outcome} />}
            </p>
            <p className="break-words text-muted">{actor(e)}</p>
            {e.reason && <p>Reason: {e.reason}</p>}
            {describeChanges(e.changes).map((line) => (
              <p key={line} className="text-sm break-words text-muted">
                {line}
              </p>
            ))}
          </div>
        </li>
      ))}
    </ol>
  );
}
