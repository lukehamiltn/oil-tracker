"""
The homepage's "Across markets" sections, drawn from the snapshot that
cross_market.py works out (see there for what each number means).
"""

import html

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import cross_market as cm
import live_prices
import recap
import ui
import upcoming

HOME_COLORS = {"oil": "#1f3a5f", "gas": "#0f766e", "gold": "#b8860b", "wheat": "#a86b1c", "all": "#898781"}
UP, DOWN, ODD = "#1d8a5e", "#c43a39", "#b07a00"
HORIZON = cm.HORIZON


def _move_text(move: float | None, days: int) -> str:
    if move is None:
        return "—"
    return f"{move:+.1f}%" + ("" if days >= HORIZON else f" <span style='color:{ui.MUTED};font-weight:400'>"
                                                           f"({days} day{'s' if days != 1 else ''})</span>")


def _grid(cells: list[str]) -> str:
    return ("<div style='display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:0.6rem;"
            f"margin-top:0.45rem'>{''.join(cells)}</div>")


def event_cards(rows: list[dict]) -> None:
    """One block per event: what it was, then each market's move in the week
    after (bold and coloured when it was a big move for that market)."""
    parts = []
    for e in rows:
        home = e["home"]
        whose = ("Moves every market" if home == "all" else
                 f"{cm.NEWS.get(home, home.title())} news" if e["key"].startswith("news:") else
                 f"{cm.NEWS.get(home, home.title())} market")
        cells = []
        for m, c in e["cells"].items():
            if m not in cm.MARKETS:
                continue
            color = (UP if c["move"] > 0 else DOWN) if c["big"] else "#52514e"
            usual = (f"usually {c['usual']:+.1f}% after these ({c['n']} before)" if c["usual"] is not None
                     else "too few past events to say")
            cells.append(f"<div><div class='kpi-label'>{cm.MARKETS[m][0]}</div>"
                         f"<div style='font-size:1.1rem;font-weight:{700 if c['big'] else 500};color:{color}'>"
                         f"{_move_text(c['move'], c['days'])}{' · big move' if c['big'] else ''}</div>"
                         f"<div class='kpi-note' style='color:{ui.MUTED}'>{usual}</div></div>")
        parts.append(
            f"<div class='headline'><div class='meta'>{ui.day(e['day'], weekday=True)} · "
            f"{ui.chip(whose, HOME_COLORS.get(home, ui.MUTED))}</div>"
            f"<span class='flash-title'>{html.escape(e['label'])}</span>"
            f"<div class='meta'>{html.escape(e['detail'])}</div>{_grid(cells)}</div>")
    st.markdown("".join(parts), unsafe_allow_html=True)


BIG_TIP = ("Each market's move over the 5 trading days after the event, from the close before it (fewer days "
           "if the week isn't over yet). **Bold** = a big move for that market: bigger than 3 in 4 ordinary "
           "weeks since 2007, so gas, which swings far more than the dollar, is judged against its own normal. "
           "'Usually' is the typical (median) move in that market after past events of the same kind, before "
           "this one. Spot prices are carried up to today with futures.")


def updated_note(snap: dict) -> None:
    when = pd.Timestamp(snap["generated"]).tz_convert(live_prices.MARKET_TZ)
    st.caption(f"Worked out {ui.day(when, year=False)} at {when.hour % 12 or 12}:{when:%M} "
               f"{'pm' if when.hour >= 12 else 'am'} ET; refreshed every 3 hours.")


