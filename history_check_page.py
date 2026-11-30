"""
The "Does history help?" page (/track-record): every news spike and
scheduled event since 2015, in every market, scored. Did the market go the
way past events of the same kind said it would? The numbers come from
history_check.py; the verdict is worked out from them each time.
"""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import history_check as hc
import ui

ui.apply_styles()


@st.cache_data(ttl=60 * 60, show_spinner="Scoring every past event...")
def scored_events(hour: str) -> pd.DataFrame:
    table = hc.load()
    return table if not table.empty else hc.score_all()


def describe(rate: float, usual: float, p: float, cutoff: float = 0.05) -> str:
    """`cutoff`: how unlikely luck must be. When many groups are checked at once,
    one of them will clear 5% by luck alone, so the table divides 5% by the
    number of groups (a Bonferroni correction)."""
    if p < cutoff and rate > usual:
        return "Better than chance"
    if rate < usual - 0.02:
        return "Worse than guessing the usual direction"
    return "No better than a coin flip"


ui.back_link()
now = pd.Timestamp.now(tz="America/New_York")
st.markdown(
    f'<div class="dateline">{now:%A}, {now:%B} {now.day}, {now:%Y}</div>'
    f'<div class="masthead">{ui.LOGO}<div><div class="wordmark">Does history help?</div>'
    '<div class="dek">Every page on this site says: when news like this happened before, here\'s what the '
    'market did next. Here we check whether that pointed the right way.</div></div></div>',
    unsafe_allow_html=True)
st.write("")

