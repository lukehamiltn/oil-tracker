"""
Week in review for wheat: how wheat moved each week, what made the wheat
news, and for each event (a USDA WASDE report or a wheat news spike) what
history suggested compared with what actually happened.

Used by the wheat page and by the Saturday summary that
alerts.py --wheat --weekly sends to the wheat alert channel.
"""

import html

import pandas as pd
import streamlit as st

import live_prices
import markets as mk
import news
import recap
import ui
import wasde

MARKET = "WHEAT"
HORIZON = recap.HORIZON         # trading days after each event (one week)


def expectation(results: pd.DataFrame, column: str, category: str, date: pd.Timestamp,
                sig: mk.Significance) -> dict:
    """What past events of the same type (strictly before `date`) suggested for
    wheat's next week: average move, share that rose, count and verdict."""
    if results.empty:
        return {"n": 0}
    past = results[(results[column] == category) & (results["date"] < date)]
    week = past[f"day_{HORIZON}_pct"].dropna()
    if week.empty:
        return {"n": 0}
    return {"n": len(week), "avg": week.mean(), "up": (week > 0).mean(),
            "verdict": sig.check(MARKET, HORIZON, week)}


def events_between(data: dict, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """WASDE reports and wheat news spikes from start to end (inclusive), each
    with what history suggested and what wheat did in the week after."""
    prices, _ = live_prices.extend(data["prices"], MARKET)
    rows = []
    reports = data["wasde"]
    for _, e in reports[(reports["date"] >= start) & (reports["date"] <= end)].iterrows():
        rows.append({"day": e["date"], "kind": "wasde", "category": e["category"],
                     "label": f"USDA WASDE report ({wasde.LABELS[e['category']].lower()})",
                     **expectation(data["wasde_react"][0], "category", e["category"], e["date"], data["sig"])})
    spikes = data["spikes"]
    if not spikes.empty:
        for _, e in spikes[(spikes["date"] >= start) & (spikes["date"] <= end)].iterrows():
            rows.append({"day": e["date"], "kind": "news", "category": e["topic"],
                         "label": news.topic_info(e["topic"]).get("label", e["topic"]) + " (news spike)",
                         **expectation(data["spike_react"][0], "topic", e["topic"], e["date"], data["sig"])})
    if not rows:
        return pd.DataFrame()
    out = pd.DataFrame(rows).sort_values("day")
    moves = [recap.actual_move(prices, day) for day in out["day"]]
    out["actual"] = [m for m, _ in moves]
    out["days"] = [d for _, d in moves]
    out["right_way"] = [
        None if (a is None or d < HORIZON or not n) else bool((a > 0) == (avg > 0))
        for a, d, n, avg in zip(out["actual"], out["days"], out["n"], out.get("avg", pd.Series(0, index=out.index)))]
    return out


def track_record(data: dict, months: int = 12) -> pd.DataFrame:
    """Finished events in the last year where history had something to say."""
    today = pd.Timestamp.now(tz=live_prices.MARKET_TZ).tz_localize(None).normalize()
    events = events_between(data, today - pd.DateOffset(months=months), today)
    if events.empty:
        return events
    return events[events["right_way"].notna()]


def render(data: dict, closes: pd.Series) -> None:
    """The Week in review section. `closes`: recent wheat futures closes."""
    st.subheader("Week in review", anchor=False)
    st.caption("How wheat moved, what made the wheat news, and for each USDA report or news spike what "
               "history suggested compared with what actually happened.")
    weeks = recap.weeks(8)
    today = pd.Timestamp.now(tz=live_prices.MARKET_TZ).tz_localize(None).normalize()
    labels = {i: f"{m:%b} {m.day}–{f:%b} {f.day}" + (" (this week)" if i == 0 and today <= f else "")
              for i, (m, f) in enumerate(weeks)}
    pick = st.selectbox("Week", list(labels), format_func=labels.get, key="wheat_review_week")
    monday, friday = weeks[pick]
    unfinished = today <= friday

    cards = []
    move = recap.week_move(closes, monday, friday)
    if move is not None:
        color = "#1d8a5e" if move >= 0 else "#c43a39"
        cards.append(("Wheat", f'<span style="color:{color}">{move:+.1f}%</span>',
                      "so far this week" if unfinished else "over the week", None))
    reports = data["wasde"]
    report = reports[(reports["date"] >= monday) & (reports["date"] <= friday)]
    if len(report):
        cards.append(("USDA WASDE report", ui.day(report.iloc[-1]["date"], year=False, weekday=True),
                      wasde.LABELS[report.iloc[-1]["category"]], None))
    topics = recap.topic_week(data["timelines"], monday, friday) if not data["timelines"].empty else pd.DataFrame()
    if not topics.empty:
        top = topics.iloc[0]
        cards.append(("Most covered wheat story", top["label"],
                      f"{top['ratio']:.1f}× its normal share of news · {top['articles']:,} stories", None))
    if cards:
        ui.kpi_row(cards, columns=3)

    if len(topics) > 1:
        st.markdown("**What made the wheat news**")
        rows = "".join(
            f'<div class="headline"><span class="flash-title">{html.escape(r.label)}</span>'
            f'<div class="meta">{r.ratio:.1f}× its normal share of worldwide news · '
            f'{r.articles:,} stories</div></div>' for r in topics.head(3).itertuples())
        st.markdown(rows, unsafe_allow_html=True)

    events = events_between(data, monday, friday)
    st.markdown("**What happened, and what history suggested**")
    if events.empty:
        st.caption("No USDA report or wheat news spike that week.")
    else:
        table = pd.DataFrame({
            "Day": events["day"].map(lambda d: ui.day(d, year=False, weekday=True)),
            "Event": events["label"],
            "History said (wheat, next week)": [
                f"{e['avg']:+.1f}% average after {e['n']} past · {mk.VERDICTS[e['verdict']][0].lower()}"
                if e["n"] else "no past events" for _, e in events.iterrows()],
            "What happened": [
                "—" if a is None else f"{a:+.1f}%" + ("" if d == HORIZON else f" (after {d} days)")
                for a, d in zip(events["actual"], events["days"])],
            "Right way?": ["—" if r is None or pd.isna(r) else ("Yes" if r else "No") for r in events["right_way"]],
        })
        st.dataframe(table, hide_index=True, width="stretch", key="wheat_review_table")
        ui.tip("'History said' is wheat's average move in the week after past events of the same type (WASDE "
               "reports from the same time of year, or a spike in the same news topic), using only events before "
               "this one. 'What happened' is wheat's move over the next 5 trading days from the close before the "
               "event. 'Right way?' compares just the direction, once the week is over.", "How to read this")

    record = track_record(data)
    if len(record):
        hits, total = int(record["right_way"].astype(bool).sum()), len(record)
        st.markdown("**Track record**")
        ui.kpi_row([("History pointed the right way", f"{hits} of {total}",
                     f"{hits / total:.0%} of WASDE reports and wheat news spikes in the last 12 months",
                     None)], columns=1)
        st.caption("The averages here describe what usually happened; they are not forecasts. Across every "
                   "market since 2015, history has pointed the right way about as often as a coin flip (see "
                   "Does history help? on the homepage).")


def weekly_message(data: dict) -> tuple[str, str]:
    """(title, message) summing up the wheat week that just finished."""
    monday, friday = recap.weeks(1)[0]
    move = recap.week_move(live_prices.daily_closes(MARKET, span="3mo"), monday, friday)
    title = f"Wheat week of {monday:%b} {monday.day}–{friday.day}" + (f": {move:+.1f}%" if move is not None else "")
    lines = []
    topics = recap.topic_week(data["timelines"], monday, friday) if not data["timelines"].empty else pd.DataFrame()
    if not topics.empty:
        lines.append("Most covered: " + ", ".join(
            f"{r.label} ({r.ratio:.1f}x normal)" for r in topics.head(2).itertuples()) + ".")
    events = events_between(data, monday, friday)
    for _, e in events.iterrows() if not events.empty else []:
        said = f"history said {e['avg']:+.1f}%" if e["n"] else "no history"
        got = "" if e["actual"] is None else f", wheat {e['actual']:+.1f}% since"
        lines.append(f"{e['day']:%a}: {e['label']} ({said}{got}).")
    record = track_record(data)
    if len(record):
        lines.append(f"Track record (12 months): history pointed the right way "
                     f"{int(record['right_way'].astype(bool).sum())} of {len(record)} times.")
    lines.append("History, not a forecast.")
    return title, "\n".join(lines)


def build(prices: pd.Series, timelines: pd.DataFrame) -> dict:
    """Everything the wheat page and the alerts measure, from loaded data."""
    import event_study as es
    reports = wasde.build_events()
    reports = reports[reports["date"] >= prices.index[0]].reset_index(drop=True)
    spikes = news.all_spikes(timelines) if not timelines.empty else pd.DataFrame()
    return {"prices": prices, "wasde": reports, "wasde_react": es.compute_results(prices, reports),
            "timelines": timelines, "spikes": spikes,
            "spike_react": es.compute_results(prices, spikes) if not spikes.empty else (pd.DataFrame(), {}),
            "sig": mk.Significance({MARKET: prices}, center="both")}


def build_data() -> dict:
    """The same data the wheat page uses, for the alerts (no Streamlit)."""
    import event_study as es
    import fetch_prices
    import mediacloud_news
    fetch_prices.main()
    return build(es.load_prices(MARKET), mediacloud_news.load(mediacloud_news.WHEAT_PATH))
