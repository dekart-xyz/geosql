# ev-benchmark SQL (BigQuery)

Each output query is the base plus that output's part. Set the parameters in `p`: `area_id` is an Overture `division_area` id when the user limits the operator's stations to an area, else NULL. Tables are in `dekart-ev-public-data`; for other tables with the same columns, change the names.

## Base

```sql
WITH p AS (
  SELECT 'operator name' AS operator, DATE '2026-11-05' AS d0, DATE '2026-11-29' AS d1,
    CAST(NULL AS STRING) AS area_id
),
t AS (
  SELECT *, TIMESTAMP(d0, 'Europe/Berlin') AS t0, TIMESTAMP(DATE_ADD(d1, INTERVAL 1 DAY), 'Europe/Berlin') AS t1 FROM p
),
area AS (
  SELECT d.geometry FROM `dekart-ev-public-data.overture_eu.division_area` d, p WHERE d.id = p.area_id
),
st AS (
  SELECT s.station_id, s.name, s.city, s.source, s.geog, s.latitude AS lat, s.longitude AS lng,
    s.operator, s.owner_name, COALESCE(s.operator, s.owner_name, 'unknown') AS operator_label,
    s.charge_point_count, s.dc_charge_point_count, s.max_power_kw,
    IFNULL(LOWER(s.operator) LIKE CONCAT('%', LOWER(t.operator), '%'), FALSE)
      OR IFNULL(LOWER(s.owner_name) LIKE CONCAT('%', LOWER(t.operator), '%'), FALSE) AS is_op,
    CASE WHEN s.dc_charge_point_count = 0 THEN 'AC'
         WHEN s.max_power_kw >= 150 THEN 'DC 150 kW+' ELSE 'DC under 150 kW' END AS band,
    -- the area limits which operator stations are benchmarked; competitors may lie outside it
    t.area_id IS NULL OR IFNULL(ST_INTERSECTS(s.geog, a.geometry), FALSE) AS in_area
  FROM `dekart-ev-public-data.ev_charging_v1.stations` s CROSS JOIN t LEFT JOIN area a ON TRUE
  WHERE s.charge_point_count > 0
),
day AS (
  SELECT m.station_id, m.local_date, m.occupied_minutes AS occ, m.available_minutes AS free,
    m.out_of_service_minutes AS oos, m.estimated_kwh AS kwh, m.estimated_sessions AS sessions
  FROM `dekart-ev-public-data.ev_charging_v1.station_daily_metrics` m, t
  WHERE m.local_date BETWEEN t.d0 AND t.d1
),
dm AS (
  -- days without published kWh count neither as kWh nor as known time
  SELECT station_id, SUM(occ + free) AS live_min,
    SUM(IF(kwh IS NOT NULL, occ + free + oos, 0)) AS known_min,
    SUM(IF(kwh IS NOT NULL, occ, 0)) AS occ_min, SUM(IF(kwh IS NOT NULL, oos, 0)) AS oos_min,
    SUM(kwh) AS kwh, SUM(IF(kwh IS NOT NULL, sessions, 0)) AS sessions
  FROM day GROUP BY station_id
),
dc AS (
  -- DC stations count only their DC charge points, so AC energy at the same site is left out
  SELECT cp.station_id, SUM(cs.estimated_kwh) AS kwh, COUNT(*) AS sessions
  FROM `dekart-ev-public-data.ev_charging_v1.charging_sessions` cs
  JOIN `dekart-ev-public-data.ev_charging_v1.charge_points` cp USING (charge_point_id)
  JOIN day d ON d.station_id = cp.station_id AND d.local_date = DATE(cs.start_at, 'Europe/Berlin') AND d.kwh IS NOT NULL, t
  WHERE cp.is_dc AND cs.start_at >= t.t0 AND cs.start_at < t.t1
  GROUP BY cp.station_id
),
j AS (
  SELECT s.*, IFNULL(dm.live_min, 0) AS live_min, IFNULL(dm.known_min, 0) AS known_min,
    IFNULL(dm.occ_min, 0) AS occ_min, IFNULL(dm.oos_min, 0) AS oos_min,
    IF(s.band = 'AC', s.charge_point_count, s.dc_charge_point_count) AS chargers,
    IFNULL(dm.known_min, 0) / (1440 * s.charge_point_count) AS known_days,
    IF(s.band = 'AC', IFNULL(dm.kwh, 0), IFNULL(dc.kwh, 0)) AS kwh,
    IF(s.band = 'AC', IFNULL(dm.sessions, 0), IFNULL(dc.sessions, 0)) AS sessions
  FROM st s LEFT JOIN dm USING (station_id) LEFT JOIN dc USING (station_id)
),
dup AS (
  -- a never-live station is a copy when another source has a live station within 150 m
  SELECT DISTINCT a.station_id FROM j a JOIN j b
    ON a.source != b.source AND ST_DWITHIN(a.geog, b.geog, 150)
  WHERE a.live_min = 0 AND b.live_min > 0
),
k AS (
  SELECT j.*,
    SAFE_DIVIDE(kwh, known_days * chargers) AS kwh_charger_day,
    SAFE_DIVIDE(kwh, known_days) AS kwh_station_day,
    SAFE_DIVIDE(sessions, known_days * chargers) AS sessions_charger_day,
    -- a DC station occupied 30%+ of the time but selling little has a charger stuck in one status
    band != 'AC' AND SAFE_DIVIDE(occ_min, known_min) >= 0.3
      AND IFNULL(SAFE_DIVIDE(kwh, occ_min / 60), 0) < 15 AS stuck
  FROM j WHERE station_id NOT IN (SELECT station_id FROM dup)
),
near AS (
  -- the operator's stations and every station that can be their competitor
  SELECT c.* FROM k c
  WHERE c.is_op OR (c.live_min > 0 AND c.known_days > 0 AND NOT c.stuck
    AND EXISTS (SELECT 1 FROM k o WHERE o.is_op AND o.in_area AND o.band = c.band AND ST_DWITHIN(o.geog, c.geog, 10000)))
),
mw AS (
  SELECT n.station_id, MIN(ST_DISTANCE(n.geog, g.geometry)) / 1000 AS motorway_km
  FROM near n JOIN `dekart-ev-public-data.overture_eu.segment` g
    ON g.subtype = 'road' AND g.class = 'motorway' AND ST_DWITHIN(n.geog, g.geometry, 30000)
  GROUP BY n.station_id
),
cp_price AS (
  SELECT c.station_id, c.is_dc, MIN(p.price_eur_per_kwh_incl_vat) AS eur
  FROM `dekart-ev-public-data.ev_charging_v1.prices` p
  JOIN `dekart-ev-public-data.ev_charging_v1.charge_points` c USING (charge_point_id)
  WHERE p.valid_to IS NULL AND p.price_eur_per_kwh_incl_vat BETWEEN 0.20 AND 1.50
    AND p.start_time IS NULL AND p.end_time IS NULL AND p.day_of_week IS NULL
    AND p.min_duration_minutes IS NULL AND p.max_duration_minutes IS NULL
  GROUP BY c.station_id, c.charge_point_id, c.is_dc
),
n2 AS (
  SELECT n.*, IFNULL(mw.motorway_km, 30) AS motorway_km, 100 * SAFE_DIVIDE(n.oos_min, n.known_min) AS oos_pct,
    (SELECT MIN(cp.eur) FROM cp_price cp WHERE cp.station_id = n.station_id AND cp.is_dc = (n.band != 'AC')) AS price
  FROM near n LEFT JOIN mw USING (station_id)
),
op AS (
  -- the 10 km radius is for DC stations: AC drivers do not detour from a motorway
  SELECT *, band != 'AC' AND motorway_km <= 2 AS motorway_site FROM n2 WHERE is_op AND in_area
),
pairs AS (
  SELECT o.station_id, o.name AS station, o.band, c.station_id AS competitor_id, c.name AS competitor,
    c.operator_label AS competitor_operator, ST_DISTANCE(o.geog, c.geog) / 1000 AS km,
    o.lat AS from_lat, o.lng AS from_lng, c.lat AS to_lat, c.lng AS to_lng,
    o.kwh_charger_day AS kwh_charger_day_op, c.kwh_charger_day, o.kwh_station_day AS kwh_station_day_op, c.kwh_station_day,
    c.sessions_charger_day, o.price AS price_op, c.price, o.motorway_km AS motorway_km_op, c.motorway_km,
    o.oos_pct AS oos_pct_op, c.oos_pct, o.max_power_kw AS kw_op, c.max_power_kw AS kw, o.chargers AS chargers_op, c.chargers,
    ROW_NUMBER() OVER (PARTITION BY o.station_id ORDER BY c.kwh_charger_day DESC, c.station_id) AS rank
  FROM op o JOIN n2 c ON NOT c.is_op AND c.band = o.band
    AND ST_DWITHIN(o.geog, c.geog, IF(o.motorway_site, 10000, 3000))
  WHERE o.live_min > 0
),
peer AS (
  SELECT station_id, COUNT(*) AS competitors,
    APPROX_QUANTILES(kwh_charger_day, 100)[OFFSET(50)] AS med_charger,
    APPROX_QUANTILES(kwh_station_day, 100)[OFFSET(50)] AS med_station,
    APPROX_QUANTILES(price, 100 IGNORE NULLS)[OFFSET(50)] AS med_price, COUNT(price) AS priced,
    100 * COUNTIF(kwh_charger_day < kwh_charger_day_op) / COUNT(*) AS pct_charger,
    100 * COUNTIF(kwh_station_day < kwh_station_day_op) / COUNT(*) AS pct_station,
    SUM(kwh_station_day) AS competitors_kwh_station_day
  FROM pairs GROUP BY station_id
),
res AS (
  SELECT o.*, IFNULL(pe.competitors, 0) AS competitors, pe.med_charger, pe.med_station, pe.med_price, pe.priced,
    pe.pct_charger, pe.pct_station, (pe.pct_charger + pe.pct_station) / 2 AS pct_both,
    100 * SAFE_DIVIDE(o.kwh_station_day, o.kwh_station_day + IFNULL(pe.competitors_kwh_station_day, 0)) AS local_share_pct,
    NULLIF(ARRAY_TO_STRING([
      IF(o.live_min = 0, 'never live', NULL),
      IF(o.live_min > 0 AND IFNULL(pe.competitors, 0) < 3, 'under 3 competitors', NULL),
      IF(o.live_min > 0 AND o.known_days < 14, 'under 14 days of data', NULL),
      IF(o.live_min > 0 AND pe.med_charger = 0, 'competitors sell nothing', NULL),
      IF(o.live_min > 0 AND o.stuck, 'charger stuck in one status', NULL)], '; '), '') AS why_unknown
  FROM op o LEFT JOIN peer pe USING (station_id)
),
-- comparing two values: '+' at 1.3 times or more, '-' at 0.7 times or less, '=' between
txt AS (
  SELECT * FROM UNNEST([STRUCT('+' AS code, '+30% or more' AS label), ('=', 'within ±30%'), ('-', '-30% or more')])
),
colour AS (
  SELECT * FROM UNNEST([
    STRUCT('+' AS c, '+' AS s, 'Higher (none lower)' AS label), ('+', '=', 'Higher (none lower)'), ('=', '+', 'Higher (none lower)'),
    ('-', '-', 'Lower (none higher)'), ('-', '=', 'Lower (none higher)'), ('=', '-', 'Lower (none higher)'),
    ('+', '-', 'Busier chargers, smaller site'), ('-', '+', 'Bigger site, less-used chargers'), ('=', '=', 'About the same')])
),
lbl AS (
  SELECT r.*, x.c, x.s FROM res r, UNNEST([STRUCT(
    IF(r.why_unknown IS NULL, CASE WHEN r.kwh_charger_day >= 1.3 * r.med_charger THEN '+'
      WHEN r.kwh_charger_day <= 0.7 * r.med_charger THEN '-' ELSE '=' END, NULL) AS c,
    IF(r.why_unknown IS NULL, CASE WHEN r.kwh_station_day >= 1.3 * r.med_station THEN '+'
      WHEN r.kwh_station_day <= 0.7 * r.med_station THEN '-' ELSE '=' END, NULL) AS s)]) x
),
lab AS (
  -- the chart fields; points and pairs carry them too, so a chart filter reaches every map layer
  SELECT l.station_id, l.name AS station_name,
    IFNULL(tc.label, 'Unknown') AS vs_median_charger, IFNULL(ts.label, 'Unknown') AS vs_median_station,
    IFNULL(co.label, 'Unknown') AS vs_nearby,
    ROUND(l.pct_charger) AS pct_charger, ROUND(l.pct_station) AS pct_station, ROUND(l.pct_both) AS pct_both,
    IF(l.motorway_site, 'Motorway', 'Off motorway') AS motorway_site,
    CASE WHEN l.price IS NULL OR IFNULL(l.priced, 0) < 3 THEN 'Unknown'
         WHEN l.price <= l.med_price - 0.05 THEN '5+ ct cheaper'
         WHEN l.price >= l.med_price + 0.05 THEN '5+ ct dearer' ELSE 'within 5 ct' END AS price_vs_median
  FROM lbl l LEFT JOIN txt tc ON tc.code = l.c LEFT JOIN txt ts ON ts.code = l.s
  LEFT JOIN colour co ON co.c = l.c AND co.s = l.s
),
busy AS (
  -- hours when the chargers were together occupied at least 90% of the hour (54 of 60 minutes each)
  SELECT h.station_id, 100 * COUNTIF(h.occupied_minutes >= 54 * h.charge_points_known) / COUNT(*) AS busy_hours_pct
  FROM `dekart-ev-public-data.ev_charging_v1.station_hourly_occupancy` h, t
  WHERE h.hour_utc >= t.t0 AND h.hour_utc < t.t1 AND h.charge_points_known > 0
    AND h.station_id IN (SELECT station_id FROM op)
  GROUP BY h.station_id
),
places AS (
  -- Overture places within 250 m of the stations in the top 5 pairs
  SELECT n.station_id, COUNT(*) AS places
  FROM n2 n JOIN `dekart-ev-public-data.overture_eu.place` pl
    ON ST_DWITHIN(n.geog, pl.geometry, 250) AND pl.confidence >= 0.7
  WHERE n.station_id IN (SELECT station_id FROM pairs WHERE rank <= 5 UNION DISTINCT SELECT competitor_id FROM pairs WHERE rank <= 5)
  GROUP BY n.station_id
),
pv AS (
  -- `shown`: the station's 5 competitors selling the most, each competitor once, from its nearest operator station.
  -- `arc`: shown from a DC station; AC stations are dense, so their competitors are only coloured.
  SELECT *, IF(shown = 1 AND band != 'AC', 1, 0) AS arc
  FROM (
    SELECT p.*, co.label AS vs_this_competitor,
      IF(p.rank <= 5 AND ROW_NUMBER() OVER (PARTITION BY p.competitor_id, p.rank <= 5 ORDER BY p.km, p.station_id) = 1, 1, 0) AS shown
    FROM pairs p, UNNEST([STRUCT(
      CASE WHEN p.kwh_charger_day_op >= 1.3 * p.kwh_charger_day THEN '+'
           WHEN p.kwh_charger_day_op <= 0.7 * p.kwh_charger_day THEN '-' ELSE '=' END AS c,
      CASE WHEN p.kwh_station_day_op >= 1.3 * p.kwh_station_day THEN '+'
           WHEN p.kwh_station_day_op <= 0.7 * p.kwh_station_day THEN '-' ELSE '=' END AS s)]) x
    JOIN colour co ON co.c = x.c AND co.s = x.s
  )
)
```

