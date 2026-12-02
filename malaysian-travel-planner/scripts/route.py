#!/usr/bin/env python3
"""Make every day's route go one way (no zig-zag) and pick the best transport for each leg.

Needs `lat` / `lng` on itinerary items (get them from Google Maps / web search).
Items without coordinates are left where they are.

  python route.py trip.json                 # report: current km vs best order, legs + transport
  python route.py trip.json --reorder       # also reorder free stops (keeps time slots)
  python route.py trip.json --write         # write `to_next` (+ new order if --reorder) back into trip.json

Rules
-----
* Anchors never move: flights, transport, hotel, meals (category food, unless "flexible": true)
  and any item with "fixed": true (reservations, timed tickets, sunset spots).
  Only the stops between two anchors are reordered; the time slots stay in place.
* Distance = straight line × 1.35 (city streets are not straight).
* Transport per leg:
    - walk   if it's short (≤1.0 km; ≤0.7 km with small kids/seniors; ≤1.5 km on a packed pace)
    - metro  if the city has one and it's not late/with luggage
    - ride-hailing (Grab / DiDi / Uber / GO / Kakao T...) when: no metro, late night (≥22:00),
      luggage (going to/from hotel/airport), or 3+ people where a car costs about the same as
      everyone's metro tickets and saves ≥10 minutes
    - intercity (train/bus) if > 40 km
Times and fares are estimates from data/countries/<CC>.json; the guide says so.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import sys

from common import DATA_DIR, load_json, load_trip, travelers_count

ROAD_FACTOR = 1.35
WALK_KMH, METRO_KMH, CAR_KMH = 4.5, 28.0, 22.0
METRO_OVERHEAD_MIN, CAR_WAIT_MIN = 12, 6
ANCHOR_CATS = {"flight", "transport", "hotel"}


def is_anchor(it):
    if it.get("fixed") or it.get("category") in ANCHOR_CATS:
        return True
    return it.get("category") == "food" and not it.get("flexible")

MODE_LABEL = {
    "walk": {"zh": "🚶 走路", "en": "🚶 Walk", "ms": "🚶 Jalan kaki"},
    "metro": {"zh": "🚇 地铁/电车", "en": "🚇 Metro/rail", "ms": "🚇 Metro/rel"},
    "ride": {"zh": "🚕 叫车", "en": "🚕 Ride-hailing", "ms": "🚕 E-hailing"},
    "intercity": {"zh": "🚆 火车/巴士", "en": "🚆 Train/bus", "ms": "🚆 Kereta api/bas"},
}


CITY_ALIASES = {
    "东京": "tokyo", "東京": "tokyo", "横滨": "yokohama", "大阪": "osaka", "京都": "kyoto", "神户": "kobe",
    "名古屋": "nagoya", "福冈": "fukuoka", "札幌": "sapporo", "仙台": "sendai", "首尔": "seoul", "釜山": "busan",
    "仁川": "incheon", "大邱": "daegu", "曼谷": "bangkok", "清迈": "chiang mai", "台北": "taipei", "高雄": "kaohsiung",
    "台中": "taichung", "桃园": "taoyuan", "香港": "hong kong", "澳门": "macau", "新加坡": "singapore", "北京": "beijing",
    "上海": "shanghai", "广州": "guangzhou", "深圳": "shenzhen", "成都": "chengdu", "重庆": "chongqing", "西安": "xi'an",
    "杭州": "hangzhou", "南京": "nanjing", "武汉": "wuhan", "长沙": "changsha", "厦门": "xiamen", "昆明": "kunming",
    "河内": "hanoi", "胡志明": "ho chi minh", "西贡": "ho chi minh", "雅加达": "jakarta", "悉尼": "sydney",
    "墨尔本": "melbourne", "珀斯": "perth", "布里斯班": "brisbane", "赫尔辛基": "helsinki", "奥斯陆": "oslo",
    "斯德哥尔摩": "stockholm", "哥本哈根": "copenhagen",
}


def city_has_metro(city: str, metro_cities: list[str]) -> bool:
    text = (city or "").lower()
    for zh, en in CITY_ALIASES.items():
        if zh in text:
            text += " " + en
    return any(m.lower() in text for m in metro_cities if m)


def haversine_km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def road_km(a, b):
    return haversine_km(a, b) * ROAD_FACTOR


def coords(it):
    try:
        return float(it["lat"]), float(it["lng"])
    except (KeyError, TypeError, ValueError):
        return None


def path_km(points):
    return sum(road_km(points[i], points[i + 1]) for i in range(len(points) - 1))


def best_order(start, stops, end):
    """Order `stops` (list of (idx, point)) to minimise start->...->end. Exact for ≤8, else NN + 2-opt."""
    if len(stops) <= 1:
        return stops

    def cost(seq):
        pts = ([start] if start else []) + [p for _, p in seq] + ([end] if end else [])
        return path_km(pts)

    if len(stops) <= 8:
        return list(min(itertools.permutations(stops), key=cost))
    # nearest neighbour
    rest, seq = stops[:], []
    cur = start or rest[0][1]
    while rest:
        nxt = min(rest, key=lambda s: road_km(cur, s[1]))
        seq.append(nxt)
        rest.remove(nxt)
        cur = nxt[1]
    improved = True
    while improved:  # 2-opt
        improved = False
        for i in range(len(seq) - 1):
            for j in range(i + 1, len(seq)):
                cand = seq[:i] + seq[i:j + 1][::-1] + seq[j + 1:]
                if cost(cand) + 1e-9 < cost(seq):
                    seq, improved = cand, True
    return seq


def hour_of(t):
    try:
        return int(str(t).split(":")[0])
    except (ValueError, IndexError):
        return None


def choose_mode(km, country, city, hour, party, small_kids, seniors, pace, luggage, lang):
    tr = (country or {}).get("transport", {})
    apps = tr.get("ride_hailing") or []
    app = apps[0] if apps else {"zh": "叫车 App / 的士", "en": "a ride-hailing app / taxi", "ms": "aplikasi e-hailing / teksi"}[lang]
    has_metro = city_has_metro(city, tr.get("metro_cities", []))
    fare = tr.get("metro_fare_local") or [None, None]
    if isinstance(fare, list) and len(fare) > 1 and fare[0] is not None:
        metro_fare = fare[0] if km < 3 else fare[1]  # short hop = minimum fare
    else:
        metro_fare = None
    taxi = tr.get("taxi") or {}
    ride_cost = (taxi.get("flag_local") or 0) + (taxi.get("per_km_local") or 0) * km if taxi else None

    walk_limit = 0.7 if (small_kids or seniors) else 1.5 if pace == "packed" else 1.0
    walk_min = round(km / WALK_KMH * 60)
    metro_min = round(METRO_OVERHEAD_MIN + km / METRO_KMH * 60)
    car_min = round(CAR_WAIT_MIN + km / CAR_KMH * 60)

    def out(mode, minutes, cost, why_zh, why_en):
        return {"mode": mode, "app": app if mode == "ride" else None, "km": round(km, 1), "minutes": minutes,
                "cost_local": round(cost) if cost is not None else None,
                "cost_basis": "group" if mode == "ride" else "person",
                "reason": why_zh if lang == "zh" else why_en}

    if km > 40:
        return out("intercity", None, None, "距离超过 40 公里，查火车/巴士", "Over 40 km: check train or bus")
    if km <= walk_limit and not luggage:
        return out("walk", walk_min, 0, f"只有约 {km:.1f} 公里，走路 {walk_min} 分钟", f"Only ~{km:.1f} km: {walk_min} min walk")
    if luggage:
        return out("ride", car_min, ride_cost, f"带行李，叫 {app} 最方便", f"With luggage: {app} is easiest")
    if hour is not None and hour >= 22:
        return out("ride", car_min, ride_cost, f"晚上 {hour} 点后，叫 {app} 比较安全方便", f"After {hour}:00: {app} is safer and easier")
    if has_metro and km <= 2.0 and walk_min <= metro_min + 5 and not (small_kids or seniors) and pace != "relaxed":
        return out("walk", walk_min, 0, f"走路 {walk_min} 分钟，跟搭地铁（约 {metro_min} 分钟）差不多，还能逛街",
                   f"{walk_min} min walk, about the same as the metro (~{metro_min} min)")
    if not has_metro:
        return out("ride", car_min, ride_cost, f"这里没有地铁，叫 {app}", f"No metro here: use {app}")
    if party >= 3 and ride_cost is not None and metro_fare and ride_cost <= metro_fare * party * 1.2 \
            and metro_min - car_min >= 10:
        return out("ride", car_min, ride_cost,
                   f"{party} 人一起叫 {app} 跟地铁差不多价，还快 {metro_min - car_min} 分钟",
                   f"{party} people: {app} costs about the same as the metro and saves {metro_min - car_min} min")
    if small_kids and km < 3 and ride_cost is not None:
        return out("ride", car_min, ride_cost, f"带小小孩、距离短，叫 {app} 省力", f"Small kids, short hop: {app}")
    return out("metro", metro_min, metro_fare, f"有地铁，约 {metro_min} 分钟，最省钱", f"Metro ~{metro_min} min, cheapest")


def plan_day(day, country, meta, lang, reorder, is_last=False):
    items = day["items"]
    t = meta.get("travelers") or {}
    party = travelers_count(meta)
    ages = t.get("children_ages") or []
    small_kids = any(a < 6 for a in ages if isinstance(a, (int, float)))
    seniors = int(t.get("seniors", 0) or 0) > 0
    pace = (meta.get("preferences") or {}).get("pace", "normal")
    city = day.get("city") or " ".join(meta.get("cities", []))

    # segments of free stops between anchors
    order = list(range(len(items)))
    before_km = path_km([coords(items[i]) for i in order if coords(items[i])])
    if reorder:
        new, seg, last_anchor_pt = [], [], None
        for i in order + [None]:
            it = items[i] if i is not None else None
            anchor = it is None or is_anchor(it) or not coords(it)
            if anchor:
                if seg:
                    end_pt = coords(it) if it is not None else None
                    best = best_order(last_anchor_pt, [(j, coords(items[j])) for j in seg], end_pt)
                    new.extend(j for j, _ in best)
                    seg = []
                if it is not None:
                    new.append(i)
                    if coords(it):
                        last_anchor_pt = coords(it)
            else:
                seg.append(i)
                if last_anchor_pt is None and not new:
                    pass
        # keep time slots in place: the k-th item gets the k-th original time
        times = [items[i].get("time") for i in order]
        reordered = [dict(items[i]) for i in new]
        for k, it in enumerate(reordered):
            if times[k] is not None:
                it["time"] = times[k]
        items_out = reordered
    else:
        items_out = [dict(x) for x in items]
    after_km = path_km([coords(x) for x in items_out if coords(x)])

    for k in range(len(items_out) - 1):
        a, b = items_out[k], items_out[k + 1]
        pa, pb = coords(a), coords(b)
        if not (pa and pb):
            continue
        # luggage: heading to the airport, checking in on day 1, or checking out on the last day
        first_hotel = b.get("category") == "hotel" and not any(
            x.get("category") == "hotel" for x in items_out[:k + 1])
        luggage = b.get("category") == "flight" or (first_hotel and day.get("day") == 1) \
            or (a.get("category") == "hotel" and is_last)
        leg_city = b.get("city") or city
        if day.get("metro") is False:
            leg_city = ""
        a["to_next"] = choose_mode(road_km(pa, pb), country, leg_city, hour_of(b.get("time")), party, small_kids,
                                   seniors, pace, luggage, lang)
    return items_out, round(before_km, 1), round(after_km, 1)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("trip")
    p.add_argument("--reorder", action="store_true", help="Reorder free stops to the shortest route")
    p.add_argument("--write", action="store_true", help="Write results back into trip.json")
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    trip = load_trip(a.trip)
    meta = trip["meta"]
    lang = meta["language"]
    cfile = DATA_DIR / "countries" / f"{meta['destination_country'].upper()}.json"
    country = load_json(cfile) if cfile.exists() else None
    if not country:
        print(f"note: no {cfile.name}; transport costs unknown, modes still suggested", file=sys.stderr)
    report = []
    last_day = max((d["day"] for d in trip.get("itinerary", [])), default=None)
    for day in trip.get("itinerary", []):
        n_coords = sum(1 for it in day["items"] if coords(it))
        if n_coords < 2:
            report.append({"day": day["day"], "skipped": "fewer than 2 items with lat/lng"})
            continue
        last = day["day"] == last_day
        items_out, before, after = plan_day(day, country, meta, lang, a.reorder, last)
        _, _, best = plan_day(day, country, meta, lang, True, last)
        report.append({"day": day["day"], "km_now": before, "km_best_order": best,
                       "zigzag": before > best * 1.25 and before - best > 2,
                       "order": [it.get("name") for it in items_out],
                       "legs": [{"from": it.get("name"), **it["to_next"]} for it in items_out if it.get("to_next")]})
        if a.write:
            day["items"] = items_out
    if a.write:
        # write back the raw JSON (not the normalised copy) to keep the user's file faithful
        raw = load_json(a.trip)
        for day_raw, day_new in zip(raw.get("itinerary", []), trip.get("itinerary", [])):
            day_raw["items"] = day_new["items"]
        with open(a.trip, "w", encoding="utf-8") as f:
            json.dump(raw, f, ensure_ascii=False, indent=2)
    if a.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    for r in report:
        if "skipped" in r:
            print(f"Day {r['day']}: skipped ({r['skipped']})")
            continue
        flag = "  ⚠️ zig-zag: reorder with --reorder" if r["zigzag"] else ""
        print(f"\nDay {r['day']}: {r['km_now']} km now · {r['km_best_order']} km in the best order{flag}")
        for leg in r["legs"]:
            label = MODE_LABEL[leg["mode"]][lang] + (f" ({leg['app']})" if leg.get("app") else "")
            cost = f" · ~{leg['cost_local']:,}" if leg.get("cost_local") else ""
            mins = f" · {leg['minutes']} min" if leg.get("minutes") else ""
            print(f"  {leg['from'][:38]:<38} → {label} {leg['km']} km{mins}{cost} — {leg['reason']}")


if __name__ == "__main__":
    main()
