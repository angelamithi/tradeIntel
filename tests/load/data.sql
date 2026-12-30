-- Invented data for load tests, as a superuser, after `make seed`. Never where real data is: it switches off checks.
--   psql -v tenants=1000 -f tests/load/data.sql
-- Each organisation gets 20 people, 20 products, 100 customers and 500 visits with 3 prices each. Savanna gets
-- 200,000 visits more, to have one that is much larger than the others.
\set ON_ERROR_STOP 1
BEGIN;
SET LOCAL session_replication_role = replica;
SELECT id AS model FROM tenants WHERE slug = 'savanna-supplies' \gset
CREATE TEMP TABLE t AS SELECT gen_random_uuid() AS id, n FROM generate_series(1, :tenants) n;
INSERT INTO tenants (id, slug, name, contact_email, status) SELECT id, 'load-' || n, 'Load ' || n, 'load' || n || '@load.example', 'active' FROM t;
INSERT INTO subscriptions (tenant_id, plan_code, seat_limit) SELECT id, 'growth', 25 FROM t;
INSERT INTO usage_counters (tenant_id, metric, value) SELECT id, 'active_members', 20 FROM t;
INSERT INTO retention_policies (tenant_id, contact_months, photo_months, location_days, rejected_photo_days)
  SELECT id, 24, 12, 90, 30 FROM t;
CREATE TEMP TABLE r AS SELECT gen_random_uuid() AS id, t.id AS tenant_id, o.name, o.system_key FROM t, roles o WHERE o.tenant_id = :'model' AND o.system_key IS NOT NULL;
INSERT INTO roles (id, tenant_id, name, system_key) SELECT * FROM (SELECT id, tenant_id, name, system_key FROM r) x;
CREATE TEMP TABLE p AS SELECT gen_random_uuid() AS uid, gen_random_uuid() AS mid, t.id AS tenant_id, t.n, k,
  (ARRAY['tenant_owner','accountant','research_supervisor','procurement_officer','warehouse_manager','sales_representative','sales_representative'])[k] AS role
  FROM t, generate_series(1, 20) k;
UPDATE p SET role = 'field_marketer' WHERE role IS NULL;
INSERT INTO users (id, email, full_name, password_hash, is_active, mfa_enabled) SELECT uid, 'p' || n || '-' || k || '@load.example', 'Load ' || n || ' ' || k, '!', true, true FROM p;
INSERT INTO memberships (id, tenant_id, user_id, status) SELECT mid, tenant_id, uid, 'active' FROM p;
INSERT INTO membership_roles (id, tenant_id, membership_id, role_id, scope_type)
  SELECT gen_random_uuid(), p.tenant_id, p.mid, r.id, 'tenant' FROM p JOIN r ON r.tenant_id = p.tenant_id AND r.system_key = p.role;
CREATE TEMP TABLE c AS SELECT gen_random_uuid() AS id, t.id AS tenant_id FROM t;
INSERT INTO categories (id, tenant_id, name) SELECT id, tenant_id, 'Cloths' FROM c;
CREATE TEMP TABLE v AS SELECT gen_random_uuid() AS id, gen_random_uuid() AS pid, c.id AS cid, c.tenant_id, k - 1 AS k FROM c, generate_series(1, 20) k;
INSERT INTO products (id, tenant_id, category_id, name) SELECT pid, tenant_id, cid, 'Product ' || k FROM v;
INSERT INTO variants (id, tenant_id, product_id, name, sku, base_unit_code) SELECT id, tenant_id, pid, 'Variant ' || k, 'L-' || k, 'piece' FROM v;
CREATE TEMP TABLE cu AS SELECT gen_random_uuid() AS id, p.tenant_id, p.uid, p.mid, 5 * (p.k - 1) + j - 1 AS k FROM p, generate_series(1, 5) j;
INSERT INTO customers (id, tenant_id, created_by, name, business_type, town, status) SELECT id, tenant_id, uid, 'Shop ' || k, 'retailer', 'Town ' || k % 10, 'active' FROM cu;
CREATE INDEX ON cu (tenant_id, k); CREATE INDEX ON v (tenant_id, k); ANALYZE cu; ANALYZE v;
CREATE TEMP TABLE s AS SELECT gen_random_uuid() AS id, cu.tenant_id, cu.id AS customer_id, cu.mid, j, cu.k, now() - random() * interval '360 days' AS at FROM cu, generate_series(1, 5) j;
INSERT INTO surveys (id, tenant_id, customer_id, membership_id, status, revision, content_hash, visited_at, source, schema_version)
  SELECT id, tenant_id, customer_id, mid, CASE WHEN j = 1 AND k < 20 THEN 'submitted' ELSE 'approved' END, 1, 'x', at, 'web', 1 FROM s;
