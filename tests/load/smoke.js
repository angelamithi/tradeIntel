// A short look at the speed after each release, with the seeded people of staging. No claim about capacity.
import { check, sleep } from "k6";
import http from "k6/http";

const BASE = `${__ENV.BASE_URL}/api/v1`;
export const options = {
  vus: Number(__ENV.VUS || 10), duration: __ENV.DURATION || "30s",
  thresholds: { http_req_failed: ["rate<0.01"], checks: ["rate>0.99"], "http_req_duration{kind:api}": ["p(95)<300"] },
};

export function setup() {
  return ["supervisor", "marketer", "procurement", "warehouse", "sales"].flatMap((who) =>
    [["savanna", "Savanna"], ["lakeside", "Lakeside"]].map(([domain, name]) => {
      const r = http.post(`${BASE}/auth/login`, JSON.stringify({ email: `${who}@${domain}.example`, password: __ENV.TI_SEED_PASSWORD }), {
        headers: { "Content-Type": "application/json", "X-Client-Type": "native" },
      });
      if (r.status !== 200) throw new Error(`login ${who}@${domain}: ${r.status}`);
      return { token: r.json("tokens.access_token"), name };
    }),
  );
}

export default function (people) {
  const p = people[__VU % people.length];
  const params = { headers: { Authorization: `Bearer ${p.token}` }, tags: { kind: "api" } };
  const me = http.get(`${BASE}/auth/me`, params);
  check(me, { "right organisation": (r) => r.status === 200 && r.json("active_tenant.name").startsWith(p.name) });
  check(http.get(`${BASE}/dashboard`, params), { dashboard: (r) => r.status === 200 });
  sleep(1);
}