Unused parts of the base cost nothing: BigQuery scans only what a query uses.

## stations

One row per operator station: the station table and the source of the charts.

```sql
SELECT a.*, l.city, l.operator, l.owner_name, l.band, l.chargers, l.charge_point_count,
  ROUND(l.known_days, 1) AS known_days, l.competitors,
  ROUND(l.kwh_charger_day, 1) AS kwh_charger_day, ROUND(l.kwh_station_day) AS kwh_station_day,
  ROUND(l.sessions_charger_day, 1) AS sessions_charger_day,
  ROUND(l.local_share_pct, 1) AS local_share_pct, ROUND(b.busy_hours_pct, 1) AS busy_hours_pct,
  ROUND(l.price, 2) AS price_eur_kwh, ROUND(l.med_price, 2) AS median_price_eur_kwh, l.why_unknown, l.lat, l.lng
FROM lbl l JOIN lab a USING (station_id) LEFT JOIN busy b USING (station_id)
```

## pairs

One row per operator station and competitor: the competitor table, and the arcs where `arc` is 1. The text columns after `to_lng` are the tooltip, as "operator vs competitor".

```sql
SELECT a.* EXCEPT (station_id, vs_nearby), p.station_id, p.competitor_id, p.competitor_operator, ROUND(p.km, 1) AS km, p.rank,
  p.arc,
  ROUND(p.kwh_charger_day, 1) AS competitor_kwh_charger_day, ROUND(p.kwh_station_day) AS competitor_kwh_station_day,
  ROUND(p.sessions_charger_day, 1) AS competitor_sessions_charger_day, p.from_lat, p.from_lng, p.to_lat, p.to_lng,
  p.vs_this_competitor, p.competitor, p.competitor_operator AS operator,
  CONCAT(FORMAT('%.1f', p.kwh_charger_day_op), ' vs ', FORMAT('%.1f', p.kwh_charger_day)) AS kwh_charger_day,
  CONCAT(FORMAT('%.0f', p.kwh_station_day_op), ' vs ', FORMAT('%.0f', p.kwh_station_day)) AS kwh_station_day,
  ROUND(ABS(p.kwh_charger_day_op - p.kwh_charger_day), 1) AS kwh_charger_gap,
  CONCAT(IFNULL(FORMAT('%.2f', p.price_op), 'none'), ' vs ', IFNULL(FORMAT('%.2f', p.price), 'none')) AS price_eur_kwh,
  CONCAT(IFNULL(po.places, 0), ' vs ', IFNULL(pc.places, 0)) AS places_250m,
  CONCAT(FORMAT('%.1f', p.motorway_km_op), ' vs ', FORMAT('%.1f', p.motorway_km)) AS motorway_km,
  CONCAT(FORMAT('%.1f', p.oos_pct_op), ' vs ', FORMAT('%.1f', p.oos_pct)) AS out_of_service_pct,
  CONCAT(FORMAT('%.0f', p.kw_op), ' vs ', FORMAT('%.0f', p.kw)) AS power_kw,
  CONCAT(p.chargers_op, ' vs ', p.chargers) AS chargers
FROM pv p JOIN lab a USING (station_id)
LEFT JOIN places po ON po.station_id = p.station_id LEFT JOIN places pc ON pc.station_id = p.competitor_id
```