t = scored_events(pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d %H"))
if t.empty:
    st.info("The scores aren't available right now. Please try again later.")
    st.stop()

overall = hc.summary(t)
st.markdown(f"We took every news spike and scheduled event since 2015 in oil, natural gas, gold and wheat: "
            f"**{overall['n']:,} events**. For each one we looked up what the past events of the same kind said "
            f"about the next week (using only events *before* it, as the site would have shown at the time), "
            f"and checked whether the market then went that way.")

with st.container(border=True):
    ui.eyebrow("The verdict")
    headline = describe(overall["rate"], overall["usual_rate"], overall["p"])
    if headline == "Better than chance":
        line = f"History pointed the right way {overall['rate']:.0%} of the time: better than chance"
    else:
        line = (f"History pointed the right way {overall['rate']:.0%} of the time: no better than a coin flip")
    st.markdown(f"<div class='dialog-topic'>{line}</div>", unsafe_allow_html=True)
    st.markdown(
        f"Over {overall['n']:,} events, the direction past events suggested was right **{overall['hits']:,} times "
        f"({overall['rate']:.0%})**. A coin flip is right 50% of the time. Simply guessing that each market would "
        f"go its usual way (for most, up) was right **{overall['usual_rate']:.0%}** of the time"
        + (", so that simple guess did better." if overall["usual_rate"] > overall["rate"] else ".")
        + f" Doing this well by luck alone would happen {overall['p']:.0%} of the time.")
    st.markdown(
        "**What it means:** a week after a news spike or a scheduled report, markets are pushed around by "
        "everything else that happens that week, and anything predictable about an event is usually in the price "
        "within minutes. So read the site's *\"what happened next\"* numbers as **history, not a forecast**: they "
        "show how big and how varied the moves after similar events were, which is useful for knowing what's "
        "normal, but not which way the market will go.")

# By market and kind ------------------------------------------------------------------
st.write("")
st.subheader("By market and kind of event", anchor=False)
rows = []
groups = t.groupby(["market", "kind"])
cutoff = 0.05 / groups.ngroups
for (market, kind), g in groups:
    s = hc.summary(g)
    verdict = describe(s["rate"], s["usual_rate"], s["p"], cutoff)
    if verdict != "Better than chance" and s["p"] < 0.05 and s["rate"] > s["usual_rate"]:
        verdict = "Promising, but could be luck"
    rows.append({"Market": hc.MARKET_NAMES[market], "Events": hc.KIND_NAMES[kind], "Scored": s["n"],
                 "History right": s["rate"] * 100, "Usual direction right": s["usual_rate"] * 100,
                 "Luck could do this": s["p"] * 100, "Verdict": verdict})
table = pd.DataFrame(rows).sort_values(["Market", "Scored"], ascending=[True, False])
st.dataframe(table, hide_index=True, width="stretch", key="hc_table", column_config={
    "History right": st.column_config.NumberColumn(format="%.0f%%"),
    "Usual direction right": st.column_config.NumberColumn(
        format="%.0f%%", help="Guessing the market goes the way its ordinary weeks mostly went before that day."),
    "Luck could do this": st.column_config.NumberColumn(
        format="%.0f%%", help="How often a coin flip would be right at least this often over this many events."),
})
st.caption(f"With {groups.ngroups} groups checked at once, about one in 20 will look better than chance by luck "
           f"alone. So a group only counts as better than chance when luck would do as well less than "
           f"{cutoff:.1%} of the time (5% divided by {groups.ngroups}). Groups between that and 5% are marked "
           "\"Promising, but could be luck\".")
ui.tip("Oil: Brent after oil news spikes, OPEC+ decisions, Fed rate changes and the biggest fifth of EIA inventory "
       "surprises each way. Gas: Henry Hub after gas news spikes and every weekly storage report. Gold: after gold "
       "news spikes and Fed rate changes. Wheat: after wheat news spikes and the USDA's monthly WASDE reports. An event "
       "is scored only when there were at least 5 earlier events of the same kind.", "What's included")

# Confidence labels -----------------------------------------------------------------
st.write("")
st.subheader("Do the site's confidence labels mean anything?", anchor=False)
labels = {"strong": "“Strong pattern”", "possible": "“Possible pattern”", "noise": "“Could be noise”"}
cards = []
for verdict, name in labels.items():
    g = t[t["verdict"] == verdict]
    if len(g):
        s = hc.summary(g)
        cards.append((f"When the site said {name}", f"{s['rate']:.0%} right", f"{s['n']:,} events", None))
    else:
        cards.append((f"When the site said {name}", "—", "never said it for these events", None))
ui.kpi_row(cards, columns=3)
noise_share = (t["verdict"] == "noise").mean()
st.markdown(f"The site labels a pattern only when random days rarely produce one as big. It called the history "
            f"**\"could be noise\" for {noise_share:.0%} of these events**, and the scores above agree: the "
            f"labels are doing their job by holding back, not by finding patterns that work.")

# Bigger calls ---------------------------------------------------------------------------
st.write("")
st.subheader("When history pointed to a bigger move", anchor=False)
t = t.assign(size=t.groupby("market")["said"].transform(lambda s: s.abs().rank(pct=True)))
groups = [("Smallest third", t[t["size"] <= 1 / 3]), ("Middle third", t[(t["size"] > 1 / 3) & (t["size"] <= 2 / 3)]),
          ("Biggest third", t[t["size"] > 2 / 3])]
ui.kpi_row([(f"{name} of past averages", f"{hc.summary(g)['rate']:.0%} right", f"{len(g):,} events", None)
            for name, g in groups], columns=3)
st.caption("Ranked within each market by how big a move past events pointed to. If history were useful, the "
           "biggest calls should be right more often.")

# Over time ----------------------------------------------------------------------------
st.write("")
st.subheader("Year by year", anchor=False)
by_year = t.groupby(t["date"].dt.year).agg(rate=("right", "mean"), n=("right", "size"))
fig = go.Figure(go.Bar(x=by_year.index, y=by_year["rate"] * 100, marker_color="#1f3a5f",
                       customdata=by_year["n"], hovertemplate="%{x}: %{y:.0f}% right of %{customdata} events"
                                                              "<extra></extra>"))
fig.add_hline(y=50, line_color=ui.MUTED, line_dash="dot", annotation_text="coin flip",
              annotation_position="top left", annotation_font=dict(size=11, color=ui.MUTED))
ui.base_layout(fig, 300, yaxis_ticksuffix="%", yaxis_range=[0, 100], showlegend=False,
               yaxis_title="History pointed the right way")
st.plotly_chart(fig, width="stretch", config=ui.CHART_CONFIG, key="hc_years")

with st.expander("How this is worked out"):
    st.markdown(f"""
- **What history said:** for each event, the average move over the next week after earlier events of the same
  kind (same news topic, same kind of OPEC+ or Fed decision, same size of storage or inventory surprise). For
  gas, the typical (median) move, as on the gas site. At least 5 earlier events are needed.
- **What happened:** the market's move over the {hc.HORIZON} trading days from the close before the event.
- **Right:** both pointed the same way, up or down. Size isn't scored.
- **Usual direction:** guessing each time that the market would go the way most of its ordinary weeks had gone
  up to that day. No hindsight.
- **Luck could do this:** the chance a coin flip would be right at least this often over the same number of
  events.
- Updated every 3 hours; an event is scored once its week is over and its prices are published.
""")
st.caption("Not investment advice. This page tests the site's own idea and reports what it found.")
st.markdown("<div class='footer'><b>Market Tracker</b> is an independent research project. Nothing here is "
            "investment advice, and past reactions are no guarantee of future ones.</div>", unsafe_allow_html=True)
