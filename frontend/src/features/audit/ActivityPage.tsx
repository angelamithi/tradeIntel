import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Field, Select } from "@/components/ui/form";
import { LoadMore, PageHeader, QueryState } from "@/components/ui/page";
import { useCan, useScope } from "@/security/session";
import { api, call } from "@/services/api";
import { errorMessage } from "@/services/errors";
import { usePaged } from "@/services/paged";
import { EventList } from "./EventList";

const AREAS = {
  "": "Everything",
  "access.": "Refused access",
  "survey.": "Surveys",
  "customer.": "Customers",supplier: "Suppliers and offers",
  "requisition.": "Requests for goods",
  "purchase_order.": "Orders",
  "supplier_payment.": "Payments to suppliers",
  "goods_receipt.": "Received goods",
  "shipment.": "Shipments",
  "landed_cost.": "Landed costs",
  "document.": "Files",
  "stock_adjustment.": "Stock corrections",
  "transfer.": "Transfers",
  "stocktake.": "Counts",
  "reservation.": "Reservations",
  "opportunity.": "Opportunities",
  "ai.": "Assistant",
  "membership.": "Members",
  "invitation.": "Invitations",
  "role.": "Roles",
  "branch.": "Branches",
  "tenant.": "Organisation",
  "audit.": "Exports",
};

export default function ActivityPage() {
  const scope = useScope();
  const can = useCan();
  const [area, setArea] = useState("");
  const query = usePaged(scope("audit", area), (cursor) =>
    call(api.GET("/api/v1/audit-events", { params: { query: { cursor, action: area || undefined } }, }),),
  );
  const download = useMutation({
    mutationFn: async () => {
      const csv = await call(
        api.GET("/api/v1/audit-events/export", {
          params: { query: { action: area || undefined } },
          parseAs: "text",
        }),
      );
      const url = URL.createObjectURL(new Blob([csv as unknown as string], { type: "text/csv" }));
      const link = Object.assign(document.createElement("a"), { href: url, download: "activity.csv", });
      link.click();
      URL.revokeObjectURL(url);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <>
      <PageHeader
        title="Activity"
        description="Every change and refused attempt in this organisation. Entries cannot be edited or deleted."
        action={
          can("audit:export") && (
            <Button variant="secondary" pending={download.isPending} onClick={() => download.mutate()}>
              Export as CSV
            </Button>
          )
        }
      />
      <div className="mb-5 max-w-60">
        <Field label="Show">
          <Select value={area} onChange={(e) => setArea(e.target.value)}>
            {Object.entries(AREAS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="Nothing recorded for this filter.">
        <EventList events={query.rows} />
        <LoadMore query={query} />
      </QueryState>
    </>
  );
}
