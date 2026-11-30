"""
"Popular gas rules, tested" (Research tab on /gas): six common beliefs about
natural gas ("buy before winter", "buy when storage is low"...) turned into
simple own-gas-or-cash rules and tested on past prices the same way as the
oil Strategy lab and the gold Research tab (backtest.py). The page leads with
the verdict, worked out from the results each time.

WHAT "OWNING GAS" MEANS HERE: the UNG fund, the biggest natural gas fund,
which is how an ordinary investor buys gas. Henry Hub's spot price can't be
bought, and it has one-day jumps of 300% on freezing days that no fund ever
had: a rule that happened to own spot gas on one of those days would look
brilliant by luck. UNG holds futures and has to roll them every month, which
has cost it most of its value since 2007; the page shows that next to the
spot price so the comparison is honest.

THE GOLDEN RULE (as for oil and gold): on any day, a rule may only use what
was public by that day's close.
  - EIA storage report: out Thursdays at 10:30am ET -> usable that day's close
  - CFTC positioning: as of Tuesday, released Friday afternoon -> usable from
    the following Monday's close
  - News spikes (Media Cloud): a day's count is complete at midnight UTC ->
    usable from the NEXT trading day's close

The rules are the textbook ideas, written down BEFORE looking at any results,
over the same build (2007-2016) and test (2017-now) periods as the oil and
gold rules. Don't tune them by peeking at the 2017+ numbers.
"""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import backtest as bt
import gas_storage as gs
import market_data as md
import news
import strategies as strat
import ui

FUND = "UNG"
EUROPE_TOPIC = "gas_europe"            # "Europe & Russia gas supply"
WINTER_RUN_UP = [9, 10, 11]            # September to November, before the heating season
TIGHTER = ["draw", "big_draw"]         # storage reports tighter than normal for the week


def _hold_after(days: pd.DatetimeIndex, dates, hold_days: int, side: str) -> pd.Series:
    """1 for `hold_days` trading days starting on each date's trading day
    (side="left": that day if it is one; "right": the next trading day)."""
    start = days.searchsorted(pd.DatetimeIndex(dates), side=side)
    start = start[start < len(days)]
    hit = pd.Series(0.0, index=days)
    hit.iloc[start] = 1.0
    return hit.rolling(hold_days, min_periods=1).max()


def build_features(fund: pd.Series, storage: pd.Series, timelines: pd.DataFrame) -> pd.DataFrame:
    """One row per trading day with everything a gas rule may look at."""
    days = fund.index
    f = pd.DataFrame(index=days)
    f["price"] = fund
    f["trend_gap_pct"] = strat.trend_gap(fund)

    # Storage vs the 5-year average, known from the day each report came out
    vs = gs.vs_five_year_history(storage)
    f["storage_vs_5yr_pct"] = strat._as_of(vs, vs.index, days)

    # Reports tighter than normal for the week: buy at that day's close, hold a week
    events = gs.build_events(storage, start="2000-01-01")
    tight = events[events["category"].isin(TIGHTER)]
    f["tight_report"] = _hold_after(days, tight["date"], 5, side="left")
    f.attrs["storage_start"] = events["date"].min()

    cot = md.load_cot("cot_gas")
    net = (cot["mm_long"] - cot["mm_short"]) / cot["open_interest"] * 100
    rank = net.rolling(156, min_periods=52).apply(lambda w: (w < w[-1]).mean(), raw=True)
    f["mm_positioning_rank"] = strat._as_of(rank, cot["report_date"] + pd.Timedelta(days=6), days)

    f["europe_news"] = 0.0
    if not timelines.empty:
        spikes = news.all_spikes(timelines)
        spikes = spikes[spikes["topic"] == EUROPE_TOPIC]
        f["europe_news"] = _hold_after(days, spikes["spike_day"], 5, side="right")
        f.attrs["news_start"] = timelines["date"].min()
    return f


# The rules: each takes the features table and returns 1 (own gas) or 0 (cash) per day
def buy_and_hold(f):
    return pd.Series(1.0, index=f.index)


def trend_200d(f):
    gap = f["trend_gap_pct"]
    return (gap > 0).astype(float).where(gap.notna())