## operators

One row per competitor operator. `shared_stations` counts the operator's stations; the other columns count pairs, compared on kWh per charger per day.

```sql
SELECT p.competitor_operator, COUNT(DISTINCT p.station_id) AS shared_stations,
  COUNTIF(l.why_unknown IS NULL AND p.kwh_charger_day_op >= 1.3 * p.kwh_charger_day) AS pairs_higher,
  COUNTIF(l.why_unknown IS NULL AND p.kwh_charger_day_op <= 0.7 * p.kwh_charger_day) AS pairs_lower,
  COUNTIF(l.why_unknown IS NOT NULL) AS pairs_unknown
FROM pairs p JOIN lbl l USING (station_id)
GROUP BY 1 ORDER BY shared_stations DESC
```

## points

Operator stations and their shown competitors (see `pv`), in one dataset, so both point layers share one size scale. Each layer reads its own coordinates; the other pair is empty. The columns from `vs_nearby` to `vs_this_competitor` are the tooltip, filled only on the rows they describe. `size` is kWh per station per day capped at the 95th percentile, so a few very busy sites do not shrink every other point.

```sql
, pts AS (
  SELECT a.* EXCEPT (station_id, vs_nearby), a.vs_nearby,
    ROUND(l.kwh_charger_day, 1) AS kwh_charger_day, ROUND(l.kwh_station_day) AS kwh_station_day,
    l.name AS station, l.city, a.vs_median_charger AS kwh_charger_vs_median, a.vs_median_station AS kwh_station_vs_median,
    a.pct_charger AS percentile_charger, a.pct_station AS percentile_station, a.pct_both AS percentile_both,
    ROUND(b.busy_hours_pct, 1) AS busy_hours_pct, ROUND(l.local_share_pct, 1) AS local_share_pct,
    ROUND(l.price, 2) AS price_eur_kwh, l.why_unknown,
    CAST(NULL AS STRING) AS competitor, CAST(NULL AS STRING) AS operator, CAST(NULL AS FLOAT64) AS distance_km,
    CAST(NULL AS STRING) AS vs_this_competitor,
    l.lat AS op_lat, l.lng AS op_lng, CAST(NULL AS FLOAT64) AS comp_lat, CAST(NULL AS FLOAT64) AS comp_lng
  FROM lbl l JOIN lab a USING (station_id) LEFT JOIN busy b USING (station_id)
  UNION ALL
  SELECT a.* EXCEPT (station_id, vs_nearby), NULL,
    ROUND(p.kwh_charger_day, 1), ROUND(p.kwh_station_day),
    NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL,
    p.competitor, p.competitor_operator, ROUND(p.km, 1), p.vs_this_competitor,
    NULL, NULL, p.to_lat, p.to_lng
  FROM pv p JOIN lab a USING (station_id)
  WHERE p.shown = 1
)
SELECT *, LEAST(IFNULL(kwh_station_day, 0), PERCENTILE_DISC(kwh_station_day, 0.95) OVER ()) AS size
FROM pts
```

