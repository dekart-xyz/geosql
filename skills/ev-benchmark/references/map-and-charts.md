# ev-benchmark map and charts

Use these settings as they are, so every run looks the same. Replace `<points>`, `<pairs>`, `<stations>` with the dataset ids and `<operator>` with the operator name. Only `mapState` changes per run: the latitude, longitude and zoom that fit the operator's stations. Column names stay plain (letters, digits, `_`): Dekart rejects spaces and `%`.

## Colours

| Value | Colour |
|---|---|
| Higher (none lower) | `#1a9850` |
| Busier chargers, smaller site | `#4575b4` |
| About the same | `#8c8c8c` |
| Bigger site, less-used chargers | `#f46d43` |
| Lower (none higher) | `#d73027` |
| Unknown | `#d9d9d9` |

Kepler gives ordinal colours to the values present in the data, sorted by name. Build each layer's `colors` from the non-empty values its field has in this run, sorted, mapped through this table. Competitor points use the same table, from their own values.

## Map config

```json
{"version": "v1", "config": {
  "mapStyle": {"styleType": "dark"},
  "visState": {
    "layers": [
      {"id": "operator", "type": "point",
       "config": {"dataId": "<points>", "label": "<operator>", "columns": {"lat": "op_lat", "lng": "op_lng"}, "isVisible": true,
         "visConfig": {"opacity": 0.95, "radius": 14, "radiusRange": [3, 28], "filled": true,
           "outline": true, "stroked": true, "thickness": 1, "strokeColor": [255, 255, 255],
           "colorRange": {"name": "vs_nearby", "type": "qualitative", "category": "Custom", "colors": ["<sorted `vs_nearby` colours>"]}}},
       "visualChannels": {"colorField": {"name": "vs_nearby", "type": "string"}, "colorScale": "ordinal",
         "sizeField": {"name": "size", "type": "real"}, "sizeScale": "sqrt"}},
      {"id": "arcs", "type": "arc",
       "config": {"dataId": "<pairs>", "label": "<operator> vs",
         "columns": {"lat0": "from_lat", "lng0": "from_lng", "lat1": "to_lat", "lng1": "to_lng"}, "isVisible": true,
         "visConfig": {"opacity": 0.85, "thickness": 2, "sizeRange": [1, 6],
           "colorRange": {"name": "vs competitor", "type": "qualitative", "category": "Custom", "colors": ["<sorted `vs_this_competitor` colours>"]}}},
       "visualChannels": {"colorField": {"name": "vs_this_competitor", "type": "string"}, "colorScale": "ordinal",
         "sizeField": {"name": "kwh_charger_gap", "type": "real"}, "sizeScale": "linear"}},
      {"id": "competitors", "type": "point",
       "config": {"dataId": "<points>", "label": "Competitors", "columns": {"lat": "comp_lat", "lng": "comp_lng"}, "isVisible": true,
         "visConfig": {"opacity": 0.55, "radius": 14, "radiusRange": [3, 28], "filled": true, "stroked": false,
           "colorRange": {"name": "vs competitor", "type": "qualitative", "category": "Custom", "colors": ["<sorted `vs_this_competitor` colours>"]}}},
       "visualChannels": {"colorField": {"name": "vs_this_competitor", "type": "string"}, "colorScale": "ordinal",
         "sizeField": {"name": "size", "type": "real"}, "sizeScale": "sqrt"}}
    ],
    "filters": [{"id": "arcs", "dataId": ["<pairs>"], "name": ["arc"], "type": "range", "value": [1, 1]}],
    "interactionConfig": {"tooltip": {"enabled": true, "fieldsToShow": {
      "<points>": ["station", "city", "kwh_charger_day", "kwh_station_day", "kwh_charger_vs_median", "kwh_station_vs_median", "percentile_charger", "percentile_station", "percentile_both", "busy_hours_pct", "local_share_pct", "price_eur_kwh", "why_unknown", "competitor", "operator", "distance_km", "vs_this_competitor"],
      "<pairs>": ["vs_this_competitor", "competitor", "operator", "kwh_charger_day", "kwh_station_day", "kwh_charger_gap", "price_eur_kwh", "places_250m", "motorway_km", "out_of_service_pct", "power_kw", "chargers"]}}}
  }}}
```

`fieldsToShow` entries are `{"name": "<column>"}`. Points rows fill only their own tooltip columns, so an operator station and a competitor each show their own fields.

## Charts

All on `<stations>`; every count-plot sorts `value-desc` with `maxBars` 10, every histogram has `maxBins` 20, and every chart except `number` filters across datasets (`crossFilter: true`). Every `number` has `"format": "number"`, or `decimals` is ignored. `points` and `pairs` carry the same chart fields, so a chart filter reaches every layer.

| id | type | title | settings |
|---|---|---|---|
| geosql-station | search | `<operator>` station | field `station_name` |
| geosql-total | number | Stations | count |
| geosql-chargers | number | Chargers | sum `charge_point_count` |
| geosql-avg-kwh-charger | number | Avg kWh/charger/day | avg `kwh_charger_day`, suffix " kWh" |
| geosql-avg-kwh-station | number | Avg kWh/station/day | avg `kwh_station_day`, suffix " kWh" |
| geosql-avg-pct-charger | number | Avg pct kWh/charger | avg `pct_charger`, suffix " / 100" |
| geosql-avg-pct-station | number | Avg pct kWh/station | avg `pct_station`, suffix " / 100" |
| geosql-avg-local-share | number | Avg local kWh share | avg `local_share_pct`, 1 decimal, suffix "%" |
| geosql-per-charger | count-plot | kWh/charger vs median | `vs_median_charger` |
| geosql-per-station | count-plot | kWh/station vs median | `vs_median_station` |
| geosql-pct-both | histogram | Percentile both | `pct_both` |
| geosql-motorway | count-plot | Motorway site | `motorway_site` |
| geosql-price | count-plot | Price vs median | `price_vs_median` |
| geosql-pct-charger | histogram | Percentile kWh/charger | `pct_charger` |
| geosql-pct-station | histogram | Percentile kWh/station | `pct_station` |

Numbers have 0 decimals unless stated.