def winter_run_up(f):
    """Own gas from September to November, while the market prepares for winter."""
    return pd.Series(f.index.month.isin(WINTER_RUN_UP).astype(float), index=f.index)


def low_storage(f):
    """Own gas while storage is below its 5-year average for the week (tight supply)."""
    d = f["storage_vs_5yr_pct"]
    return (d < 0).astype(float).where(d.notna())


def tight_report(f):
    """After a storage report tighter than normal, buy at that day's close and hold a week."""
    start = f.attrs.get("storage_start")
    return f["tight_report"].where(f.index >= start) if start is not None else f["tight_report"]


def crowded_short(f):
    """Contrarian: own gas when hedge funds are more bearish than they've been
    75% of the time in the last 3 years."""
    rank = f["mm_positioning_rank"]
    return (rank <= 0.25).astype(float).where(rank.notna())


def europe_news(f):
    """After a news spike about Europe's and Russia's gas supply, buy at the
    next close and hold for a week. News history starts in 2015."""
    start = f.attrs.get("news_start")
    return f["europe_news"].where(f.index >= start) if start is not None else f["europe_news"]


STRATEGIES = {
    "buy_and_hold": ("Buy and hold (benchmark)", buy_and_hold, "#898781"),
    "trend_200d": ("Trend: above 200-day average", trend_200d, "#2a78d6"),
    "winter_run_up": ("September to November", winter_run_up, "#6250d6"),
    "low_storage": ("Storage below normal", low_storage, "#1baf7a"),
    "tight_report": ("Tighter storage report", tight_report, "#eb6834"),
    "crowded_short": ("Hedge funds crowded short", crowded_short, "#eda100"),
    "europe_news": ("Europe supply news", europe_news, "#e87ba4"),
}


def run_all(f: pd.DataFrame):
    """Backtest every rule (same costs and periods as the oil and gold labs)."""
    return bt.run_rules(f, STRATEGIES)


# Page: "Popular gas rules, tested" ----------------------------------------------
CLAIMS = {
    "trend_200d": ("“Buy gas when it's in an uptrend”",
                   "Owns gas while the fund's price is above its average of the last 200 trading days."),
    "winter_run_up": ("“Buy gas before winter”",
                      "Owns gas every year from September 1 to November 30, the run-up to the heating "
                      "season, and sits in cash the rest of the year."),
    "low_storage": ("“Buy gas when storage is low”",
                    "Owns gas while the latest weekly storage level is below its average for that week over "
                    "the previous 5 years (storage data from 2010)."),
    "tight_report": ("“Buy gas after a bullish storage report”",
                     "After a weekly storage report tighter than normal for that week (a smaller injection "
                     "or bigger withdrawal), buys at that day's close and holds for a week."),
    "crowded_short": ("“Buy gas when everyone else is bearish”",
                      "Owns gas when hedge funds are more pessimistic about gas than they've been 75% of the "
                      "time over the past 3 years (CFTC positioning)."),
    "europe_news": ("“Buy gas when Europe's supply is in the news”",
                    "Buys the day after a news spike about Europe's and Russia's gas supply and holds for a "
                    "week (news history starts in 2015)."),
}
TEST = "Test 2017-now"


def one_year_wonder(res: pd.DataFrame) -> tuple[int, float, float] | None:
    """If a rule's test-period gain depends on its single best year, returns
    (that year, its % gain, the rule's % a year without it); else None."""
    r = res.loc[res.index >= bt.SPLIT, "return"]
    by_year = (1 + r).groupby(r.index.year).prod() - 1
    if by_year.empty:
        return None
    best = by_year.idxmax()
    rest = r[r.index.year != best]
    years = len(rest) / bt.TRADING_DAYS
    without = ((1 + rest).prod() ** (1 / years) - 1) * 100 if years > 0 else 0.0
    return (int(best), by_year[best] * 100, without) if without <= 1 else None