INSERT INTO observations (id, tenant_id, survey_id, revision, category_id, variant_id, currency, tax_basis, price_level, unit_code, units_per_pack,
    base_unit_code, buying_price, base_currency, exchange_rate, normal_buying_price, monthly_demand, purchase_frequency, willingness, commitment)
  SELECT gen_random_uuid(), s.tenant_id, s.id, 1, v.cid, v.id, 'KES', 'included', 'retail', 'piece', 1, 'piece', x.p, 'KES', 1, x.p, (random() * 500)::int, 'monthly', 3, 'none'
  FROM s CROSS JOIN generate_series(0, 2) o JOIN v ON v.tenant_id = s.tenant_id AND v.k = (s.k + o * 7) % 20, LATERAL (SELECT (40 + random() * 30)::numeric(18, 4) AS p) x;
-- One large organisation
CREATE TEMP TABLE bv AS SELECT v.id, p.category_id AS cid, row_number() OVER () - 1 AS k, count(*) OVER () AS n FROM variants v JOIN products p ON p.tenant_id = v.tenant_id AND p.id = v.product_id WHERE v.tenant_id = :'model';
CREATE TEMP TABLE bc AS SELECT id, row_number() OVER () - 1 AS k, count(*) OVER () AS n FROM customers WHERE tenant_id = :'model';
CREATE TEMP TABLE bs AS SELECT gen_random_uuid() AS id, g, now() - random() * interval '360 days' AS at FROM generate_series(1, 200000) g;
INSERT INTO surveys (id, tenant_id, customer_id, membership_id, status, revision, content_hash, visited_at, source, schema_version)
  SELECT bs.id, :'model', bc.id, (SELECT m.id FROM memberships m JOIN users u ON u.id = m.user_id WHERE m.tenant_id = :'model' AND u.email LIKE 'marketer@%'), 'approved', 1, 'x', at, 'web', 1 FROM bs JOIN bc ON bc.k = bs.g % bc.n;
INSERT INTO observations (id, tenant_id, survey_id, revision, category_id, variant_id, currency, tax_basis, price_level, unit_code, units_per_pack,
    base_unit_code, buying_price, base_currency, exchange_rate, normal_buying_price, monthly_demand, purchase_frequency, willingness, commitment)
  SELECT gen_random_uuid(), :'model', bs.id, 1, bv.cid, bv.id, 'KES', 'included', 'retail', 'piece', 1, 'piece', x.p, 'KES', 1, x.p, (random() * 500)::int, 'monthly', 3, 'none'
  FROM bs CROSS JOIN generate_series(0, 2) o JOIN bv ON bv.k = (bs.g + o) % bv.n, LATERAL (SELECT (40 + random() * 30)::numeric(18, 4) AS p) x;
COMMIT;
ANALYZE;
SELECT (SELECT count(*) FROM tenants) AS tenants, (SELECT count(*) FROM users) AS users, (SELECT count(*) FROM observations) AS observations,
  pg_size_pretty(pg_database_size(current_database())) AS size;