## factors

What goes with the operator selling more than a competitor, over the top 5 pairs per station. `edge` is 1 when the operator is better on the factor, -1 when the competitor is, 0 for a tie.

```sql
, f AS (
  SELECT p.kwh_charger_day_op - p.kwh_charger_day AS diff, SAFE_DIVIDE(p.kwh_charger_day_op, p.kwh_charger_day) AS ratio, x.*
  FROM pairs p
  LEFT JOIN places po ON po.station_id = p.station_id LEFT JOIN places pc ON pc.station_id = p.competitor_id,
  UNNEST([
    STRUCT('Closer to motorway' AS factor, p.motorway_km - p.motorway_km_op AS d),
    ('Cheaper (5+ ct)', p.price - p.price_op),
    ('More power (kW)', p.kw_op - p.kw),
    ('More chargers', p.chargers_op - p.chargers),
    ('More places within 250 m', IFNULL(po.places, 0) - IFNULL(pc.places, 0)),
    ('Less time out of service', p.oos_pct - p.oos_pct_op)]) x
  WHERE p.rank <= 5
),
e AS (
  SELECT *, IF(factor LIKE 'Cheaper%' AND ABS(d) < 0.05, 0, SIGN(d)) AS edge FROM f
  WHERE d IS NOT NULL AND ratio IS NOT NULL
),
ranked AS (
  -- average ranks, so ties do not bias the rank correlation
  SELECT factor, edge, diff,
    (RANK() OVER (PARTITION BY factor ORDER BY d) + COUNT(*) OVER (PARTITION BY factor) + 1
      - RANK() OVER (PARTITION BY factor ORDER BY d DESC)) / 2 AS rd,
    (RANK() OVER (PARTITION BY factor ORDER BY ratio) + COUNT(*) OVER (PARTITION BY factor) + 1
      - RANK() OVER (PARTITION BY factor ORDER BY ratio DESC)) / 2 AS rr
  FROM e
)
SELECT factor,
  ROUND(APPROX_QUANTILES(IF(edge = 1, diff, NULL), 100 IGNORE NULLS)[OFFSET(50)]
      - APPROX_QUANTILES(IF(edge = -1, diff, NULL), 100 IGNORE NULLS)[OFFSET(50)]) AS worth_kwh_charger_day,
  ROUND(CORR(rd, rr), 2) AS rank_correlation, COUNT(*) AS pairs
FROM ranked GROUP BY factor ORDER BY rank_correlation DESC
```