def render(results: dict, table: pd.DataFrame, spot: pd.Series) -> None:
    """`spot`: Henry Hub's spot price, shown next to the fund's for comparison."""
    test = table[table["period"] == TEST].set_index("strategy")
    hold = test.loc["buy_and_hold"]
    rules = test.drop(index="buy_and_hold")
    rules = rules[rules["trades"] > 0]
    beat = rules[rules["annual_return_pct"] > hold["annual_return_pct"]]
    gained = rules[rules["annual_return_pct"] > 0]
    best = rules["annual_return_pct"].idxmax()
    fund = results["buy_and_hold"]
    fund_change = ((1 + fund.loc[fund.index >= bt.SPLIT, "return"]).prod() - 1) * 100
    spot = spot[spot.index >= bt.SPLIT]
    spot_change = (spot.iloc[-1] / spot.iloc[0] - 1) * 100 if len(spot) > 1 else None

    st.subheader("Popular gas rules, tested", anchor=False)
    st.markdown("You'll often read that natural gas rises before winter, when storage runs low or when Europe's "
                "supply is under threat. We turned six of these beliefs into simple rules that decide each day "
                "whether to **own gas or sit in cash**, using only what was public at the time, and compared "
                "each one with simply holding gas.")

    if beat.empty:
        headline = f"None of the {len(rules)} rules beat simply holding gas since 2017"
    else:
        headline = (f"{len(beat)} of the {len(rules)} rules beat simply holding gas since 2017, "
                    f"but {'none' if gained.empty else f'only {len(gained)}'} made money")
        if len(gained) == len(rules):
            headline = f"{len(beat)} of the {len(rules)} rules beat simply holding gas since 2017, and all made money"
    with st.container(border=True):
        ui.eyebrow("The verdict")
        st.markdown(f"<div class='dialog-topic'>{headline}</div>", unsafe_allow_html=True)
        st.markdown(f"Holding gas returned **{hold['annual_return_pct']:.1f}% a year** from 2017 to now; the best "
                    f"rule, {CLAIMS[best][0]}, returned **{rules.loc[best, 'annual_return_pct']:.1f}%**."
                    + ("" if gained.empty else " Rules that made money: "
                       + ", ".join(CLAIMS[k][0] for k in gained.index) + "."))
        for key in gained.index:
            luck = one_year_wonder(results[key])
            if luck:
                year, gain, without = luck
                st.markdown(f"**But look closer at {CLAIMS[key][0]}:** almost all of it came from **{year}** "
                            f"({gain:+.0f}% that year); without {year} it made **{without:+.1f}% a year**. "
                            f"One exceptional year is not a pattern you can count on.")
        if spot_change is not None and fund_change < spot_change - 20:
            st.markdown(f"**Why holding did so badly:** Henry Hub's price changed **{spot_change:+.0f}%** over that "
                        f"time, but the gas fund lost **{-fund_change:.0f}%**. You can't store gas in a fund, so it "
                        "holds next month's futures and has to swap them for the following month's before "
                        "delivery. Gas for later months usually costs more, so the fund keeps selling cheap and "
                        "buying dear. Any rule that spends time in cash dodges part of that cost, so beating "
                        "*holding* is a low bar. The fairer test is whether a rule **made money**.")
        else:
            st.markdown("**Why, most likely:** the things these rules watch (storage, the season, the news) are "
                        "watched by every gas trader too, so they're usually in the price before an ordinary "
                        "investor can act on them.")

    st.write("")
    st.markdown("**Each belief, 2017 to now**")
    cards = []
    for key, row in rules.iterrows():
        good = row["annual_return_pct"] > max(hold["annual_return_pct"], 0)
        cards.append((CLAIMS[key][0], f"{row['annual_return_pct']:.1f}% a year",
                      f"vs {hold['annual_return_pct']:.1f}% holding gas · worst drop {row['max_drawdown_pct']:.0f}% "
                      f"(holding: {hold['max_drawdown_pct']:.0f}%) · owned gas {row['time_in_market_pct']:.0f}% "
                      "of the time", "#1d8a5e" if good else "#c43a39"))
    ui.kpi_row(cards, columns=3)
    ui.tip("Green: the rule made money AND beat holding gas. Red: it lost money, or did worse than holding.",
           "Colours")

    st.write("")
    st.markdown("**Growth of $10,000**")
    fig = go.Figure()
    for key, res in results.items():
        equity = 10_000 * (1 + res["return"]).cumprod()
        is_hold = key == "buy_and_hold"
        fig.add_trace(go.Scatter(
            x=equity.index, y=equity.values, mode="lines",
            name="Holding gas (UNG fund)" if is_hold else CLAIMS[key][0].strip("“”"),
            line=dict(color="#1d1d1b" if is_hold else STRATEGIES[key][2], width=2.6 if is_hold else 1.3),
            opacity=1 if is_hold else 0.75, hovertemplate="$%{y:,.0f}"))
    fig.add_hline(y=10_000, line_color=ui.MUTED, line_width=1)
    fig.add_vline(x=pd.Timestamp(bt.SPLIT), line_color=ui.MUTED, line_dash="dot")
    fig.add_annotation(x=pd.Timestamp(bt.SPLIT), y=0.98, yref="paper", yanchor="top", xanchor="left",
                       showarrow=False, text=" Test period →", font=dict(size=11, color=ui.MUTED))
    ui.base_layout(fig, 460, hovermode="x unified", yaxis_type="log", yaxis_title="Value (log scale)",
                   yaxis_tickprefix="$")
    fig.update_layout(margin=dict(l=8, r=8, t=60, b=8))
    st.plotly_chart(fig, width="stretch", config=ui.CHART_CONFIG, key="gas_lab_equity")
    ui.tip("The thick black line is simply holding the gas fund; the thin grey line is where you started "
           "($10,000). Log scale: equal vertical distances = equal % changes. Based on the UNG fund's daily "
           "closes, which already include its fees and the cost of rolling its futures.")

    with st.expander("How the test works, and every number"):
        st.markdown(f"""
- **Owning gas = owning UNG**, the biggest natural gas fund, since 2007. Henry Hub's spot price can't be
  bought, and it has one-day jumps of 300% on freezing days that no fund ever had.
- **Fair rules.** Each rule only uses information public by that day's close: a storage report counts from
  the day it comes out (10:30am ET), hedge-fund positioning from the Monday after its Friday release, and a
  day's news count from the next trading day.
- **Costs.** Every buy or sell costs {bt.COST_PCT:.2f}%.
- **No tuning.** The rules are the textbook versions, written down before any results were seen, and their
  settings were not adjusted afterwards. With enough tries, some setting always looks good on past prices
  by luck, and then fails.
- **Not tested: the weather forecast.** It's the biggest driver of gas, but we don't have a record of what
  the forecasts said on each past day, and using the weather that actually happened would be cheating.
- **Two periods.** 2007–2016 is shown for comparison (storage rules only start in 2013, when there are enough
  past years to say what's normal); 2017–now is the main test.
""")
        for key, (claim, how) in CLAIMS.items():
            st.markdown(f"**{claim}**: {how}")
        results_table(table)
    st.caption("Not investment advice. Past results don't promise future ones, in either direction.")


