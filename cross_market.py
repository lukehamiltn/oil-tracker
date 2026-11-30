"""
Across markets (the homepage): every market side by side. This module only
works out the numbers; home_sections.py draws them.

  The week across markets  how each market moved, the biggest story in each
          market's news, and every Fed decision, OPEC+ decision and news spike
          that week with how all the markets moved after it
  Shared stories  recent events after which two or more markets made big
          moves, each against how that market USUALLY moved after the same
          kind of event (only events before it: no hindsight)
  Moving together?  how closely each pair of markets has moved together over
          the last 6 months, against their usual relationship since 2007
  Coming up  the scheduled events of the next two weeks, and how much each
          market usually moves on the day of events like them

SPEED: all of this is worked out every 3 hours by the news workflow and saved
to news_data/home_snapshot.json (`python cross_market.py snapshot`), so the
homepage opens instantly. If the file is missing or more than a day old, the
homepage works it out itself (slower).

Also the combined Saturday summary that alerts.py --all --weekly sends.

"A big move" = a 5-trading-day move larger than 3 in 4 ordinary weeks in that
market (the top quarter, ignoring direction), so natural gas, which swings far
more than the dollar, is judged against its own normal.

Moves are measured like everywhere else on the site (recap.actual_move): from
the close before the event over the next 5 trading days, on the official
prices carried up to today with futures (live_prices.extend). "Usually" is
the typical (median) move: gas spot prices have rare huge jumps that would
swamp an average.
"""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

import event_study as es
import fed_events as fed
import gas_storage as gs
import inventory_events as inv
import live_prices
import markets as mk
import mediacloud_news
import news
import recap
import upcoming

# key: (name on the page, short name in messages)
MARKETS = {"BRENT": ("Oil (Brent)", "Oil"), "NATGAS": ("Gas (Henry Hub)", "Gas"),
           "GOLD": ("Gold", "Gold"), "WHEAT": ("Wheat", "Wheat"), "DOLLAR": ("U.S. dollar", "Dollar")}
NEWS = {"oil": "Oil", "gas": "Gas", "gold": "Gold", "wheat": "Wheat"}     # whose news a spike was in
HORIZON = recap.HORIZON
BIG_SHARE = 0.75          # a "big move" is bigger than this share of ordinary weeks
SINCE = "2007-01-01"      # history for "usual" relationships (all four markets have data)
WINDOW_WEEKS = 26         # "lately" for Moving together = the last 6 months
RECENT_MONTHS = 6         # events kept in the snapshot
PAIRS = [("BRENT", "NATGAS"), ("BRENT", "GOLD"), ("BRENT", "WHEAT"), ("BRENT", "DOLLAR"),
         ("NATGAS", "GOLD"), ("NATGAS", "DOLLAR"), ("GOLD", "DOLLAR"), ("GOLD", "WHEAT"), ("WHEAT", "DOLLAR")]
SNAPSHOT_PATH = Path(__file__).parent / "news_data" / "home_snapshot.json"
SNAPSHOT_MAX_AGE = pd.Timedelta(hours=24)

# Scheduled events for the calendar: kind -> (title, time ET, what it is)
SCHEDULED = {
    "inventory": ("EIA weekly petroleum report", "10:30",
                  "U.S. crude oil stocks: a bigger draw or build than normal moves oil"),
    "storage": ("EIA natural gas storage report", "10:30",
                "U.S. gas in storage: a bigger withdrawal or injection than normal moves gas"),
    "fed": ("Fed rate decision", "14:00", "The Federal Reserve sets U.S. interest rates"),
    "opec": ("OPEC+ meeting", "", "The oil producers' group decides how much to pump"),
    "wasde": ("USDA WASDE crop report", "12:00", "The USDA's monthly world crop supply and demand estimates"),
}
SHAKE_SINCE = "2010-01-01"    # event days used for "how much markets move on the day"


