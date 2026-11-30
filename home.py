"""The homepage: every market the website covers, as a card with its live
price, a 3-month mini chart and a button into that market's own site. Below
them, the markets side by side (cross_market.py): the week across markets,
stories that moved several markets, and which markets are moving together."""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import alerts
import cross_market as cm
import event_study as es
import live_prices
import sites
import ui

ui.apply_styles()


@st.cache_data(ttl=5 * 60, show_spinner=False)
def _quote(market: str):
    return live_prices.quote(market)


@st.cache_data(ttl=60 * 60, show_spinner=False)
def _closes(market: str) -> pd.Series:
    return live_prices.daily_closes(market, span="3mo")


# (distinct names: every page runs under the same name, so Streamlit's cache
# can't tell two functions with identical code on different pages apart)
@st.cache_resource(ttl=6 * 60 * 60, show_spinner="Loading every market's history...")
def home_cross_data() -> dict:
    try:
        brent = es.load_prices("BRENT")
        stale = brent.empty or (pd.Timestamp.now() - brent.index[-1]).days > 4
    except Exception:
        stale = True
    return cm.build(download=stale)


@st.cache_data(ttl=30 * 60, show_spinner=False)
def home_cross_prices(hour: str) -> dict:
    return cm.extended(home_cross_data())


now = pd.Timestamp.now(tz="America/New_York")
st.markdown(
    f'<div class="dateline">{now:%A}, {now:%B} {now.day}, {now:%Y}</div>'
    f'<div class="masthead">{ui.LOGO}<div><div class="wordmark">Market Tracker</div>'
    '<div class="dek">Commodity news set against similar moments in the past, and what the '
    'market did next. Pick a market to explore.</div></div></div>', unsafe_allow_html=True)
st.write("")


def sparkline(closes: pd.Series, color: str, key: str) -> None:
    if closes.empty:
        return
    up = closes.iloc[-1] >= closes.iloc[0]
    line = "#1d8a5e" if up else "#c43a39"
    fig = go.Figure(go.Scatter(x=closes.index, y=closes.values, mode="lines", line=dict(color=line, width=2),
                               fill="tozeroy", fillcolor=ui.rgba(line, 0.08),
                               hovertemplate="%{x|%b %-d}: $%{y:.2f}<extra></extra>"))
    low, high = closes.min(), closes.max()
    pad = (high - low) * 0.15 or 1
    fig.update_layout(height=110, margin=dict(l=0, r=0, t=4, b=0), showlegend=False,
                      xaxis=dict(visible=False), yaxis=dict(visible=False, range=[low - pad, high + pad]),
                      plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)")
    st.plotly_chart(fig, width="stretch", config=ui.CHART_CONFIG, key=key)


cols = st.columns(len(sites.SITES) + 1, gap="medium")
for col, site in zip(cols, sites.SITES):
    with col.container(border=True, key=f"market_{site['key']}"):
        st.markdown(f"<div class='market-name' style='color:{site['color']}'>{site['name']}</div>",
                    unsafe_allow_html=True)
        q = _quote(site["live"])
        closes = _closes(site["live"])
        if q:
            change = q["change_pct"] or 0
            arrow, tone = ("▲", "#1d8a5e") if change >= 0 else ("▼", "#c43a39")
            three = ((closes.iloc[-1] / closes.iloc[0] - 1) * 100) if len(closes) > 1 else None
            st.markdown(
                f"<div class='kpi-label'>{site['price_label']}</div>"
                f"<div class='market-price'>${q['price']:,.2f} <span class='market-unit'>{site['unit']}</span></div>"
                f"<div class='kpi-note' style='color:{tone}'>{arrow} {change:+.1f}% today"
                + (f"<span style='color:#898781'> · {three:+.0f}% over 3 months</span>" if three is not None else "")
                + "</div>", unsafe_allow_html=True)
        else:
            st.caption("Live price unavailable right now.")
        sparkline(closes, site["color"], f"spark_{site['key']}")
        st.markdown(f"<div class='market-blurb'>{site['blurb']}</div>"
                    + "".join(f"<span class='market-chip'>{f}</span>" for f in site["features"]),
                    unsafe_allow_html=True)
        if st.button(f"Open the {site['name'].lower()} site →", key=f"open_{site['key']}", type="primary",
                     width="stretch"):
            st.switch_page(site["page"])

with cols[-1].container(border=True, key="market_soon"):
    st.markdown("<div class='market-name' style='color:#898781'>More markets</div>"
                "<div class='market-blurb'>Wheat and copper are next on the list: each with its own "
                "news topics, scheduled reports and history of how prices reacted.</div>"
                "<span class='market-chip'>Coming soon</span>", unsafe_allow_html=True)

st.write("")
st.write("")
head, button = st.columns([3, 1], vertical_alignment="bottom")
head.subheader("Across markets", anchor=False)
button.link_button("Weekly recap alerts", alerts.WEEKLY_SUBSCRIBE_URL, width="stretch",
                   help="A free push notification (ntfy app or browser) every Saturday: how oil, gas, gold and "
                        "the dollar moved that week, the biggest stories and how each market reacted.")
tab_week, tab_shared, tab_together = st.tabs(["The week across markets", "Stories that moved several markets",
                                              "Moving together?"])
try:
    cross = home_cross_data()
    cross_prices = home_cross_prices(pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d %H"))
except Exception as error:
    cross = None
    st.error(f"This section hit a problem: {error}")
if cross is not None:
    for tab, section in [(tab_week, lambda: cm.week_section(cross, cross_prices,
                                                            {m: _closes(m) for m in cm.MARKETS})),
                         (tab_shared, lambda: cm.shared_section(cross, cross_prices)),
                         (tab_together, lambda: cm.together_section(cross_prices))]:
        with tab:
            try:
                section()
            except Exception as error:
                st.error(f"This section hit a problem: {error}")

st.write("")
st.markdown(
    "<div class='footer'><b>Market Tracker</b> is an independent research project. Nothing here is investment "
    "advice, and past reactions are no guarantee of future ones. Live prices are futures, about 10 minutes "
    "delayed.</div>", unsafe_allow_html=True)
