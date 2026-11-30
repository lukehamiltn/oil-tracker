"""
The wheat site (the /wheat page).

  header   live wheat price, the next USDA WASDE report, how wheat moves on
           report days, and the wheat story getting the most extra coverage
  News     Today: why wheat moved, wheat news topics (click one for its
           stories) with what wheat did after past spikes, what's coming up,
           and the latest wheat headlines. Also: Topics over time and Search
           (commodity_news.py)
  Week in review  how wheat moved each week, what made the news, and what
           history suggested vs what happened
  USDA reports  how wheat reacted to every monthly WASDE report since 2000
  Prices & history  wheat since 2000 with news spikes and reports marked, and
           how wheat usually moves in each month
  Research popular wheat rules tested against simply holding wheat (wheat_lab.py)

Price history: CBOT wheat futures (front month, Yahoo Finance) since 2000, in
$ a bushel. The machinery is shared with the other markets: news.py (topics
and spikes), event_study.py (price reactions), markets.py (is a pattern
real?), ui.py.
"""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import alerts
import commodity_news as cn
import event_study as es
import fetch_prices
import gas_storage as gs
import live_prices
import market_data as md
import market_news as mn
import mediacloud_news
import methodology
import news
import ui
import wasde
import wheat_lab
import wheat_review

ui.apply_styles()

MARKET = "WHEAT"
SPEC = cn.WHEAT          # the shared News tab, set up for wheat
COLOR = SPEC.color


# Data ---------------------------------------------------------------------------
@st.cache_resource(ttl=6 * 60 * 60, show_spinner="Loading wheat prices and history...")
def wheat_data() -> dict:
    try:
        prices = es.load_prices(MARKET)
        stale = (prices.empty or (pd.Timestamp.now() - prices.index[-1]).days > 4
                 or es.load_prices(wheat_lab.FUND).empty)
    except Exception:
        stale = True
    if stale:
        try:
            fetch_prices.main()
        except Exception as error:
            print(f"Price download failed, using saved data: {error}")
    data = wheat_review.build(es.load_prices(MARKET), mediacloud_news.load(mediacloud_news.WHEAT_PATH))
    # "Popular wheat rules, tested" (Research tab): its extra data, then every rule backtested
    for job in (md.download_dollar, lambda: md.download_cot(md.WHEAT_CODE, "cot_wheat")):
        try:
            job()
        except Exception as error:
            print(f"Download failed, using saved data: {error}")
    try:
        data["lab"] = wheat_lab.run_all(wheat_lab.build_features(es.load_prices(wheat_lab.FUND), data["timelines"]))
    except Exception as error:
        print(f"Wheat rules test unavailable: {error!r}")
    return data


# (own names: every page runs under the same name, so Streamlit's cache can't
# tell identical functions on two pages apart)
@st.cache_data(ttl=5 * 60, show_spinner=False)
def wheat_quote(market: str = MARKET):
    return live_prices.quote(market)


@st.cache_data(ttl=30 * 60, show_spinner=False)
def wheat_closes(hour: str, market: str = MARKET) -> pd.Series:
    return live_prices.daily_closes(market, span="6mo")


@st.cache_data(ttl=3 * 60 * 60, show_spinner=False)
def wheat_archive() -> pd.DataFrame:
    """Grain stories from the market newswire."""
    return mn.load_wheat_archive()


def wheat_headlines() -> pd.DataFrame:
    return cn.live_headlines(SPEC.key, wheat_archive())


data = wheat_data()
prices = data["prices"]
heat = news.current_heat(data["timelines"]) if not data["timelines"].empty else pd.DataFrame()
today = pd.Timestamp.now(tz="America/New_York").tz_localize(None).normalize()
next_reports = wasde.upcoming(today)
report_results, report_paths = data["wasde_react"]
on_report_days = report_results["day_1_pct"].abs().median() if not report_results.empty else None
normal_day = es.typical_move(prices[prices.index >= "2010-01-01"], 1)

# Header -------------------------------------------------------------------------
ui.back_link()
now = pd.Timestamp.now(tz="America/New_York")
left, right = st.columns([2, 1], vertical_alignment="top")
left.markdown(
    f'<div class="dateline">{now:%A}, {now:%B} {now.day}, {now:%Y}</div>'
    f'<div class="masthead">{ui.LOGO}<div><div class="wordmark">Wheat Tracker</div>'
    '<div class="dek">The news that moves wheat, set against similar moments in the past '
    'and what the price did next.</div></div></div>', unsafe_allow_html=True)