# Data -------------------------------------------------------------------------
def load_events() -> pd.DataFrame:
    """Every Fed rate change, OPEC+ decision and news spike (every market's
    topics), one row each: date (reactions are measured from the close
    before it), day (when it happened), key (kind + category, for finding
    past events of the same kind), label, detail and whose news it was."""
    rows = []
    try:
        for _, e in fed.build_events(fed.load_fed()).iterrows():
            rows.append({"date": e["date"], "day": e["date"], "key": f"fed:{e['decision']}",
                         "label": f"Fed: {fed.LABELS[e['decision']].lower()}", "detail": e["description"],
                         "home": "all"})
    except Exception as error:
        print(f"Fed decisions unavailable: {error!r}")
    try:
        for _, e in es.load_events().iterrows():
            rows.append({"date": e["date"], "day": e["date"], "key": f"opec:{e['decision']}",
                         "label": f"OPEC+ decision: {es.LABELS[e['decision']].lower()}",
                         "detail": e["description"], "home": "oil"})
    except Exception as error:
        print(f"OPEC+ decisions unavailable: {error!r}")
    for home, timelines in news_timelines().items():
        if timelines.empty:
            continue
        for _, e in news.all_spikes(timelines).iterrows():
            rows.append({"date": e["date"], "day": e["spike_day"], "key": f"news:{e['topic']}",
                         "label": news.topic_info(e["topic"]).get("label", e["topic"]) + " (news spike)",
                         "detail": e["description"], "home": home})
    events = pd.DataFrame(rows)
    events["date"] = pd.to_datetime(events["date"])
    events["day"] = pd.to_datetime(events["day"])
    return events.sort_values("day").reset_index(drop=True)


def news_timelines() -> dict[str, pd.DataFrame]:
    return {"oil": news.load_worldwide(),
            "gas": mediacloud_news.load(mediacloud_news.GAS_PATH),
            "gold": mediacloud_news.load(mediacloud_news.GOLD_PATH),
            "wheat": mediacloud_news.load(mediacloud_news.WHEAT_PATH)}


def build(download: bool = False) -> dict:
    """Official prices, every event, and how each market reacted to each past
    event. With `download`, refreshes prices and the event data first."""
    if download:
        import fetch_prices
        for job in (fetch_prices.main, fed.download_fed, inv.download_inventories, gs.download_storage):
            try:
                job()
            except Exception as error:
                print(f"Download failed, using saved data: {error}")
    prices = {m: es.load_prices(m) for m in MARKETS}
    prices = {m: p for m, p in prices.items() if len(p)}
    events = load_events()
    return {
        "prices": prices,
        "events": events,
        "react": {m: es.compute_results(p, events)[0] for m, p in prices.items()},
        "big": {m: float((p[p.index >= SINCE].pct_change(HORIZON, fill_method=None).abs() * 100).quantile(BIG_SHARE))
                for m, p in prices.items()},
        "timelines": news_timelines(),
    }


def extended(data: dict) -> dict[str, pd.Series]:
    """The official prices carried up to today with futures closes (fetched
    side by side: one at a time takes several seconds)."""
    def one(item):
        m, p = item
        try:
            return m, live_prices.extend(p, m)[0]
        except Exception:
            return m, p
    with ThreadPoolExecutor(max_workers=len(data["prices"]) or 1) as pool:
        return dict(pool.map(one, data["prices"].items()))


def score(data: dict, prices: dict, events: pd.DataFrame) -> list[dict]:
    """For each event, every market's move in the week after it, whether that
    was a big move, and how the market usually moved after past events of
    the same kind (strictly before this one)."""
    out = []
    for _, e in events.iterrows():
        cells = {}
        for m in MARKETS:
            if m not in prices:
                continue
            move, days = recap.actual_move(prices[m], e["date"])
            past = data["react"][m]
            if not past.empty:
                past = past.loc[(past["key"] == e["key"]) & (past["date"] < e["date"]), f"day_{HORIZON}_pct"].dropna()
            cells[m] = {"move": None if move is None else round(float(move), 2), "days": int(days),
                        "big": bool(move is not None and abs(move) >= data["big"][m]),
                        "usual": round(float(past.median()), 2) if len(past) >= mk.MIN_EVENTS else None,
                        "n": int(len(past))}
        out.append({"day": e["day"].strftime("%Y-%m-%d"), "key": e["key"], "label": e["label"],
                    "detail": str(e["detail"]), "home": e["home"], "cells": cells,
                    "moved": sum(c["big"] for c in cells.values())})
    return out


def weekly_returns(prices: dict) -> pd.DataFrame:
    """Friday-to-Friday % changes for weeks when every market has a price.
    Weekly, not daily: Brent's official price is a London close and the
    others are New York closes, so the same news can land on different days.
    The most extreme 1% of weeks each way are capped (gas spot prices have
    freak cold-day weeks that would otherwise decide the answer)."""
    w = pd.DataFrame({m: prices[m] for m in MARKETS if m in prices}).resample("W-FRI").last()
    r = (w.pct_change(fill_method=None) * 100).dropna()
    r = r[r.index >= SINCE]
    return r.clip(r.quantile(0.01), r.quantile(0.99), axis=1)


