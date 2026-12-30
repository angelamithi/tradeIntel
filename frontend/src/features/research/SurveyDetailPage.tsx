import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { useNavigate, useParams } from "react-router";
import { toast } from "sonner";
import { ServerPhoto } from "@/components/Photo";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Textarea } from "@/components/ui/form";
import { PageHeader, QueryState, StatusBadge } from "@/components/ui/page";
import { formatDateTime } from "@/components/utils";
import { draftFromSurvey } from "@/offline/draft";
import { getStore } from "@/offline/store";
import { useCan, useMe, useScope, useTenant } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";
import { COMMITMENTS, FLAGS, FREQUENCIES, LEVELS, TAX, TERMS, money, quantity, willingness } from "./labels";

type Survey = Schemas["SurveyDetail"];

export default function SurveyDetailPage() {
  const id = useParams().id ?? "";
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("survey", id),
    queryFn: () => call(api.GET("/api/v1/surveys/{survey_id}", { params: { path: { survey_id: id } } })),
  });
  return <QueryState query={query}>{query.data && <Detail survey={query.data} />}</QueryState>;
}

function Detail({ survey: s }: { survey: Survey }) {
  const { timezone } = useTenant();
  const [photo, setPhoto] = useState<string>();
  return (
    <div className="max-w-3xl">
      <PageHeader
        title={s.customer_name}
        description={`${s.town}. Visited by ${s.marketer_name} on ${formatDateTime(s.visited_at, timezone)}.`}
        action={<StatusBadge status={s.status} />}
      />
      {s.rejection_reason && <p className="mb-5 rounded-md bg-red-tint px-4 py-3 text-red">Rejected: {s.rejection_reason}</p>}
      {s.flags.length > 0 && (
        <div className="mb-6 rounded-md bg-amber-tint px-4 py-3 text-amber">
          <p className="font-semibold">Worth checking</p>
          <ul>
            {s.flags.map((f) => (
              <li key={f}>{FLAGS[f] ?? f}</li>
            ))}
          </ul>
        </div>
      )}
      <Actions survey={s} />
      <div className="grid gap-8">
        {s.observations.map((o) => (
          <Observation key={o.id} o={o} />
        ))}
        {s.notes && (
          <section>
            <h2 className="mb-1 text-lg">Notes</h2>
            <p className="whitespace-pre-wrap">{s.notes}</p>
          </section>
        )}
        {s.photos.length > 0 && (
          <section>
            <h2 className="mb-2 text-lg">Photos</h2>
            <div className="grid grid-cols-3 gap-3 sm:grid-cols-6">
              {s.photos.map((p, n) => (
                <button
                  key={p.id}
                  type="button"
                  className="cursor-pointer"
                  aria-label={`Open photo ${n + 1}`}
                  onClick={() => setPhoto(p.id)}
                >
                  <ServerPhoto id={p.id} alt="" />
                </button>
              ))}
            </div>
          </section>
        )}
        <section>
          <h2 className="mb-2 text-lg">History</h2>
          <ol className="border-t">
            {s.history.map((h) => (
              <li key={`${h.created_at}${h.to_status}`} className="flex flex-wrap gap-x-6 border-b py-2.5">
                <time className="text-muted" dateTime={h.created_at}>
                  {formatDateTime(h.created_at, timezone)}
                </time>
                <span>
                  {h.to_status === "submitted" ? (h.revision > 1 ? "Corrected" : "Sent") : h.to_status === "approved" ? "Approved" : "Rejected"}
                  {h.actor_name && ` by ${h.actor_name}`}
                  {h.reason && `: ${h.reason}`}
                </span>
              </li>
            ))}
          </ol>
        </section>
      </div>
      <Dialog open={!!photo} onOpenChange={() => setPhoto(undefined)} title="Photo">
        {photo && <ServerPhoto id={photo} alt={`Photo from the visit to ${s.customer_name}`} full />}
      </Dialog>
    </div>
  );
}