actions = right.container(key="top_actions")
if actions.button("Methodology", width="stretch", key="wheat_method"):
    methodology.show_wheat()
ui.alerts_menu(actions, alerts.WHEAT_SUBSCRIBE_URL, {k: v["label"] for k, v in news.WHEAT_TOPICS.items()},
               "wheat")
st.write("")

q = wheat_quote()
if q:
    change = q["change_pct"] or 0
    t = q["time"]
    clock = f"{t.hour % 12 or 12}:{t:%M} {'pm' if t.hour >= 12 else 'am'} ET"
    price_card = ("Wheat", f"${q['price']:.2f}", f"{'▲' if change >= 0 else '▼'} {change:+.1f}% · {clock}",
                  "#1d8a5e" if change >= 0 else "#c43a39")
else:
    price_card = ("Wheat", f"${prices.iloc[-1]:.2f}", f"a bushel, {ui.day(prices.index[-1], year=False)}", None)
busy = heat[heat["enough"]] if not heat.empty else heat
story = (("Biggest wheat story", busy.iloc[0]["label"], f"{busy.iloc[0]['heat']:.1f}× its normal news coverage", None)
         if len(busy) else ("Biggest wheat story", "Quiet", "no topic stands out", None))
ui.kpi_row([
    price_card,
    ("Next USDA WASDE report", ui.day(next_reports[0], year=False, weekday=True) if next_reports else "—",
     "12:00pm ET" if next_reports else "no date published yet", None),
    ("Wheat on report days", f"±{on_report_days:.1f}%" if on_report_days else "—",
     f"typical move, vs ±{normal_day:.1f}% on an ordinary day", None),
    story,
])
st.caption(f"Live price: CBOT wheat futures, about 10 minutes delayed, in $ a bushel. Charts use daily closes of "
           f"the front-month contract (latest {ui.day(prices.index[-1], year=False)}).")
st.write("")

tab_news, tab_review, tab_reports, tab_history, tab_research = st.tabs(
    ["News", "Week in review", "USDA reports", "Prices & history", "Research"])


# News ---------------------------------------------------------------------------------
def headline_rows(heads: pd.DataFrame) -> None:
    cn.headline_rows(SPEC, heads)


def coming_up() -> None:
    if not next_reports:
        return
    st.subheader("Coming up", anchor=False)
    cards = []
    for day in next_reports[:3]:
        days = (day.normalize() - today).days
        when = "Today" if days == 0 else "Tomorrow" if days == 1 else f"In {days} days"
        cards.append((f"{when} · {day:%a %b} {day.day}", "USDA WASDE report", "12:00pm ET · "
                      + wasde.LABELS[wasde.category(day)], None))
    ui.kpi_row(cards, columns=len(cards))
    ui.tip("The USDA's monthly World Agricultural Supply and Demand Estimates: its forecast of how much wheat "
           "the world will grow, use and have left over. See the USDA reports tab for how wheat reacted to past "
           "ones. Dates from the USDA's published schedule.", "About this calendar")


def headlines() -> None:
    st.subheader("Latest wheat headlines", anchor=False)
    heads = wheat_headlines()
    if heads.empty:
        st.info("No wheat headlines in the last day or two. Our news feeds are mostly energy publishers, so "
                "wheat stories are thinner here than oil or gas ones.")
        return
    headline_rows(heads.head(12))
    ui.tip("Articles from our publishers' news feeds and the market newswire that mention wheat or the grain "
           "trade, newest first.", "About these stories")


with tab_news:
    try:
        view = cn.pick_view(SPEC)
        if view == "topics":
            cn.topics_view(SPEC, prices, data, wheat_archive())
        elif view == "search":
            cn.search_view(SPEC, prices, data["sig"], wheat_archive())
        else:
            cn.why_today(SPEC, q, prices, wheat_headlines(), heat, headline_rows)
            st.write("")
            cn.topic_cards(SPEC, data, heat, lambda topic, row: cn.topic_dialog(
                SPEC, topic, row, wheat_headlines(), wheat_archive(), headline_rows))
            st.write("")
            coming_up()
            st.write("")
            headlines()
    except Exception as error:
        st.error(f"This section hit a problem: {error}")