def together(prices: dict) -> tuple[pd.DataFrame, dict]:
    """For each pair: correlation over the last WINDOW_WEEKS against its usual
    range since 2007. Returns (table, {pair name: rolling correlation series})."""
    r = weekly_returns(prices)
    rows, series = [], {}
    for a, b in PAIRS:
        if a not in r or b not in r:
            continue
        rolling = r[a].rolling(WINDOW_WEEKS).corr(r[b]).dropna()
        if rolling.empty:
            continue
        now, low, mid, high = rolling.iloc[-1], rolling.quantile(0.1), rolling.median(), rolling.quantile(0.9)
        status = "closer" if now > high else "apart" if now < low else "normal"
        name = pair_name(a, b)
        rows.append({"name": name, "now": round(float(now), 3), "usual": round(float(mid), 3),
                     "low": round(float(low), 3), "high": round(float(high), 3), "status": status,
                     "week": rolling.index[-1].strftime("%Y-%m-%d")})
        series[name] = rolling.round(3)
    return pd.DataFrame(rows), series


def pair_name(a: str, b: str) -> str:
    return f"{MARKETS[a][1]} & {MARKETS[b][1].lower()}"


def link_words(c: float) -> str:
    """A correlation in plain words."""
    if c >= 0.5:
        return "move together closely"
    if c >= 0.2:
        return "tend to move together"
    if c > -0.2:
        return "move mostly independently"
    if c > -0.5:
        return "tend to move opposite ways"
    return "move opposite ways closely"


def top_stories(timelines: dict, monday: pd.Timestamp, friday: pd.Timestamp) -> list[dict]:
    """The most covered topic in each market's news that week."""
    out = []
    for home, t in timelines.items():
        topics = recap.topic_week(t, monday, friday) if not t.empty else pd.DataFrame()
        if not topics.empty:
            top = topics.iloc[0]
            out.append({"home": home, "label": top["label"], "ratio": round(float(top["ratio"]), 2),
                        "articles": int(top["articles"])})
    return out


# Coming up --------------------------------------------------------------------
def past_dates(kind: str) -> pd.DatetimeIndex:
    """Every past day an event of this kind happened."""
    if kind == "inventory":
        dates = inv.build_events(inv.load_inventories())["date"]
    elif kind == "storage":
        dates = gs.build_events(gs.load_storage())["date"]
    elif kind == "fed":
        dates = fed.build_events(fed.load_fed())["date"]
    elif kind == "opec":
        dates = es.load_events()["date"]
    elif kind == "wasde":
        import wasde
        dates = wasde.load_dates()
    else:
        return pd.DatetimeIndex([])
    dates = pd.DatetimeIndex(pd.to_datetime(dates))
    return dates[dates >= SHAKE_SINCE]


def shake(prices: dict, kind: str) -> dict:
    """{market: typical size of the move around event days, and the same for
    any 2 days}: from the close before the event to the close the day AFTER,
    ignoring direction. Two days, not one, because several official prices
    are set before the day's announcements: Brent is assessed in London, the
    dollar index at noon, and spot gas trades mostly in the morning, while
    the EIA reports come out at 10:30am, the USDA's at noon and the Fed's at
    2pm New York time. The next day's price always includes them."""
    try:
        dates = pd.DatetimeIndex(past_dates(kind))
    except Exception as error:
        print(f"Past {kind} dates unavailable: {error!r}")
        return {}
    out = {}
    for m, p in prices.items():
        p = p[p.index >= SHAKE_SINCE]
        values = p.to_numpy(dtype=float)
        base = p.index.searchsorted(dates) - 1               # the close before the event
        base = base[(base >= 0) & (base + 2 < len(values))]
        if len(base) < mk.MIN_EVENTS:
            continue
        moves = abs(values[base + 2] / values[base] - 1) * 100
        normal = (p.pct_change(2, fill_method=None).abs() * 100).median()
        out[m] = {"event": round(float(pd.Series(moves).median()), 2), "normal": round(float(normal), 2),
                  "n": int(len(base)), "label": MARKETS[m][0]}
    return out


