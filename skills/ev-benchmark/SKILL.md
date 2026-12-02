---
name: ev-benchmark
description: Benchmark one EV charge point operator's stations against nearby competitors on Open EV Data, with fixed rules, tables, a Dekart map and a readme. Use for CPO or charge point operator benchmarks, comparing charging stations with competitors, or station kWh and sessions against nearby operators.
argument-hint: <operator> [YYYY-MM-DD..YYYY-MM-DD]
user-invocable: true
---

# EV benchmark

Compare one operator's charging stations with the other operators' stations nearby. The rules are fixed so results from different runs compare.

Follow the geosql skill's Required Workflow. Its steps 1 to 3 are done here: the tables, area and SQL are fixed. Tables are described at https://dekart.xyz/docs/knowledge-base/ev-charging-data-bigquery/. `owner_name`, not on that page, is the company that owns the station as the source gives it.

## Input

- Operator: matched in `operator` or `owner_name`, ignoring case. Show the matched names; the user may correct them.
- Period: 28 full days ending 4 days before today, within the dates the docs page lists. The user may give dates.
- Area, optional: find it with the geosql target-area step and set its `division_area` id. Only the operator's stations in it are benchmarked; competitors may lie outside.

## Rules

SQL: `references/ev-benchmark-sql.md`.

- Only stations with chargers count. Every station not matched is a competitor's.
- Power band, from the station's highest charger power: AC, DC under 150 kW, DC 150 kW+.
- kWh is only the published `estimated_kwh`; never compute kWh. DC stations count their DC chargers only.
- Days with known status count, per charger, so gaps in the data are not zeros.
- Competitors: other operators' live stations in the same band within 3 km, or 10 km when the operator's DC station is within 2 km of a motorway.
- Each station gets two results against the median of its competitors: kWh per charger per day and kWh per station per day. 30% or more apart is higher or lower.
- Unknown, with the reason on hover: never live, under 3 competitors, under 14 days of data, competitors sell nothing, or a DC charger stuck in one status. Stuck competitors are left out.
- A never-live station is a copy, and is dropped, when another source has a live station within 150 m.
- Price: today's walk-up price per kWh with no time or session condition, EUR 0.20 to 1.50, lowest per station. Cheaper or dearer at 5 ct or more; Unknown under 3 priced competitors.

## Steps

1. In one Dekart report on the Open EV Data connection, add the queries `stations`, `pairs`, `operators`, `points` and `factors`, each the base plus its part, and validate them (geosql step 4). Each scans about 6 GB.
2. Tell the user the coverage from `stations`: matched names, stations, chargers (sum of `charge_point_count`), median known days, Unknown stations.
3. Map and charts (geosql steps 5 and 6) exactly as `references/map-and-charts.md` sets them, so every run looks the same; they replace the geosql default charts.
4. Write the readme below.

## Readme

In this order:

1. **What makes `<operator>` sell more than a competitor**: the `factors` rows as a table with columns Factor, Worth to `<operator>` (kWh per charger per day), Rank correlation. Under it: the average kWh per charger per day over all the operator's stations, for scale.
2. **Method**, one paragraph: each station is paired with its 5 competitors selling the most kWh per charger per day (give the number of these pairs and the period). For each factor, pairs split into operator better or competitor better; ties and missing prices are left out. Worth is the median kWh-per-charger difference in the first group less that in the second. Rank correlation: under 0.1 no link, around 0.3 moderate. Factors overlap and do not add up. Links, not causes.
3. Coverage and results: period and days covered, matched names, stations, chargers, counts per result, the competitor operators met most often.
4. The rules above, in plain words.

Every output says "estimated kWh", never metered or revenue, and that one station's estimate can be off by about 30%.