@st.fragment
def results_table(table: pd.DataFrame) -> None:
    period = st.segmented_control("Period", [TEST, "Build 2007-2016"], default=TEST,
                                  key="gas_lab_period") or TEST
    shown = table[(table["period"] == period) & ((table["trades"] > 0) | (table["strategy"] == "buy_and_hold"))]
    shown = shown.assign(label=["Holding gas" if k == "buy_and_hold" else CLAIMS[k][0]
                                for k in shown["strategy"]])
    st.dataframe(shown.set_index("label")[["annual_return_pct", "annual_volatility_pct", "sharpe",
                                           "max_drawdown_pct", "time_in_market_pct", "trades"]],
                 width="stretch", key="gas_lab_table", column_config={
        "label": st.column_config.TextColumn("Rule"),
        "annual_return_pct": st.column_config.NumberColumn("Return / year", format=ui.PCT),
        "annual_volatility_pct": st.column_config.NumberColumn("Volatility", format="%.1f%%"),
        "sharpe": st.column_config.NumberColumn("Sharpe", format="%.2f",
                                                help="Return per unit of risk. Higher is better; above ~0.5 is decent."),
        "max_drawdown_pct": st.column_config.NumberColumn("Worst drop", format="%.1f%%"),
        "time_in_market_pct": st.column_config.NumberColumn("Time owning gas", format="%.0f%%"),
        "trades": st.column_config.NumberColumn("Trades"),
    })