# USDA reports ---------------------------------------------------------------------------
def reports_section() -> None:
    st.subheader("How wheat reacted to the USDA's WASDE reports", anchor=False)
    st.markdown("Around the 10th of every month the USDA publishes the **World Agricultural Supply and Demand "
                "Estimates**: how much wheat it expects the world to grow, use and have left over. There's no free "
                "record of what traders expected each report to say, so we can't sort them by surprise the way "
                "the gas site sorts storage reports. They're grouped by **time of year** instead: May brings the "
                "first look at the new crop, and the summer reports cover the U.S. harvest.")
    if on_report_days:
        ui.kpi_row([
            ("Typical move on report day", f"±{on_report_days:.1f}%", "either direction, since 2000", None),
            ("On an ordinary day", f"±{normal_day:.1f}%", "since 2010", None),
            ("Reports measured", f"{len(report_results):,}", "every WASDE report since 2000", None),
        ], columns=3)
    st.markdown("**Average reaction in wheat, by time of year**")
    ui.comparison_section(prices, report_results, report_paths, "category", wasde.CATEGORIES, wasde.LABELS,
                          wasde.COLORS, key="wheat_wasde", market="wheat", sig=data["sig"], market_key=MARKET)
    ui.tip("The reports move wheat more than an ordinary day, but in no consistent direction: what matters is "
           "whether the numbers were bigger or smaller than traders expected, which isn't in free data.",
           "What this shows")


with tab_reports:
    try:
        reports_section()
    except Exception as error:
        st.error(f"This section hit a problem: {error}")


# Prices & history ---------------------------------------------------------------------
def history_section() -> None:
    st.subheader("Wheat prices and past events", anchor=False)
    report_kind = dict(key="wasde", name="USDA WASDE reports", title="USDA WASDE report", noun="report",
                       symbol="triangle-up", mark="▲", default=False, results=report_results, paths=report_paths,
                       cat_col="category", categories=wasde.CATEGORIES,
                       labels={k: f"WASDE: {v}" for k, v in wasde.LABELS.items()}, colors=wasde.COLORS,
                       query='(USDA OR WASDE) AND wheat', keywords=r"\busda\b|wasde|crop report|supply and demand")
    cn.price_spike_chart(SPEC, prices, data, wheat_archive(), line_name="Wheat", y_title="$ a bushel",
                         hover_price="$%{y:.2f}", since_label="Since 2000", key="wheat_history",
                         extras=[report_kind])
    ui.tip("Dots mark days a wheat news topic spiked to at least 3× its normal coverage (from 2015); triangles mark "
           "the USDA's monthly WASDE reports (turn them on above). Click one to see the stories that day and what "
           "wheat did next. Prices are CBOT front-month futures in $ a bushel.", "How to read this")

    st.write("")
    st.markdown("**How wheat usually moves in each month**")
    pattern = gs.monthly_pattern(prices, since="2000-01-01")
    names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    this_month = pd.Timestamp.now().month
    fig = go.Figure(go.Bar(
        x=[names[m - 1] for m in pattern.index], y=pattern["typical"],
        marker_color=["#1f3a5f" if m == this_month else ("#1d8a5e" if v >= 0 else "#c43a39")
                      for m, v in zip(pattern.index, pattern["typical"])],
        customdata=pattern[["rose", "years"]].values,
        hovertemplate="%{x}: typical %{y:+.1f}% · rose in %{customdata[0]:.0f}% of %{customdata[1]} years<extra></extra>"))
    ui.base_layout(fig, 300, yaxis_ticksuffix="%", yaxis_title="Typical change in the month", showlegend=False)
    st.plotly_chart(fig, width="stretch", config=ui.CHART_CONFIG, key="wheat_months")
    ui.tip(f"Wheat's typical (median) change from the end of one month to the end of the next, since 2000. This "
           f"month ({names[this_month - 1]}) is the dark bar. Tendencies, not rules: hover to see how often wheat "
           "rose.", "How to read this")


with tab_history:
    try:
        history_section()
    except Exception as error:
        st.error(f"This section hit a problem: {error}")

with tab_review:
    try:
        wheat_review.render(data, wheat_closes(pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d %H")))
    except Exception as error:
        st.error(f"This section hit a problem: {error}")

with tab_research:
    try:
        if "lab" in data:
            wheat_lab.render(*data["lab"], prices)
        else:
            st.info("This test couldn't load its data just now. Please try again later.")
    except Exception as error:
        st.error(f"This section hit a problem: {error}")

st.markdown("<div class='footer'><b>Market Tracker</b> is an independent research project. Nothing here is "
            "investment advice, and past reactions are no guarantee of future ones. Data: Yahoo Finance (wheat "
            "futures and the WEAT fund), USDA, CFTC, FRED / Federal Reserve, Media Cloud, publishers' news feeds, "
            "Benzinga via Alpaca.</div>", unsafe_allow_html=True)
