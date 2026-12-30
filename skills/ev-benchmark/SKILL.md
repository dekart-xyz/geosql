---
name: ev-benchmark
description: Benchmark one EV charge point operator's stations against nearby competitors on Open EV Data, with fixed rules, tables, a Dekart map and a readme. Use for CPO or charge point operator benchmarks, comparing charging stations with competitors, or station kWh and sessions against nearby operators.
argument-hint: <operator> [YYYY-MM] [with AC]
user-invocable: true
---

# EV benchmark

Compare one operator's charging stations with the other operators' stations nearby. The rules are fixed so results from different runs compare.

Follow the geosql skill's Required Workflow. Its steps 1 to 3 are done here: the tables, area and SQL are fixed. Tables are described at https://dekart.xyz/docs/knowledge-base/ev-charging-data-bigquery/. `owner_name`, not on that page, is the company that owns the station as the source gives it.

## Input

- Operator: matched in `operator` or `owner_name`, ignoring case. Show the matched names; the user may correct them.
- Period: one published month, by default the newest month in `station_month`. A month is published on the 4th of the next month. The user may name another published month.
- Chargers: DC stations only, the operator's and the competitors'. Only when the user asks for AC too, set `with_ac` and add the Type chart, so the user can filter the map by AC and DC.
- Area, optional: find it with the geosql target-area step and set its `division_area` id. Only the operator's stations in it are benchmarked; competitors may lie outside.

## Rules

SQL: `references/ev-benchmark-sql.md`.

- Only stations with chargers count. Every station not matched is a competitor's. A station is the AC chargers or the DC chargers of one site, so a site with both is two stations.
- Power band, from the station's highest charger power: AC, DC under 150 kW, DC 150 kW+.
- kWh is only the published `estimated_kwh` of the month in `station_month`; never compute kWh. It already has the time with unknown status filled, so gaps in the data are not zeros.
- Per day means the month's estimate divided by the days the station was listed in the month.
- Competitors: other operators' live stations in the same band within 3 km, or 10 km when the operator's DC station is within 2 km of a motorway.
- Each station gets two results against the median of its competitors: kWh per charger per day and kWh per station per day. 30% or more apart is higher or lower.
- Unknown, with the reason on hover: never live (no known status in the month), under 3 competitors, under 14 days of known status, competitors sell nothing, or a DC charger stuck in one status. Stuck competitors are left out.
- A never-live station is a copy, and is dropped, when another source has a live station within 150 m.
- Price: the station's latest ad hoc price per kWh in `tariff_prices_daily` from the last seven days, including VAT, without session or time fees, EUR 0.20 to 1.50. Where charger powers have different prices, the lowest. Where the price changes over the day, one weighted price. Tesla's price is the one for drivers of other brands; Tesla owners and members pay less. It is a current price, not the price of the benchmark month. Cheaper or dearer at 5 ct or more; Unknown under 3 priced competitors.

## Steps

1. In one Dekart report on the Open EV Data connection, add the queries `stations`, `pairs`, `operators`, `points` and `factors`, each the base plus its part, and validate them (geosql step 4). Each scans about 6 GB, most of it the motorway data.
2. Check the newest `date` in `tariff_prices_daily`. If it is more than 6 days old, stop and tell the user: every price would be empty.
3. Tell the user the coverage from `stations`: matched names, stations, chargers (sum of `charge_point_count`), median days of known status, Unknown stations.
4. Map and charts (geosql steps 5 and 6) exactly as `references/map-and-charts.md` sets them, so every run looks the same; they replace the geosql default charts.
5. Write the readme below.

## Readme

In this order:

1. **What makes `<operator>` sell more than a competitor**: the `factors` rows as a table with columns Factor, Worth to `<operator>` (kWh per charger per day), Rank correlation. Under it: the average kWh per charger per day over all the operator's stations, for scale.
2. **Method**, one paragraph: each station is paired with its 5 competitors selling the most kWh per charger per day (give the number of these pairs and the month). For each factor, pairs split into operator better or competitor better; ties and missing prices are left out. Prices are the latest ad hoc prices, without fees, not those of the month. Worth is the median kWh-per-charger difference in the first group less that in the second. Rank correlation: under 0.1 no link, around 0.3 moderate. Factors overlap and do not add up. Links, not causes.
3. Coverage and results: the month, matched names, stations, chargers, counts per result, the competitor operators met most often.
4. The rules above, in plain words.

Every output says "estimated kWh", never metered or revenue, and that one station's estimate can be off by about 30%.
