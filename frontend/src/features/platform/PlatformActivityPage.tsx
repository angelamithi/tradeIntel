import { Link } from "react-router";
import { LoadMore, PageHeader, QueryState } from "@/components/ui/page";
import { formatDateTime } from "@/components/utils";
import { describeAction, describeChanges } from "@/features/audit/describe";
import { useScope } from "@/security/session";
import { api, call } from "@/services/api";
import { usePaged } from "@/services/paged";

export default function PlatformActivityPage() {
  const scope = useScope();
  const query = usePaged(scope("platform", "audit"), (cursor) =>
    call(api.GET("/api/v1/platform/audit-events", { params: { query: { cursor } } })),
  );
  return (
    <>
      <PageHeader title="Platform activity" description="What platform administrators did." />
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="Nothing recorded yet.">
        <ol className="border-t">
          {query.rows.map((e) => (
            <li key={e.id} className="grid gap-x-6 gap-y-1 border-b py-3 md:grid-cols-[11rem_1fr]">
              <time dateTime={e.created_at} className="text-muted">
                {formatDateTime(e.created_at)}
              </time>
              <div>
                <p className="font-medium">{describeAction(e.action)}</p>
                <p className="text-muted">{e.actor_email}</p>
                {e.reason && <p>Reason: {e.reason}</p>}
                {describeChanges(e.changes).map((line) => (
                  <p key={line} className="text-sm text-muted">
                    {line}
                  </p>
                ))}
                {e.target_id && (
                  <Link to={`/platform/tenants/${e.target_id}`} className="text-teal underline underline-offset-3">
                    Open organisation
                  </Link>
                )}
              </div>
            </li>
          ))}
        </ol>
        <LoadMore query={query} />
      </QueryState>
    </>
  );
}
