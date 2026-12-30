# ev-benchmark SQL (BigQuery)

Each output query is the base plus that output's part. Set the parameters in `p`: `month` is the first day of a published month in `station_month`; `area_id` is an Overture `division_area` id when the user limits the operator's stations to an area, else NULL. Tables are in `dekart-ev-public-data`; for other tables with the same columns, change the names.

## Base

```sql
WITH p AS (
  SELECT 'operator name' AS operator, DATE '2026-11-01' AS month,
    CAST(NULL AS STRING) AS area_id,
    FALSE AS with_ac  -- TRUE when the user asks for AC stations too
),
t AS (
  SELECT *, TIMESTAMP(month, 'Europe/Berlin') AS t0, TIMESTAMP(DATE_ADD(month, INTERVAL 1 MONTH), 'Europe/Berlin') AS t1 FROM p
),
area AS (
  SELECT d.geometry FROM `dekart-ev-public-data.overture_eu.division_area` d, p WHERE d.id = p.area_id
),
st AS (
  SELECT s.station_id, s.name, s.city, s.source, s.geog, s.latitude AS lat, s.longitude AS lng,
    s.operator, s.owner_name, COALESCE(s.operator, s.owner_name, 'unknown') AS operator_label,
    s.charge_point_count, s.max_power_kw,
    IFNULL(LOWER(s.operator) LIKE CONCAT('%', LOWER(t.operator), '%'), FALSE)
      OR IFNULL(LOWER(s.owner_name) LIKE CONCAT('%', LOWER(t.operator), '%'), FALSE) AS is_op,
    -- a station is the AC chargers or the DC chargers of one site
    CASE WHEN NOT s.is_dc THEN 'AC'
         WHEN s.max_power_kw >= 150 THEN 'DC 150 kW+' ELSE 'DC under 150 kW' END AS band,
    -- the area limits which operator stations are benchmarked; competitors may lie outside it
    t.area_id IS NULL OR IFNULL(ST_INTERSECTS(s.geog, a.geometry), FALSE) AS in_area
  FROM `dekart-ev-public-data.ev_charging_v1_de.stations` s CROSS JOIN t LEFT JOIN area a ON TRUE
  WHERE s.charge_point_count > 0 AND (t.with_ac OR s.is_dc)
),
mo AS (
  -- the published month: estimates with unknown time filled
  SELECT m.station_id, m.days, m.known_percent, m.estimated_kwh AS kwh, m.estimated_sessions AS sessions,
    m.estimated_utilisation AS utilisation
  FROM `dekart-ev-public-data.ev_charging_v1_de.station_month` m, t
  WHERE m.month = t.month
),
j AS (
  -- live: the station reported a usable status in the month
  SELECT s.*, IFNULL(mo.known_percent, 0) > 0 AS live,
    s.charge_point_count AS chargers,
    IFNULL(mo.days * mo.known_percent / 100, 0) AS known_days,
    IFNULL(mo.days, 0) AS days, IFNULL(mo.kwh, 0) AS kwh, IFNULL(mo.sessions, 0) AS sessions,
    IFNULL(mo.utilisation, 0) AS utilisation
  FROM st s LEFT JOIN mo USING (station_id)
),
dup AS (
  -- a never-live station is a copy when another source has a live station within 150 m
  SELECT DISTINCT a.station_id FROM j a JOIN j b
    ON a.source != b.source AND ST_DWITHIN(a.geog, b.geog, 150)
  WHERE NOT a.live AND b.live
),
k AS (
  SELECT j.*,
    SAFE_DIVIDE(kwh, days * chargers) AS kwh_charger_day,
    SAFE_DIVIDE(kwh, days) AS kwh_station_day,
    SAFE_DIVIDE(sessions, days * chargers) AS sessions_charger_day,
    -- a DC station in use 30%+ of the time but selling under 15 kWh per hour in use has a charger stuck in one status
    band != 'AC' AND utilisation >= 30
      AND IFNULL(SAFE_DIVIDE(kwh, utilisation / 100 * days * 24 * chargers), 0) < 15 AS stuck
  FROM j WHERE station_id NOT IN (SELECT station_id FROM dup)
),
near AS (
  -- the operator's stations and every station that can be their competitor
  SELECT c.* FROM k c
  WHERE c.is_op OR (c.live AND NOT c.stuck
    AND EXISTS (SELECT 1 FROM k o WHERE o.is_op AND o.in_area AND o.band = c.band AND ST_DWITHIN(o.geog, c.geog, 10000)))
),
mw AS (
  SELECT n.station_id, MIN(ST_DISTANCE(n.geog, g.geometry)) / 1000 AS motorway_km
  FROM near n JOIN `dekart-ev-public-data.overture_eu.segment` g
    ON g.subtype = 'road' AND g.class = 'motorway' AND ST_DWITHIN(n.geog, g.geometry, 30000)
  GROUP BY n.station_id
),
cp_price AS (
  -- the station's latest ad hoc price in the last seven days, without fees: the lowest over its charger powers.
  -- A price that changes over the day is one weighted price.
  SELECT station_id, MIN(price_eur_per_kwh) AS eur
  FROM (
    SELECT station_id, price_eur_per_kwh
    FROM `dekart-ev-public-data.ev_charging_v1_de.tariff_prices_daily`
    WHERE date >= DATE_SUB(CURRENT_DATE(), INTERVAL 6 DAY) AND kind = 'ad_hoc'
    QUALIFY date = MAX(date) OVER (PARTITION BY station_id)
  )
  WHERE price_eur_per_kwh BETWEEN 0.20 AND 1.50
  GROUP BY station_id
),
oos AS (
  -- share of the known status time in the month that chargers reported out of order or inoperative
  SELECT i.station_id,
    100 * SAFE_DIVIDE(SUM(IF(i.status IN ('OUTOFORDER', 'INOPERATIVE'), x.minutes, 0)), SUM(x.minutes)) AS oos_pct
  FROM `dekart-ev-public-data.ev_charging_v1_de.charge_point_status_intervals` i, t,
    UNNEST([STRUCT(TIMESTAMP_DIFF(LEAST(i.end_at, t.t1), GREATEST(i.start_at, t.t0), SECOND) / 60 AS minutes)]) x
  WHERE i.end_at > t.t0 AND i.start_at < t.t1
    AND i.status IN ('AVAILABLE', 'CHARGING', 'BLOCKED', 'RESERVED', 'OUTOFORDER', 'INOPERATIVE')
    AND i.station_id IN (SELECT station_id FROM near)
  GROUP BY i.station_id
),
n2 AS (
  SELECT n.*, IFNULL(mw.motorway_km, 30) AS motorway_km, oos.oos_pct,
    (SELECT MIN(cp.eur) FROM cp_price cp WHERE cp.station_id = n.station_id) AS price
  FROM near n LEFT JOIN mw USING (station_id) LEFT JOIN oos USING (station_id)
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
  WHERE o.live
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
      IF(NOT o.live, 'never live', NULL),
      IF(o.live AND IFNULL(pe.competitors, 0) < 3, 'under 3 competitors', NULL),
      IF(o.live AND o.known_days < 14, 'under 14 days of data', NULL),
      IF(o.live AND pe.med_charger = 0, 'competitors sell nothing', NULL),
      IF(o.live AND o.stuck, 'charger stuck in one status', NULL)], '; '), '') AS why_unknown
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
  SELECT l.station_id, l.name AS station_name, l.band,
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
  -- hours in which the chargers were in use at least 90% of the hour
  SELECT h.station_id, 100 * COUNTIF(h.estimated_utilisation >= 90) / COUNT(*) AS busy_hours_pct
  FROM `dekart-ev-public-data.ev_charging_v1_de.station_hour` h, t
  WHERE h.hour >= t.t0 AND h.hour < t.t1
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
SELECT a.*, l.city, l.operator, l.owner_name, l.chargers, l.charge_point_count,
  ROUND(l.known_days, 1) AS known_days, l.competitors,
  ROUND(l.kwh_charger_day, 1) AS kwh_charger_day, ROUND(l.kwh_station_day) AS kwh_station_day,
  ROUND(l.sessions_charger_day, 1) AS sessions_charger_day,
  ROUND(l.local_share_pct, 1) AS local_share_pct, ROUND(b.busy_hours_pct, 1) AS busy_hours_pct,
  ROUND(l.price, 2) AS price_eur_kwh, ROUND(l.med_price, 2) AS median_price_eur_kwh, l.why_unknown, l.lat, l.lng
FROM lbl l JOIN lab a USING (station_id) LEFT JOIN busy b USING (station_id)
```