def week_section(snap: dict, closes: dict) -> None:
    st.markdown("How each market moved, the biggest story in each market's news, and every Fed decision, "
                "OPEC+ decision and news spike that week, with how all the markets moved after it.")
    weeks = recap.weeks(8)
    today = pd.Timestamp.now(tz=live_prices.MARKET_TZ).tz_localize(None).normalize()
    labels = {i: f"{m:%b} {m.day}–{f:%b} {f.day}" + (" (this week)" if i == 0 and today <= f else "")
              for i, (m, f) in enumerate(weeks)}
    pick = st.selectbox("Week", list(labels), format_func=labels.get, key="home_week")
    monday, friday = weeks[pick]
    unfinished = today <= friday

    cards = []
    for m, (name, _) in cm.MARKETS.items():
        move = recap.week_move(closes.get(m, pd.Series(dtype=float)), monday, friday)
        if move is not None:
            cards.append((name, f'<span style="color:{UP if move >= 0 else DOWN}">{move:+.1f}%</span>',
                          "so far this week" if unfinished else "over the week", None))
    if cards:
        ui.kpi_row(cards, columns=min(len(cards), 5))

    stories = snap["stories"].get(monday.strftime("%Y-%m-%d"), [])
    if stories:
        ui.kpi_row([(f"Biggest {cm.NEWS.get(s['home'], s['home']).lower()} story", s["label"],
                     f"{s['ratio']:.1f}× its normal share of news · {s['articles']:,} "
                     f"stor{'y' if s['articles'] == 1 else 'ies'}", None) for s in stories],
                   columns=min(len(stories), 4))

    rows = [e for e in snap["events"] if monday <= pd.Timestamp(e["day"]) <= friday]
    st.markdown("**What happened that week, and how each market moved after it**")
    if not rows:
        st.caption("No Fed or OPEC+ decision and no news spike that week. Storage and inventory reports are in "
                   "each market's own Week in review.")
    else:
        event_cards(rows)
        ui.tip(BIG_TIP)
    st.caption("Each market's own site has more in its Week in review tab: the weekly storage and inventory "
               "reports, and how often history pointed the right way.")


def shared_section(snap: dict) -> None:
    st.markdown("Some stories move more than one market: a Fed decision can lift gold and sink the dollar, and "
                "trouble in Russia can hit both oil and gas. These are the recent events after which **two or "
                "more markets made big moves**, each against how that market usually moved after the same kind "
                "of event.")
    show_all = st.toggle("Show every recent event, not just the ones that moved 2+ markets", key="home_shared_all")
    rows = snap["events"][::-1]
    if not show_all:
        rows = [r for r in rows if r["moved"] >= 2]
    if not rows:
        st.info("No event in the last 6 months was followed by big moves in two or more markets.")
        return
    event_cards(rows[:15])
    ui.tip(BIG_TIP + " A big move after an event isn't proof the event caused it: other news lands in the same "
                     "week.")
    updated_note(snap)


@st.fragment
def together_section(snap: dict) -> None:
    rows = snap["together"]
    if not rows:
        st.info("Not enough price history to compare the markets right now.")
        return
    st.markdown("Markets that usually move independently sometimes start moving as one, when a single force "
                "(a crisis, the Fed, a war) is driving all of them. Each pair below compares the last 6 months "
                "with its usual relationship since 2007.")
    # (amber, not green/red: moving more or less in step is neither good nor bad)
    words = {"closer": "More in step than usual", "apart": "Less in step than usual",
             "normal": "Within its usual range"}
    ui.kpi_row([(r["name"], f"{r['now']:+.2f}",
                 f"{words[r['status']]}: lately they {cm.link_words(r['now'])}; usually {r['usual']:+.2f} "
                 f"(normal range {r['low']:+.2f} to {r['high']:+.2f})", ODD if r["status"] != "normal" else None)
                for r in rows], columns=3)

    unusual = [r for r in rows if r["status"] != "normal"]
    default = (unusual or rows)[0]["name"]
    names = [r["name"] for r in rows]
    pick = st.segmented_control("Pair", names, default=default, key="home_pair") or default
    row = next(r for r in rows if r["name"] == pick)
    s = snap["together_series"][pick]
    fig = go.Figure()
    fig.add_hrect(y0=row["low"], y1=row["high"], fillcolor="rgba(137, 135, 129, 0.12)", line_width=0,
                  layer="below")
    fig.add_hline(y=row["usual"], line_color=ui.MUTED, line_dash="dot",
                  annotation_text=f"usual {row['usual']:+.2f}", annotation_position="top left",
                  annotation_font=dict(size=11, color=ui.MUTED))
    fig.add_hline(y=0, line_color="#c9c7bd", line_width=1)
    fig.add_trace(go.Scatter(x=pd.to_datetime(s["x"]), y=s["y"], mode="lines", name=pick,
                             line=dict(color="#1f3a5f", width=2),
                             hovertemplate="6 months to %{x|%b %-d, %Y}: %{y:+.2f}<extra></extra>"))
    ui.base_layout(fig, 320, hovermode="x unified", showlegend=False, yaxis_title="Correlation, last 6 months",
                   yaxis_range=[-1, 1])
    st.plotly_chart(fig, width="stretch", config=ui.CHART_CONFIG, key="home_together_chart")
    ui.tip("The number is the correlation of the two markets' weekly moves over 6 months: +1 = they always move "
           "the same way by the same amount, 0 = no link, −1 = always opposite. The shaded band is the middle 80% "
           "of 6-month readings since 2007; outside it counts as unusual. Weekly moves, so a London close and a "
           f"New York close line up; the most extreme 1% of weeks are capped. Up to the week ending "
           f"{ui.day(row['week'])}.")