def calendar(prices: dict, today: pd.Timestamp, days: int = 14) -> list[dict]:
    """Scheduled events from today: everything in the next `days` days, plus
    the next one of each kind even if it's further off."""
    rows = [{"date": d, "kind": "inventory"} for d in upcoming.eia_dates(today, weeks=4)]
    rows += [{"date": d, "kind": "storage"} for d in gs.next_reports(today, n=4)]
    scheduled = upcoming.load_scheduled()
    for _, r in scheduled[scheduled["date"] >= today].iterrows():
        if r["kind"] in SCHEDULED:
            rows.append({"date": r["date"], "kind": r["kind"], "time": str(r["time_et"]), "note": str(r["note"])})
    if not rows:
        return []
    t = pd.DataFrame(rows).sort_values("date")
    t = t[(t["date"] <= today + pd.Timedelta(days=days)) | ~t.duplicated("kind")]
    shakes = {kind: shake(prices, kind) for kind in t["kind"].unique()}
    out = []
    for _, r in t.iterrows():
        title, time, what = SCHEDULED[r["kind"]]
        note = r.get("note") if isinstance(r.get("note"), str) and r.get("note") else what
        out.append({"date": r["date"].strftime("%Y-%m-%d"), "kind": r["kind"], "title": title,
                    "time": r.get("time") if isinstance(r.get("time"), str) and r.get("time") else time,
                    "note": note, "shake": shakes[r["kind"]]})
    return out


# The snapshot -----------------------------------------------------------------------
def snapshot(data: dict | None = None) -> dict:
    """Everything the homepage shows, worked out now."""
    data = data or build()
    prices = extended(data)
    today = pd.Timestamp.now(tz=live_prices.MARKET_TZ).tz_localize(None).normalize()
    recent = data["events"][data["events"]["day"] >= today - pd.DateOffset(months=RECENT_MONTHS)]
    table, series = together(prices)
    return {
        "generated": pd.Timestamp.now(tz="UTC").isoformat(),
        "big": data["big"],
        "events": score(data, prices, recent),
        "stories": {monday.strftime("%Y-%m-%d"): top_stories(data["timelines"], monday, friday)
                    for monday, friday in recap.weeks(8)},
        "together": table.to_dict("records"),
        "together_series": {name: {"x": s.index.strftime("%Y-%m-%d").tolist(), "y": s.tolist()}
                            for name, s in series.items()},
        "calendar": calendar(prices, today),
    }


def save_snapshot(path: Path = SNAPSHOT_PATH) -> None:
    snap = snapshot(build(download=True))
    path.write_text(json.dumps(snap, separators=(",", ":")), encoding="utf-8")
    print(f"Saved {path.name}: {len(snap['events'])} events, {len(snap['calendar'])} coming up")


def load_snapshot(path: Path = SNAPSHOT_PATH) -> dict | None:
    """The saved snapshot, or None if it's missing or more than a day old."""
    try:
        snap = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    age = pd.Timestamp.now(tz="UTC") - pd.Timestamp(snap["generated"])
    return snap if age <= SNAPSHOT_MAX_AGE else None


# The Saturday summary (alerts.py --all --weekly) -------------------------------------
def weekly_message(data: dict) -> tuple[str, str]:
    """(title, message) summing up the week that just finished in every market."""
    monday, friday = recap.weeks(1)[0]
    prices = extended(data)
    moves = []
    for m, (_, short) in MARKETS.items():
        move = recap.week_move(live_prices.daily_closes(m), monday, friday)
        if move is not None:
            moves.append(f"{short} {move:+.1f}%")
    title = f"Markets, week of {monday:%b} {monday.day}–{friday:%b} {friday.day}" + (
        ": " + ", ".join(moves[:3]) if moves else "")
    lines = []
    if moves:
        lines.append("Week: " + ", ".join(moves) + ".")
    tops = [f"{NEWS[s['home']]}: {s['label']} ({s['ratio']:.1f}x normal)"
            for s in top_stories(data["timelines"], monday, friday)]
    if tops:
        lines.append("Biggest stories. " + "; ".join(tops) + ".")
    events = data["events"]
    events = events[(events["day"] >= monday) & (events["day"] <= friday)]
    for e in score(data, prices, events):
        after = ", ".join(f"{MARKETS[m][1]} {c['move']:+.1f}%" + ("!" if c["big"] else "")
                          for m, c in e["cells"].items() if c["move"] is not None)
        lines.append(f"{pd.Timestamp(e['day']):%a}: {e['label']}" + (f": {after} since" if after else "") + ".")
    if len(events):
        lines.append("(! = a big move for that market.)")
    try:
        table, _ = together(prices)
        for _, r in table[table["status"] != "normal"].iterrows():
            lines.append(f"{r['name']}: {'more' if r['status'] == 'closer' else 'less'} in step than usual "
                         f"({r['now']:+.2f} over 6 months, usually {r['usual']:+.2f}).")
    except Exception as error:
        print(f"Moving together unavailable: {error!r}")
    lines.append("History, not a forecast.")
    return title, "\n".join(lines)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "snapshot":
        save_snapshot()
    else:
        print("Usage: python cross_market.py snapshot")
