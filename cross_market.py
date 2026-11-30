"""
Across markets (the homepage): oil, gas, gold and the dollar side by side.

  The week across markets  how each market moved, the biggest story in each
          market's news, and every Fed decision, OPEC+ decision and news spike
          that week with how all four markets moved after it
  Shared stories  recent events after which two or more markets made big
          moves, each against how that market USUALLY moved after the same
          kind of event (only events before it: no hindsight)
  Moving together?  how closely each pair of markets has moved together over
          the last 6 months, against their usual relationship since 2007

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

import html

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import event_study as es
import fed_events as fed
import live_prices
import markets as mk
import mediacloud_news
import news
import recap
import ui

# key: (name on the page, short name in messages)
MARKETS = {"BRENT": ("Oil (Brent)", "Oil"), "NATGAS": ("Gas (Henry Hub)", "Gas"),
           "GOLD": ("Gold", "Gold"), "DOLLAR": ("U.S. dollar", "Dollar")}
NEWS = {"oil": "Oil", "gas": "Gas", "gold": "Gold"}        # whose news a spike was in
HOME_COLORS = {"oil": "#1f3a5f", "gas": "#0f766e", "gold": "#b8860b", "all": "#898781"}
HORIZON = recap.HORIZON
BIG_SHARE = 0.75          # a "big move" is bigger than this share of ordinary weeks
SINCE = "2007-01-01"      # history for "usual" relationships (all four markets have data)
WINDOW_WEEKS = 26         # "lately" for Moving together = the last 6 months
PAIRS = [("BRENT", "NATGAS"), ("BRENT", "GOLD"), ("BRENT", "DOLLAR"),
         ("NATGAS", "GOLD"), ("NATGAS", "DOLLAR"), ("GOLD", "DOLLAR")]
UP, DOWN = "#1d8a5e", "#c43a39"


# Data -------------------------------------------------------------------------
def load_events() -> pd.DataFrame:
    """Every Fed rate change, OPEC+ decision and news spike (oil, gas and gold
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
            "gold": mediacloud_news.load(mediacloud_news.GOLD_PATH)}


def build(download: bool = False) -> dict:
    """Official prices, every event, and how each market reacted to each past
    event. With `download`, refreshes prices and Fed decisions first."""
    if download:
        import fetch_prices
        for job in (fetch_prices.main, fed.download_fed):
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
        "big": {m: (p[p.index >= SINCE].pct_change(HORIZON, fill_method=None).abs() * 100).quantile(BIG_SHARE)
                for m, p in prices.items()},
        "timelines": news_timelines(),
    }


