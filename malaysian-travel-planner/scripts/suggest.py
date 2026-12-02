#!/usr/bin/env python3
""""I want to travel in Feb, Mar or Apr" -> the best dates, the dates to avoid, and a budget.

Combines, for every possible departure day in the requested months:
  * annual leave needed (the user's state, weekends, holidays, replacement days)
  * fare pressure with dated reasons (school holidays, festivals, long weekends, destination peaks)
  * how good the destination's weather/season is (data/countries/<CC>.json, 1-5 per month)
  * an RM budget estimate (flights scaled by fare pressure + daily costs + hotel)

  python suggest.py --state SGR --country JP --months 2,3,4 --year 2027 --days 5 --leave 3 --lang zh
  python suggest.py --state PNG --country KR --months 3,4 --days 6 --leave 3 --adults 2 --children 1 \\
                    --muslim --family --tier mid --rate 0.00306 --json
  python suggest.py budget --country JP --days 5 --tier mid --adults 2 --rate 0.029 --pressure high --lang zh

Everything here is an ESTIMATE MODEL, shown with its formula; always tell users to check live fares.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import date, timedelta

import holidays as H
from common import DATA_DIR, IMPACT_LABELS, L, WEEKDAYS, fmt_money, load_json, pick

FARE_MULTIPLIER = {"low": 1.0, "medium": 1.15, "high": 1.35, "very_high": 1.6}
CHILD_FARE_RATIO = 0.75   # typical child fare vs adult (varies by airline; estimate)
CHILD_SPEND_RATIO = 0.7   # child daily food/transport/tickets vs adult (estimate)
SEASON_EMOJI = {1: "⛔", 2: "🌧️", 3: "🙂", 4: "👍", 5: "🌟"}
LEVEL_EMOJI = {"low": "🟢", "medium": "🟡", "high": "🟠", "very_high": "🔴"}

T = {
    "rec": {"zh": "推荐日期", "en": "Recommended dates", "ms": "Tarikh disyorkan"},
    "avoid": {"zh": "尽量避开", "en": "Avoid if you can", "ms": "Elakkan jika boleh"},
    "season": {"zh": "季节", "en": "Season", "ms": "Musim"},
    "budget": {"zh": "预算估算（每人）", "en": "Budget estimate (per person)", "ms": "Anggaran bajet (seorang)"},
    "calendar": {"zh": "出发日价格日历", "en": "Departure-day price calendar", "ms": "Kalendar harga hari berlepas"},
    "formula": {"zh": "估算方法：机票 = 平常价中位数 × 价格压力倍数（低 1.0 / 中 1.15 / 高 1.35 / 非常高 1.6）；"
                      "每日花费和酒店用当地平均价 × 汇率。只是估算，订票前请查实时价格。",
                "en": "Model: flight = normal-week median fare × pressure multiplier (low 1.0 / medium 1.15 / high 1.35 / "
                      "very high 1.6); daily costs and hotel from local averages × FX. Estimate only: check live fares.",
                "ms": "Model: tiket = tambang biasa × pengganda tekanan (1.0/1.15/1.35/1.6); kos harian & hotel × kadar "
                      "tukaran. Anggaran sahaja."},
    "no_data": {"zh": "没有这个国家的季节/预算资料，只用大马假期来算。",
                "en": "No season/budget data for this country; ranking uses Malaysian holidays only.",
                "ms": "Tiada data musim/bajet untuk negara ini."},
}


def t(key, lang):
    return T[key].get(lang) or T[key]["en"]


def load_country(cc: str | None) -> dict | None:
    if not cc:
        return None
    p = DATA_DIR / "countries" / f"{cc.upper()}.json"
    return load_json(p) if p.exists() else None


def season_for(country: dict | None, a: date, b: date, lang: str):
    """Average 1-5 rating over the trip days, plus the reasons for the months touched."""
    if not country or "seasons" not in country:
        return None, []
    ratings, months = [], []
    cur = a
    while cur <= b:
        s = country["seasons"].get(str(cur.month))
        if s:
            ratings.append(s["rating"])
            if cur.month not in [m for m, _ in months]:
                months.append((cur.month, s))
        cur += timedelta(days=1)
    if not ratings:
        return None, []
    return round(sum(ratings) / len(ratings), 2), [
        {"month": m, "rating": s["rating"], "reason": pick(s, lang)} for m, s in months]


# ---------------------------------------------------------------------------
# Budget model
# ---------------------------------------------------------------------------
def estimate_budget(country: dict, days: int, tier: str, adults: int, children: int, rate: float | None,
                    pressure: str = "low", cabin: str = "lcc", lang: str = "zh") -> dict | None:
    """Per-trip estimate in RM (if rate) using the country file; returns trip.json-style budget lines."""
    if not country:
        return None
    fares = country.get("fare_ballpark_myr") or {}
    rng = fares.get(f"{cabin}_return") or fares.get("fsc_return") or fares.get("lcc_return")
    mult = FARE_MULTIPLIER.get(pressure, 1.0)
    nights = max(days - 1, 1)
    pax = adults + children
    rooms = max(1, math.ceil(pax / (3 if children else 2)))
    daily = country.get("daily_cost_local", {}).get(tier, {})
    daily_sum = sum(v for v in daily.values() if isinstance(v, (int, float)) and not isinstance(v, bool))
    hotel = country.get("hotel_per_night_local", {}).get(tier)
    lines = []
    lo_total = hi_total = 0.0
    if rng:
        lo, hi = rng[0] * mult, rng[1] * mult
        mid = (lo + hi) / 2
        lines.append({"category": "flight", "item": f"{cabin.upper()} return (estimate)", "amount": round(mid),
                      "currency": "MYR", "qty": 1, "per": "adult",
                      "notes": f"RM {rng[0]:,.0f}-{rng[1]:,.0f} × {mult} ({L(pressure, lang, IMPACT_LABELS)})"})
        lo_total += lo * adults + lo * CHILD_FARE_RATIO * children
        hi_total += hi * adults + hi * CHILD_FARE_RATIO * children
        if children:
            lines.append({"category": "flight", "item": "Child fare (estimate)", "amount": round(mid * CHILD_FARE_RATIO),
                          "currency": "MYR", "qty": 1, "per": "child", "notes": f"~{int(CHILD_FARE_RATIO * 100)}% of adult"})
    if hotel:
        lines.append({"category": "hotel", "item": f"Hotel ({tier}), {rooms} room(s)", "amount": hotel,
                      "currency": "local", "qty": nights * rooms, "per": "group",
                      "notes": f"{nights} night(s) × {rooms} room(s)"})
    for k, v in daily.items():
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            continue
        cat = {"food": "food", "transport": "transport", "activities": "attraction"}.get(k, "other")
        lines.append({"category": cat, "item": f"{k} ({tier})", "amount": v, "currency": "local", "qty": days,
                      "per": "adult", "notes": "per day"})
        if children:
            lines.append({"category": cat, "item": f"{k} ({tier}, child)", "amount": round(v * CHILD_SPEND_RATIO),
                          "currency": "local", "qty": days, "per": "child", "notes": "per day (~70% of adult)"})
    out = {"lines": lines, "tier": tier, "pressure": pressure, "multiplier": mult}
    if rate:
        local_total = (hotel or 0) * nights * rooms + daily_sum * days * (adults + CHILD_SPEND_RATIO * children)
        lo_total += local_total * rate
        hi_total += local_total * rate
        out["group_myr"] = [round(lo_total), round(hi_total)]
        out["per_person_myr"] = [round(lo_total / pax), round(hi_total / pax)]
    return out


# ---------------------------------------------------------------------------
# Window ranking
# ---------------------------------------------------------------------------
def month_range(months: list[int], year: int) -> tuple[date, date]:
    first = date(year, months[0], 1)
    last_m = months[-1]
    last_y = year + (1 if last_m < months[0] else 0)
    nxt = date(last_y + (last_m == 12), last_m % 12 + 1, 1)
    return first, nxt - timedelta(days=1)


def default_year(first_month: int, today: date) -> int:
    return today.year if first_month >= today.month else today.year + 1


def score_window(w: dict, season_avg: float | None) -> float:
    s = 0.0
    if season_avg is not None:
        s += season_avg * 2.0
    s -= w["price_score"]
    s -= 0.6 * w["leave_needed"]
    s -= 2.0 * w.get("muslim_conflict", 0)
    s -= 0.7 * w.get("school_days_missed", 0)
    return round(s, 2)


def suggest(state: str, country_code: str | None, months: list[int], year: int, days: int, leave: int | None,
            lang: str, muslim=False, family=False, top=3, today: date | None = None):
    hdata, peaks = H.load_data()
    cal = H.StateCalendar(hdata, H.resolve_state(state, hdata["states"]))
    country = load_country(country_code)
    frm, to = month_range(months, year)
    frm = max(frm, (today or date.today()) + timedelta(days=1))
    everything, cands, calendar = [], [], []
    cur = frm
    while cur <= to:
        a, b = cur, cur + timedelta(days=days - 1)
        w = H.analyse(cal, peaks, country_code, a, b, lang, muslim=muslim, family=family)
        s_avg, s_reasons = season_for(country, a, b, lang)
        w["season_avg"], w["season"] = s_avg, s_reasons
        w["score"] = score_window(w, s_avg)
        calendar.append({"date": a.isoformat(), "weekday": WEEKDAYS[lang][a.weekday()], "level": w["price_impact"],
                         "leave": w["leave_needed"], "season": s_avg, "score": w["score"]})
        everything.append(w)
        if leave is None or w["leave_needed"] <= leave:
            cands.append(w)
        cur += timedelta(days=1)

    def pick_distinct(pool, key, n):
        chosen = []
        for w in sorted(pool, key=key):
            if any(d(w["start"]) <= d(c["end"]) and d(c["start"]) <= d(w["end"]) for c in chosen):
                continue
            chosen.append(w)
            if len(chosen) >= n:
                break
        return chosen

    rec = pick_distinct(cands, lambda w: (-w["score"], w["leave_needed"], w["start"]), top)
    bad = [w for w in everything if w["price_score"] >= 4 or (w["season_avg"] is not None and w["season_avg"] < 2.5)
           or w.get("muslim_conflict")]
    avoid = pick_distinct(bad, lambda w: (w["score"], w["start"]), 3)
    return {"country": country_code, "has_country_data": bool(country), "range": [frm.isoformat(), to.isoformat()],
            "days": days, "recommended": rec, "avoid": avoid, "calendar": calendar}


def d(s: str) -> date:
    return date.fromisoformat(s)


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def print_report(res: dict, lang: str, budget_args: dict | None):
    country = load_country(res["country"])
    if not res["has_country_data"]:
        print("ℹ️  " + t("no_data", lang))
    print(f"\n## {t('calendar', lang)} ({res['days']}d)")
    week = []
    for c in res["calendar"]:
        s = SEASON_EMOJI.get(round(c["season"]) if c["season"] else 0, "")
        week.append(f"{c['date'][5:]} {c['weekday'][:3]} {LEVEL_EMOJI[c['level']]}{s} L{c['leave']}")
        if len(week) == 4:
            print("  " + " | ".join(week))
            week = []
    if week:
        print("  " + " | ".join(week))
    print("  🟢 low 🟡 medium 🟠 high 🔴 very high · ⛔🌧️🙂👍🌟 season 1-5 · L = leave days")

    def show(w, i=None):
        head = f"{'#' + str(i) + ' ' if i else ''}{w['start']} → {w['end']}  ·  " \
               f"{L('leave_needed', lang)} {w['leave_needed']} ({', '.join(x[5:] for x in w['leave_dates']) or '-'})  ·  " \
               f"{L('price_impact', lang)} {L(w['price_impact'], lang, IMPACT_LABELS)}"
        if w["season_avg"] is not None:
            head += f"  ·  {t('season', lang)} {w['season_avg']}/5"
        print(head)
        for s in w["season"]:
            print(f"   {SEASON_EMOJI.get(s['rating'], '')} {s['month']}: {s['reason']}")
        for r in w["reasons"] + w["warnings"]:
            print(f"   • {r}")
        if not w["reasons"]:
            print("   • " + {"zh": "没有撞到大马公共假期、学校假期或当地旺季，机票通常是平常价",
                             "en": "No Malaysian public/school holiday or destination peak: fares usually normal",
                             "ms": "Tiada cuti umum/sekolah atau musim puncak: tambang biasa"}[lang])
        if budget_args and country:
            b = estimate_budget(country, res["days"], pressure=w["price_impact"], lang=lang, **budget_args)
            if b and b.get("per_person_myr"):
                lo, hi = b["per_person_myr"]
                print(f"   💰 {t('budget', lang)}: RM {lo:,} – {hi:,}")

    print(f"\n## ✅ {t('rec', lang)}")
    for i, w in enumerate(res["recommended"], 1):
        show(w, i)
    if res["avoid"]:
        print(f"\n## ⚠️ {t('avoid', lang)}")
        for w in res["avoid"]:
            show(w)
    if budget_args:
        print("\nℹ️  " + t("formula", lang))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "budget":
        p = argparse.ArgumentParser(prog="suggest.py budget")
        p.add_argument("budget")
        p.add_argument("--country", required=True)
        p.add_argument("--days", type=int, required=True)
        p.add_argument("--tier", default="mid", choices=["budget", "mid", "comfort"])
        p.add_argument("--adults", type=int, default=1)
        p.add_argument("--children", type=int, default=0)
        p.add_argument("--rate", type=float, help="RM per 1 unit of local currency")
        p.add_argument("--pressure", default="low", choices=list(FARE_MULTIPLIER))
        p.add_argument("--cabin", default="lcc", choices=["lcc", "fsc"])
        p.add_argument("--lang", default="zh", choices=["zh", "en", "ms"])
        a = p.parse_args(argv)
        c = load_country(a.country)
        if not c:
            sys.exit(f"No data/countries/{a.country.upper()}.json")
        print(json.dumps(estimate_budget(c, a.days, a.tier, a.adults, a.children, a.rate, a.pressure, a.cabin, a.lang),
                         ensure_ascii=False, indent=2))
        return

    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--state", required=True)
    p.add_argument("--country", help="ISO code, e.g. JP")
    p.add_argument("--months", required=True, help="e.g. 2,3,4")
    p.add_argument("--year", type=int, help="Year of the first month (default: next time that month comes)")
    p.add_argument("--days", type=int, required=True)
    p.add_argument("--leave", type=int, help="Max annual-leave days")
    p.add_argument("--top", type=int, default=3)
    p.add_argument("--muslim", action="store_true")
    p.add_argument("--family", action="store_true")
    p.add_argument("--tier", choices=["budget", "mid", "comfort"], help="Add an RM budget estimate")
    p.add_argument("--adults", type=int, default=1)
    p.add_argument("--children", type=int, default=0)
    p.add_argument("--rate", type=float, help="RM per 1 unit of local currency (for the budget)")
    p.add_argument("--cabin", default="lcc", choices=["lcc", "fsc"])
    p.add_argument("--lang", default="zh", choices=["zh", "en", "ms"])
    p.add_argument("--json", action="store_true")
    p.add_argument("--today", help=argparse.SUPPRESS)
    a = p.parse_args(argv)
    months = [int(x) for x in a.months.replace(" ", "").split(",") if x]
    if not months or any(not 1 <= m <= 12 for m in months):
        sys.exit("--months must be like 2,3,4")
    today = date.fromisoformat(a.today) if a.today else date.today()
    year = a.year or default_year(months[0], today)
    country = a.country.upper() if a.country else None
    res = suggest(a.state, country, months, year, a.days, a.leave, a.lang, a.muslim, a.family, a.top, today)
    budget_args = None
    if a.tier:
        budget_args = {"tier": a.tier, "adults": a.adults, "children": a.children, "rate": a.rate, "cabin": a.cabin}
        c = load_country(country)
        if c:
            for w in res["recommended"] + res["avoid"]:
                w["budget"] = estimate_budget(c, a.days, pressure=w["price_impact"], lang=a.lang, **budget_args)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    else:
        print_report(res, a.lang, budget_args)


if __name__ == "__main__":
    main()
