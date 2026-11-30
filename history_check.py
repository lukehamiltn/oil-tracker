"""
"Does history help?" - the site's main idea, scored.

Every page says: when news like this happened before, here's what the market
did next. This checks that claim on every news spike and scheduled event
since 2015, in every market: for each one, what did the past events of the
same kind (strictly BEFORE it) say about the next week, and did the market
then go that way?

  oil   Brent after oil news spikes, OPEC+ decisions, Fed rate changes and
        big EIA inventory surprises (the largest fifth each way)
  gas   Henry Hub after gas news spikes and every weekly storage report
  gold  gold after gold news spikes and Fed rate changes
  wheat wheat after wheat news spikes and USDA WASDE reports

"History said" is the average past move (the typical, median move for gas, as
on the gas site), from at least mk.MIN_EVENTS past events. It's also labelled
the way the site labels it at the time ("strong pattern", "could be noise"...),
so we can see whether the site's confidence labels mean anything.

Two yardsticks, no hindsight in either:
  - a coin flip: right half the time
  - "always guess the usual direction": the direction the market's ordinary
    weeks had mostly gone before that day (for most markets, always "up")

Saved to news_data/history_check.csv by `python history_check.py save` (the
news workflow, every 3 hours), so the page opens instantly.
"""

import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import event_study as es
import fed_events as fed
import gas_storage as gs
import inventory_events as inv
import markets as mk
import mediacloud_news
import news
import wasde

HORIZON = 5
START = "2015-01-01"
PATH = Path(__file__).parent / "news_data" / "history_check.csv"
MARKET_NAMES = {"oil": "Oil (Brent)", "gas": "Natural gas (Henry Hub)", "gold": "Gold", "wheat": "Wheat"}
KIND_NAMES = {"news": "News spikes", "opec": "OPEC+ decisions", "fed": "Fed rate changes",
              "inventory": "Big EIA oil surprises", "storage": "Gas storage reports",
              "wasde": "USDA WASDE reports"}


def event_sets() -> dict:
    """{market: (price key, centre, sig centre, {kind: (events, category column)})}."""
    def spikes(timelines):
        return news.all_spikes(timelines) if not timelines.empty else pd.DataFrame()
    inventory = inv.build_events(inv.load_inventories())
    decisions = fed.build_events(fed.load_fed())
    return {
        "oil": ("BRENT", "mean", "both", {
            "news": (spikes(news.load_worldwide()), "topic"),
            "opec": (es.load_events(), "decision"),
            "fed": (decisions, "decision"),
            "inventory": (inventory[inventory["category"].isin(["big_draw", "big_build"])], "category")}),
        "gas": ("NATGAS", "median", "median", {
            "news": (spikes(mediacloud_news.load(mediacloud_news.GAS_PATH)), "topic"),
            "storage": (gs.build_events(gs.load_storage()), "category")}),
        "gold": ("GOLD", "mean", "both", {
            "news": (spikes(mediacloud_news.load(mediacloud_news.GOLD_PATH)), "topic"),
            "fed": (decisions, "decision")}),
        "wheat": ("WHEAT", "mean", "both", {
            "news": (spikes(mediacloud_news.load(mediacloud_news.WHEAT_PATH)), "topic"),
            "wasde": (wasde.build_events(), "category")}),
    }


def usual_direction(prices: pd.Series, dates: pd.DatetimeIndex) -> np.ndarray:
    """For each date: +1 if the market's ordinary 5-day moves before it were
    mostly up, else -1 (the 'always guess the usual direction' yardstick)."""
    week = prices.pct_change(HORIZON, fill_method=None)
    up_share = (week > 0).astype(float).where(week.notna()).expanding().mean()
    known = up_share.reindex(dates, method="ffill")
    return np.where(known.fillna(0.5).values >= 0.5, 1, -1)


def score_all() -> pd.DataFrame:
    """One row per event since 2015 where history had something to say."""
    rows = []
    for market, (key, center, sig_center, kinds) in event_sets().items():
        prices = es.load_prices(key)
        if prices.empty:
            continue
        sig = mk.Significance({key: prices}, center=sig_center)
        for kind, (events, col) in kinds.items():
            if events.empty:
                continue
            results, _ = es.compute_results(prices, events)
            if results.empty:
                continue
            results = results.sort_values("date").reset_index(drop=True)
            usual = usual_direction(prices, pd.DatetimeIndex(results["date"]))
            for i, e in results.iterrows():
                if e["date"] < pd.Timestamp(START) or pd.isna(e[f"day_{HORIZON}_pct"]):
                    continue
                past = results.loc[(results[col] == e[col]) & (results["date"] < e["date"]),
                                   f"day_{HORIZON}_pct"].dropna()
                if len(past) < mk.MIN_EVENTS:
                    continue
                said = past.median() if center == "median" else past.mean()
                actual = e[f"day_{HORIZON}_pct"]
                if said == 0 or actual == 0:
                    continue
                rows.append({"market": market, "kind": kind, "category": e[col], "date": e["date"],
                             "said": round(float(said), 3), "n_past": len(past),
                             "verdict": sig.check(key, HORIZON, past),
                             "actual": round(float(actual), 3),
                             "right": bool((said > 0) == (actual > 0)),
                             "usual_right": bool((usual[i] > 0) == (actual > 0))})
    return pd.DataFrame(rows)


def save(path: Path = PATH) -> None:
    table = score_all()
    table.to_csv(path, index=False, date_format="%Y-%m-%d")
    print(f"Saved {len(table):,} scored events to {path.name}")


def load(path: Path = PATH) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame()
    return pd.read_csv(path, parse_dates=["date"])


def luck_p(hits: int, n: int, rate: float = 0.5) -> float:
    """Chance of doing at least this well by luck at `rate` (normal approximation
    to the binomial, with continuity correction)."""
    if n == 0:
        return float("nan")
    z = (hits - 0.5 - n * rate) / math.sqrt(n * rate * (1 - rate))
    return 0.5 * math.erfc(z / math.sqrt(2))


def summary(t: pd.DataFrame) -> dict:
    n = len(t)
    hits = int(t["right"].sum())
    return {"n": n, "hits": hits, "rate": hits / n if n else float("nan"),
            "usual_rate": t["usual_right"].mean() if n else float("nan"),
            "p": luck_p(hits, n)}


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "save":
        save()
    else:
        t = score_all()
        print(summary(t))
        for (m, k), g in t.groupby(["market", "kind"]):
            s = summary(g)
            print(f"{m:5} {k:10} {s['hits']:4}/{s['n']:<4} {s['rate']:.0%}  usual-direction {s['usual_rate']:.0%}  p={s['p']:.3f}")
        for v, g in t.groupby("verdict"):
            s = summary(g)
            print(f"{v:9} {s['hits']}/{s['n']} {s['rate']:.0%} usual {s['usual_rate']:.0%}")