def extended(data: dict) -> dict[str, pd.Series]:
    """The official prices carried up to today with futures closes."""
    out = {}
    for m, p in data["prices"].items():
        try:
            out[m] = live_prices.extend(p, m)[0]
        except Exception:
            out[m] = p
    return out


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
            cells[m] = {"move": move, "days": days, "big": move is not None and abs(move) >= data["big"][m],
                        "usual": past.median() if len(past) >= mk.MIN_EVENTS else None, "n": len(past)}
        out.append({**e.to_dict(), "cells": cells, "moved": sum(c["big"] for c in cells.values())})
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
    range since 2007. Returns (table, {pair: rolling correlation series})."""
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
        rows.append({"pair": (a, b), "name": pair_name(a, b), "now": now, "usual": mid, "low": low,
                     "high": high, "status": status, "week": rolling.index[-1]})
        series[(a, b)] = rolling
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


# Page sections ------------------------------------------------------------------
def _move_text(move: float | None, days: int) -> str:
    if move is None:
        return "—"
    return f"{move:+.1f}%" + ("" if days >= HORIZON else f" <span style='color:{ui.MUTED};font-weight:400'>"
                                                           f"({days} day{'s' if days != 1 else ''})</span>")


def event_cards(rows: list[dict]) -> None:
    """One block per event: what it was, then each market's move in the week
    after (bold and coloured when it was a big move for that market)."""
    parts = []
    for e in rows:
        home = e["home"]
        whose = "Moves every market" if home == "all" else f"{NEWS[home]} news" if e["key"].startswith("news:") \
            else "Oil market"
        cells = []
        for m, c in e["cells"].items():
            color = (UP if c["move"] > 0 else DOWN) if c["big"] else "#52514e"
            usual = (f"usually {c['usual']:+.1f}% after these ({c['n']} before)" if c["usual"] is not None
                     else "too few past events to say")
            cells.append(f"<div><div class='kpi-label'>{MARKETS[m][0]}</div>"
                         f"<div style='font-size:1.1rem;font-weight:{700 if c['big'] else 500};color:{color}'>"
                         f"{_move_text(c['move'], c['days'])}{' · big move' if c['big'] else ''}</div>"
                         f"<div class='kpi-note' style='color:{ui.MUTED}'>{usual}</div></div>")
        parts.append(
            f"<div class='headline'><div class='meta'>{ui.day(e['day'], weekday=True)} · "
            f"{ui.chip(whose, HOME_COLORS[home])}</div>"
            f"<span class='flash-title'>{html.escape(e['label'])}</span>"
            f"<div class='meta'>{html.escape(str(e['detail']))}</div>"
            f"<div style='display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:0.6rem;"
            f"margin-top:0.45rem'>{''.join(cells)}</div></div>")
    st.markdown("".join(parts), unsafe_allow_html=True)


BIG_TIP = ("Each market's move over the 5 trading days after the event, from the close before it (fewer days "
           "if the week isn't over yet). **Bold** = a big move for that market: bigger than 3 in 4 ordinary "
           "weeks since 2007, so gas, which swings far more than the dollar, is judged against its own normal. "
           "'Usually' is the typical (median) move in that market after past events of the same kind, before "
           "this one. Oil and gas are official spot prices carried up to today with futures.")


def week_section(data: dict, prices: dict, closes: dict) -> None:
    st.markdown("How oil, gas, gold and the dollar moved, the biggest story in each market's news, and every "
                "Fed decision, OPEC+ decision and news spike that week, with how all four markets moved after it.")
    weeks = recap.weeks(8)
    today = pd.Timestamp.now(tz=live_prices.MARKET_TZ).tz_localize(None).normalize()
    labels = {i: f"{m:%b} {m.day}–{f:%b} {f.day}" + (" (this week)" if i == 0 and today <= f else "")
              for i, (m, f) in enumerate(weeks)}
    pick = st.selectbox("Week", list(labels), format_func=labels.get, key="home_week")
    monday, friday = weeks[pick]
    unfinished = today <= friday

    cards = []
    for m, (name, _) in MARKETS.items():
        move = recap.week_move(closes.get(m, pd.Series(dtype=float)), monday, friday)
        if move is not None:
            cards.append((name, f'<span style="color:{UP if move >= 0 else DOWN}">{move:+.1f}%</span>',
                          "so far this week" if unfinished else "over the week", None))
    if cards:
        ui.kpi_row(cards, columns=len(cards))

    stories = []
    for home, timelines in data["timelines"].items():
        topics = recap.topic_week(timelines, monday, friday) if not timelines.empty else pd.DataFrame()
        if not topics.empty:
            top = topics.iloc[0]
            stories.append((f"Biggest {NEWS[home].lower()} story", top["label"],
                            f"{top['ratio']:.1f}× its normal share of news · {top['articles']:,} "
                            f"stor{'y' if top['articles'] == 1 else 'ies'}", None))
    if stories:
        ui.kpi_row(stories, columns=len(stories))

    events = data["events"]
    events = events[(events["day"] >= monday) & (events["day"] <= friday)]
    st.markdown("**What happened that week, and how each market moved after it**")
    if events.empty:
        st.caption("No Fed or OPEC+ decision and no news spike that week. Storage and inventory reports are in "
                   "each market's own Week in review.")
    else:
        event_cards(score(data, prices, events))
        ui.tip(BIG_TIP)
    st.caption("Each market's own site has more in its Week in review tab: the weekly storage and inventory "
               "reports, and how often history pointed the right way.")


def shared_section(data: dict, prices: dict) -> None:
    st.markdown("Some stories move more than one market: a Fed decision can lift gold and sink the dollar, and "
                "trouble in Russia can hit both oil and gas. These are the recent events after which **two or "
                "more markets made big moves**, each against how that market usually moved after the same kind "
                "of event.")
    show_all = st.toggle("Show every recent event, not just the ones that moved 2+ markets", key="home_shared_all")
    today = pd.Timestamp.now(tz=live_prices.MARKET_TZ).tz_localize(None).normalize()
    recent = data["events"][data["events"]["day"] >= today - pd.DateOffset(months=6)]
    rows = score(data, prices, recent.iloc[::-1])
    if not show_all:
        rows = [r for r in rows if r["moved"] >= 2]
    if not rows:
        st.info("No event in the last 6 months was followed by big moves in two or more markets.")
        return
    event_cards(rows[:15])
    ui.tip(BIG_TIP + " A big move after an event isn't proof the event caused it: other news lands in the same "
                     "week.")


@st.fragment
def together_section(prices: dict) -> None:
    table, series = together(prices)
    if table.empty:
        st.info("Not enough price history to compare the markets right now.")
        return
    st.markdown("Markets that usually move independently sometimes start moving as one, when a single force "
                "(a crisis, the Fed, a war) is driving all of them. Each pair below compares the last 6 months "
                "with its usual relationship since 2007.")
    # (amber, not green/red: moving more or less in step is neither good nor bad)
    status_words = {"closer": ("More in step than usual", "#b07a00"), "apart": ("Less in step than usual", "#b07a00"),
                    "normal": ("Within its usual range", ui.MUTED)}
    cards = []
    for _, r in table.iterrows():
        word, color = status_words[r["status"]]
        cards.append((r["name"], f"{r['now']:+.2f}",
                      f"{word}: lately they {link_words(r['now'])}; usually {r['usual']:+.2f} "
                      f"(normal range {r['low']:+.2f} to {r['high']:+.2f})", color if r["status"] != "normal" else None))
    ui.kpi_row(cards, columns=3)

    names = {r["name"]: r["pair"] for _, r in table.iterrows()}
    unusual = table[table["status"] != "normal"]
    default = (unusual.iloc[0] if len(unusual) else table.iloc[0])["name"]
    pick = st.segmented_control("Pair", list(names), default=default, key="home_pair") or default
    row = table[table["name"] == pick].iloc[0]
    rolling = series[names[pick]]
    fig = go.Figure()
    fig.add_hrect(y0=row["low"], y1=row["high"], fillcolor="rgba(137, 135, 129, 0.12)", line_width=0,
                  layer="below")
    fig.add_hline(y=row["usual"], line_color=ui.MUTED, line_dash="dot",
                  annotation_text=f"usual {row['usual']:+.2f}", annotation_position="top left",
                  annotation_font=dict(size=11, color=ui.MUTED))
    fig.add_hline(y=0, line_color="#c9c7bd", line_width=1)
    fig.add_trace(go.Scatter(x=rolling.index, y=rolling.values, mode="lines", name=pick,
                             line=dict(color="#1f3a5f", width=2),
                             hovertemplate="6 months to %{x|%b %-d, %Y}: %{y:+.2f}<extra></extra>"))
    ui.base_layout(fig, 320, hovermode="x unified", showlegend=False, yaxis_title="Correlation, last 6 months",
                   yaxis_range=[-1, 1])
    st.plotly_chart(fig, width="stretch", config=ui.CHART_CONFIG, key="home_together_chart")
    ui.tip("The number is the correlation of the two markets' weekly moves over 6 months: +1 = they always move "
           "the same way by the same amount, 0 = no link, −1 = always opposite. The shaded band is the middle 80% "
           "of 6-month readings since 2007; outside it counts as unusual. Weekly moves, so a London close and a "
           f"New York close line up; the most extreme 1% of weeks are capped. Up to the week of "
           f"{ui.day(row['week'])}.")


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
    tops = []
    for home, timelines in data["timelines"].items():
        topics = recap.topic_week(timelines, monday, friday) if not timelines.empty else pd.DataFrame()
        if not topics.empty:
            tops.append(f"{NEWS[home]}: {topics.iloc[0]['label']} ({topics.iloc[0]['ratio']:.1f}x normal)")
    if tops:
        lines.append("Biggest stories. " + "; ".join(tops) + ".")
    events = data["events"]
    events = events[(events["day"] >= monday) & (events["day"] <= friday)]
    for e in score(data, prices, events):
        after = ", ".join(f"{MARKETS[m][1]} {c['move']:+.1f}%" + ("!" if c["big"] else "")
                          for m, c in e["cells"].items() if c["move"] is not None)
        lines.append(f"{e['day']:%a}: {e['label']}" + (f": {after} since" if after else "") + ".")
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
