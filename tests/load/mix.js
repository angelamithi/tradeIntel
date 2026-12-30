// Many organisations at work. Each person opens a page, reads it for some seconds and opens the next one.
// Most of them are in the field; one action in ten writes something. Preparation: docs/runbooks/load-testing.md
import { check, sleep } from "k6";
import http from "k6/http";
import { Counter } from "k6/metrics";

const BASE = __ENV.BASE_URL || "http://localhost:8000";
const people = JSON.parse(open(__ENV.SESSIONS || "./sessions.json"));
const STEPS = (__ENV.STEPS || "100,250,500,1000").split(",").map(Number);
const HOLD = __ENV.HOLD || "60s";
const THINK = Number(__ENV.THINK || 10); // Seconds between two pages, on average
const leaks = new Counter("wrong_tenant");

const scenarios = {};
STEPS.forEach((n, i) => {
  scenarios[`people_${n}`] = {
    executor: "constant-vus", vus: n, duration: HOLD, startTime: `${i * (parseInt(HOLD) + 10)}s`, gracefulStop: "10s", tags: { people: String(n) },
  };
});
const thresholds = { wrong_tenant: ["count==0"] };
for (const n of STEPS) {
  thresholds[`http_req_duration{people:${n}}`] = ["p(95)<300"];
  thresholds[`http_req_failed{people:${n}}`] = ["rate<0.01"];
  thresholds[`http_reqs{people:${n}}`] = ["count>0"];
}
for (const page of ["me", "customers", "surveys", "products", "field-data", "dashboard", "opportunities", "sales", "submit"])
  thresholds[`http_req_duration{page:${page}}`] = ["p(95)<60000"]; // Only so that each is reported
export const options = { scenarios, thresholds, summaryTrendStats: ["med", "p(95)", "p(99)", "max"], discardResponseBodies: false };

const uuid = () => "xxxxxxxx-xxxx-4xxx-8xxx-xxxxxxxxxxxx".replace(/x/g, () => Math.floor(Math.random() * 16).toString(16));

export default function () {
  if (__ITER === 0) sleep(Math.random() * THINK); // People do not all arrive in the same second
  const p = people[(__VU * 7919 + __ITER) % people.length];
  const params = (page) => ({ headers: { Authorization: `Bearer ${p.token}`, "Content-Type": "application/json" }, tags: { page } });
  const get = (path, page) => http.get(`${BASE}/api/v1${path}`, params(page));

  const me = get("/auth/me", "me");
  if (me.status === 200 && me.json("active_tenant.id") !== p.tenant) leaks.add(1);
  check(me, { "right organisation": (r) => r.status === 200 && r.json("active_tenant.name") === p.name });
  const pages = {
    field_marketer: [["/field-data", "field-data"], ["/surveys", "surveys"], ["/customers?q=Shop%201", "customers"]],
    sales_representative: [["/customers", "customers"], ["/sales-orders", "sales"], ["/dashboard", "dashboard"]],
    research_supervisor: [["/surveys?status=submitted", "surveys"], ["/dashboard", "dashboard"], ["/customers", "customers"]],
    accountant: [["/invoices", "sales"], ["/dashboard", "dashboard"]],
    tenant_owner: [["/dashboard", "dashboard"], ["/opportunities", "opportunities"], ["/products", "products"]],
  }[p.role];
  const [path, page] = pages[Math.floor(Math.random() * pages.length)];
  check(get(path, page), { "page opens": (r) => r.status === 200 });

  if (p.role === "field_marketer" && Math.random() < 0.3) {
    const body = {
      id: uuid(), tenant_id: p.tenant, user_id: p.user, schema_version: 1, revision: 1, source: "native", visited_at: new Date().toISOString(),
      new_customer: { id: uuid(), name: `Load ${uuid()}`, business_type: "retailer", town: "Nairobi" },
      observations: [{ category_id: p.category, product_text: "Cloth", currency: "KES", tax_basis: "included", price_level: "retail", unit_code: "piece", base_unit_code: "piece", buying_price: "50" }],
    };
    const r = http.post(`${BASE}/api/v1/surveys/submit`, JSON.stringify(body), params("submit"));
    check(r, { "survey is stored": (x) => x.status === 200 || x.status === 201 });
  }
  sleep(THINK * (0.5 + Math.random()));
}