## pairs

One row per arc on the map, so the layer needs no filter: a DC station's 5 competitors selling the most, each competitor once. The text columns after `to_lng` are the tooltip, as "operator vs competitor".

```sql
SELECT a.* EXCEPT (station_id, vs_nearby), p.station_id, p.competitor_id, p.competitor_operator, ROUND(p.km, 1) AS km, p.rank,
  ROUND(p.kwh_charger_day, 1) AS competitor_kwh_charger_day, ROUND(p.kwh_station_day) AS competitor_kwh_station_day,
  ROUND(p.sessions_charger_day, 1) AS competitor_sessions_charger_day, p.from_lat, p.from_lng, p.to_lat, p.to_lng,
  p.vs_this_competitor, p.competitor, p.competitor_operator AS operator,
  CONCAT(FORMAT('%.1f', p.kwh_charger_day_op), ' vs ', FORMAT('%.1f', p.kwh_charger_day)) AS kwh_charger_day,
  CONCAT(FORMAT('%.0f', p.kwh_station_day_op), ' vs ', FORMAT('%.0f', p.kwh_station_day)) AS kwh_station_day,
  ROUND(ABS(p.kwh_charger_day_op - p.kwh_charger_day), 1) AS kwh_charger_gap,
  CONCAT(IFNULL(FORMAT('%.2f', p.price_op), 'none'), ' vs ', IFNULL(FORMAT('%.2f', p.price), 'none')) AS price_eur_kwh,
  CONCAT(IFNULL(po.places, 0), ' vs ', IFNULL(pc.places, 0)) AS places_250m,
  CONCAT(FORMAT('%.1f', p.motorway_km_op), ' vs ', FORMAT('%.1f', p.motorway_km)) AS motorway_km,
  CONCAT(IFNULL(FORMAT('%.1f', p.oos_pct_op), 'none'), ' vs ', IFNULL(FORMAT('%.1f', p.oos_pct), 'none')) AS out_of_service_pct,
  CONCAT(FORMAT('%.0f', p.kw_op), ' vs ', FORMAT('%.0f', p.kw)) AS power_kw,
  CONCAT(p.chargers_op, ' vs ', p.chargers) AS chargers
FROM pv p JOIN lab a USING (station_id)
LEFT JOIN places po ON po.station_id = p.station_id LEFT JOIN places pc ON pc.station_id = p.competitor_id
WHERE p.arc = 1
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

Operator stations and their shown competitors (see `pv`), in one dataset, so both point layers share one size scale. Each layer reads its own coordinates; the other pair is empty. The columns from `Station` to `Comparison` are the tooltip of both layers, filled on every row (see map-and-charts.md). `size` is kWh per station per day capped at the 95th percentile, so a few very busy sites do not shrink every other point.

```sql
, pts AS (
  SELECT a.* EXCEPT (station_id, vs_nearby), a.vs_nearby, CAST(NULL AS STRING) AS vs_this_competitor,
    IFNULL(l.name, 'unnamed') AS Station, l.operator_label AS Operator,
    IFNULL(FORMAT('%.1f', l.kwh_charger_day), 'no data') AS kWh_per_charger_day,
    IFNULL(FORMAT('%.0f', l.kwh_station_day), 'no data') AS kWh_per_station_day, l.kwh_station_day,
    IFNULL(FORMAT('%.2f', l.price), 'no price') AS Price_EUR_kWh,
    IFNULL(CONCAT('Unknown: ', l.why_unknown), CONCAT('vs nearby median: ', a.vs_nearby)) AS Comparison,
    l.lat AS op_lat, l.lng AS op_lng, CAST(NULL AS FLOAT64) AS comp_lat, CAST(NULL AS FLOAT64) AS comp_lng
  FROM lbl l JOIN lab a USING (station_id)
  UNION ALL
  SELECT a.* EXCEPT (station_id, vs_nearby), NULL, p.vs_this_competitor,
    CONCAT(IFNULL(p.competitor, 'unnamed'), ', ', FORMAT('%.1f', p.km), ' km away'), p.competitor_operator,
    FORMAT('%.1f', p.kwh_charger_day), FORMAT('%.0f', p.kwh_station_day), p.kwh_station_day,
    IFNULL(FORMAT('%.2f', p.price), 'no price'),
    CONCAT(t.operator, ' vs this one: ', p.vs_this_competitor),
    NULL, NULL, p.to_lat, p.to_lng
  FROM pv p JOIN lab a USING (station_id), t
  WHERE p.shown = 1
)
SELECT * EXCEPT (kwh_station_day), LEAST(IFNULL(kwh_station_day, 0), PERCENTILE_DISC(kwh_station_day, 0.95) OVER ()) AS size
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