def calendar_section(snap: dict) -> None:
    items = snap.get("calendar") or []
    st.markdown("The scheduled events of the next two weeks, for every market, and how much each market "
                "usually moves around events like them (that day and the next), compared with any two ordinary days.")
    today = pd.Timestamp.now(tz=live_prices.MARKET_TZ).tz_localize(None).normalize()
    items = [i for i in items if pd.Timestamp(i["date"]) >= today]
    if not items:
        st.info("No scheduled events found. The Fed and OPEC+ dates are kept by hand and may need updating.")
        return
    parts = []
    for i in items:
        day = pd.Timestamp(i["date"])
        when = upcoming.when(day, today)
        hour = ""
        if i["time"]:
            h, mnt = map(int, i["time"].split(":"))
            hour = f" · {h % 12 or 12}:{mnt:02d}{'pm' if h >= 12 else 'am'} ET"
        cells = []
        for m, s in i["shake"].items():
            if m not in cm.MARKETS:
                continue
            ratio = s["event"] / s["normal"] if s["normal"] else 1
            loud = ratio >= 1.25
            cells.append(f"<div><div class='kpi-label'>{s.get('label', cm.MARKETS[m][0])}</div>"
                         f"<div style='font-size:1.1rem;font-weight:{700 if loud else 500};"
                         f"color:{ODD if loud else '#52514e'}'>±{s['event']:.1f}%</div>"
                         f"<div class='kpi-note' style='color:{ui.MUTED}'>{ratio:.1f}× ordinary "
                         f"(±{s['normal']:.1f}%)</div></div>")
        parts.append(f"<div class='headline'><div class='meta'>{when} · {ui.day(day, weekday=True)}{hour}</div>"
                     f"<span class='flash-title'>{html.escape(i['title'])}</span>"
                     f"<div class='meta'>{html.escape(i['note'])}</div>{_grid(cells)}</div>")
    st.markdown("".join(parts), unsafe_allow_html=True)
    ui.tip("For each market: the typical size of its move around past events of the same kind since 2010, from "
           "the close before the event to the close the day after (either direction), against its typical move "
           "over any 2 days. Two days because some official prices are set before the day's announcements (Brent "
           "in London, the dollar index at noon, spot gas in the morning). **Amber** = at least 1.25× ordinary: "
           "that market usually notices this event. For the Fed, past days are those it changed rates (the record "
           "doesn't include meetings where it held). EIA report days are worked out from the usual schedule; Fed, "
           "OPEC+ and USDA dates are from their published calendars.", "How to read this")
