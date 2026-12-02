# Country data files (`<ISO>.json`)

One file per destination country, read by `scripts/suggest.py`, `scripts/route.py`,
`scripts/make_excel.py` and `scripts/make_ppt.py`. All money is in the country's own
currency unless the key ends in `_myr`. Every fact that could change carries a source.
`"verify": true` means it could only be confirmed from secondary sources.

```jsonc
{
  "code": "JP",
  "name": {"en": "Japan", "zh": "日本", "ms": "Jepun"},
  "currency": "JPY",
  "last_reviewed": "2026-12",

  // Direct (or best one-stop) flights from Malaysian airports
  "flights_from_my": [
    {"from": "KUL", "to": "NRT", "city": {"en": "Tokyo", "zh": "东京"}, "hours": 7.0,
     "direct": true, "carriers": ["MH", "D7", "JL", "NH"], "verify": false}
  ],
  // Typical economy RETURN fare per adult from KUL in a normal (non-holiday) week.
  // Used only as the base of an estimate; the planner always tells users to check live prices.
  "fare_ballpark_myr": {"lcc_return": [900, 1500], "fsc_return": [1600, 2600],
                        "basis": "KUL-NRT economy return, typical 2026 search results", "verify": true},

  // 12 months, 1 (avoid) .. 5 (best). Reason says WHY (weather, crowds, closures, prices).
  "seasons": {
    "1": {"rating": 3, "tags": ["cold", "snow", "cheap"],
          "zh": "冬天 0–10°C，北海道雪季；除新年外机票便宜", "en": "Winter 0-10°C, Hokkaido snow; cheap except New Year"}
    // ... "2" .. "12"
  },
  "best_for": [
    {"zh": "樱花", "en": "Cherry blossoms", "months": [3, 4]}
  ],

  "tax_refund": {
    "available": true,
    "min_spend_local": 5000,
    "min_rule": {"zh": "同一家店同一天，税前满 ¥5,000", "en": "Same store, same day, ¥5,000 before tax"},
    "refund": {"zh": "10% 消费税（扣手续费）", "en": "10% consumption tax (minus handling fee)"},
    "covers": {"zh": "...", "en": "..."},      // what can be refunded
    "excludes": {"zh": "...", "en": "..."},    // what cannot
    "how": {"zh": "...", "en": "..."},         // steps + where to claim
    "source": "https://...", "verify": false
  },
  "best_buys": [
    {"item": {"zh": "药妆", "en": "Drugstore cosmetics & medicine"},
     "why": {"zh": "...", "en": "..."}, "in_malaysia": "partial", "saving": "~30-50% vs MY (estimate)"}
  ],

  // Per person per day, local currency, excluding flights and hotel
  "daily_cost_local": {
    "budget":  {"food": 3000, "transport": 1000, "activities": 1000},
    "mid":     {"food": 6000, "transport": 1500, "activities": 2500},
    "comfort": {"food": 12000, "transport": 3000, "activities": 5000}
  },
  // Per ROOM per night (2 people), local currency
  "hotel_per_night_local": {"budget": 8000, "mid": 16000, "comfort": 35000},

  "transport": {
    "ride_hailing": ["GO", "Uber"],             // apps that actually work for tourists
    "metro_cities": ["Tokyo", "Osaka", "Kyoto"],
    "metro_fare_local": [180, 300],            // single ride min / typical
    "taxi": {"flag_local": 500, "per_km_local": 400},
    "transit_card": "Suica / ICOCA",
    "notes": {"zh": "...", "en": "..."}
  },
  "sources": ["https://..."]
}
```