function Actions({ survey: s }: { survey: Survey }) {
  const can = useCan();
  const me = useMe();
  const tenant = useTenant();
  const client = useQueryClient();
  const scope = useScope();
  const navigate = useNavigate();
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const params = { path: { survey_id: s.id } };
  const done = async (data: Survey, message: string) => {
    client.setQueryData(scope("survey", s.id), data);
    await client.invalidateQueries({ queryKey: scope("surveys") });
    await client.invalidateQueries({ queryKey: scope("prices") });
    toast.success(message);
    setRejecting(false);
  };
  const approve = useMutation({
    mutationFn: () => call(api.POST("/api/v1/surveys/{survey_id}/approve", { params, body: { revision: s.revision } })),
    onSuccess: (d) => done(d, "Survey approved"),
  });
  const reject = useMutation({
    mutationFn: () =>
      call(api.POST("/api/v1/surveys/{survey_id}/reject", { params, body: { revision: s.revision, reason } })),
    onSuccess: (d) => done(d, "Survey rejected"),
  });

  if (s.is_mine && s.status === "rejected" && can("survey:create")) {
    return (
      <Button
        className="mb-7"
        onClick={async () => {
          const owner = { userId: me.user.id, tenantId: tenant.id };
          const store = await getStore();
          // Continue a correction that was already started instead of overwriting it.
          if (!(await store.getDraft(owner, s.id))) await store.saveDraft(draftFromSurvey(owner, s));
          await navigate(`/field/surveys/${s.id}`);
        }}
      >
        Correct this survey
      </Button>
    );
  }
  if (s.is_mine || s.status !== "submitted" || !can("survey:approve")) return null;
  return (
    <div className="mb-7 grid gap-3">
      <div className="flex flex-wrap gap-3">
        <Button pending={approve.isPending} onClick={() => approve.mutate()}>
          Approve
        </Button>
        <Button variant="secondary" onClick={() => setRejecting(true)}>
          Reject
        </Button>
      </div>
      <FormError error={approve.error} />
      <Dialog open={rejecting} onOpenChange={setRejecting} title="Reject survey">
        <form
          className="grid gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            reject.mutate();
          }}
        >
          <Field label="What has to be corrected?" hint={`${s.marketer_name} sees this and can send a correction`}>
            <Textarea required minLength={5} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
          </Field>
          <FormError error={reject.error} />
          <Button type="submit" variant="danger" pending={reject.isPending}>
            Reject survey
          </Button>
        </form>
      </Dialog>
    </div>
  );
}

const Row = ({ label, children }: { label: string; children: ReactNode }) => (
  <div className="grid grid-cols-[10rem_1fr] gap-x-4 border-b py-2">
    <dt className="text-muted">{label}</dt>
    <dd className="break-words">{children}</dd>
  </div>
);

function Observation({ o }: { o: Schemas["ObservationOut"] }) {
  const price = (label: string, raw: string | null, normal: string | null) =>
    raw !== null && (
      <Row label={label}>
        {money(raw, o.currency)} per {o.unit_code}
        {normal !== null && (o.unit_code !== o.base_unit_code || o.currency !== o.base_currency) && (
          <span className="block text-muted">
            {money(normal, o.base_currency)} per {o.base_unit_code}
          </span>
        )}
      </Row>
    );
  return (
    <section>
      <h2 className="text-lg">{o.product}</h2>
      <p className="mb-2 text-muted">
        {o.category_name}, {(LEVELS[o.price_level] ?? "").toLowerCase()} price, {(TAX[o.tax_basis] ?? "").toLowerCase()}
      </p>
      <dl className="border-t">
        {price("They pay", o.buying_price, o.normal_buying_price)}
        {price("They sell at", o.selling_price, o.normal_selling_price)}
        {price("They would pay", o.target_price, o.normal_target_price)}
        {o.unit_code !== o.base_unit_code && (
          <Row label="Pack size">
            {quantity(o.units_per_pack)} {o.base_unit_code} in one {o.unit_code}
          </Row>
        )}
        {o.monthly_demand !== null && (
          <Row label="Need per month">
            {quantity(o.monthly_demand)} {o.unit_code}, estimated by the buyer
          </Row>
        )}
        {o.brand_text && <Row label="Brand">{o.brand_text}</Row>}
        {o.supplier_text && <Row label="Current supplier">{o.supplier_text}</Row>}
        {o.purchase_frequency && <Row label="Buys">{FREQUENCIES[o.purchase_frequency]}</Row>}
        {o.payment_terms && <Row label="Pays">{TERMS[o.payment_terms]}</Row>}
        {o.quality !== null && <Row label="Quality today">{o.quality} of 5</Row>}
        {o.willingness !== null && <Row label="Interest">{willingness(o.willingness)}</Row>}
        {o.commitment !== "none" && (
          <Row label="Commitment">
            {COMMITMENTS[o.commitment]}
            {o.commitment_note && `: ${o.commitment_note}`}
          </Row>
        )}
        {o.pain_points && <Row label="Problems today">{o.pain_points}</Row>}
      </dl>
    </section>
  );
}
