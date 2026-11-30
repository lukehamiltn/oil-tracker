"""
"Popular wheat rules, tested" (Research tab on /wheat): six common beliefs
about wheat turned into own-wheat-or-cash rules and tested the same way as the
oil, gas and gold rules (backtest.py). The page leads with the verdict, worked
out from the results each time.

"Owning wheat" means owning WEAT, the biggest wheat fund (from late 2011),
which is how an ordinary investor buys wheat: it holds CBOT wheat futures and
has to roll them, which the fund's price already includes. So the "build"
period here is 2011-2016 only.

THE GOLDEN RULE: on any day, a rule may only use what was public by that
day's close (dollar index: a week later; CFTC positioning: the Monday after
its Friday release; a news spike: the next trading day's close).

The rules are the textbook ideas, written down BEFORE looking at any results.
"""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import backtest as bt
import gas_lab
import market_data as md
import news
import strategies as strat
import ui

FUND = "WEAT"
SPRING = [3, 4, 5]          # March to May: the Northern Hemisphere crop's weather scares


def build_features(fund: pd.Series, timelines: pd.DataFrame) -> pd.DataFrame:
    days = fund.index
    f = pd.DataFrame(index=days)
    f["price"] = fund
    f["trend_gap_pct"] = strat.trend_gap(fund)
    f["dollar_vs_50d_pct"] = strat.dollar_trend(md.load_dollar(), days)
    cot = md.load_cot("cot_wheat")
    net = (cot["mm_long"] - cot["mm_short"]) / cot["open_interest"] * 100
    rank = net.rolling(156, min_periods=52).apply(lambda w: (w < w[-1]).mean(), raw=True)
    f["mm_positioning_rank"] = strat._as_of(rank, cot["report_date"] + pd.Timedelta(days=6), days)
    for topic, column in [("wheat_blacksea", "blacksea_news"), ("wheat_weather", "weather_news")]:
        f[column] = 0.0
        if not timelines.empty:
            spikes = news.all_spikes(timelines)
            spikes = spikes[spikes["topic"] == topic]
            f[column] = gas_lab._hold_after(days, spikes["spike_day"], 5, side="right")
    if not timelines.empty:
        f.attrs["news_start"] = timelines["date"].min()
    return f


def buy_and_hold(f):
    return pd.Series(1.0, index=f.index)


def trend_200d(f):
    gap = f["trend_gap_pct"]
    return (gap > 0).astype(float).where(gap.notna())


def spring_weather(f):
    """Own wheat from March to May, when the crop's weather scares come."""
    return pd.Series(f.index.month.isin(SPRING).astype(float), index=f.index)


def weak_dollar(f):
    d = f["dollar_vs_50d_pct"]
    return (d < 0).astype(float).where(d.notna())


def crowded_short(f):
    rank = f["mm_positioning_rank"]
    return (rank <= 0.25).astype(float).where(rank.notna())


def _news(f, column):
    start = f.attrs.get("news_start")
    return f[column].where(f.index >= start) if start is not None else f[column]


def blacksea_news(f):
    return _news(f, "blacksea_news")


def weather_news(f):
    return _news(f, "weather_news")


STRATEGIES = {
    "buy_and_hold": ("Buy and hold (benchmark)", buy_and_hold, "#898781"),
    "trend_200d": ("Trend: above 200-day average", trend_200d, "#2a78d6"),
    "spring_weather": ("March to May", spring_weather, "#1baf7a"),
    "weak_dollar": ("Weak dollar", weak_dollar, "#e87ba4"),
    "crowded_short": ("Hedge funds crowded short", crowded_short, "#eda100"),
    "blacksea_news": ("Black Sea news", blacksea_news, "#6250d6"),
    "weather_news": ("Crop weather news", weather_news, "#eb6834"),
}
CLAIMS = {
    "trend_200d": ("“Buy wheat when it's in an uptrend”",
                   "Owns wheat while the fund's price is above its average of the last 200 trading days."),
    "spring_weather": ("“Buy wheat before the spring weather scares”",
                       "Owns wheat every year from March 1 to May 31, while the Northern Hemisphere crop is "
                       "most exposed to drought and frost, and sits in cash the rest of the year."),
    "weak_dollar": ("“Buy wheat when the dollar weakens”",
                    "Owns wheat while the U.S. dollar index is below its 50-day average (a weak dollar makes U.S. "
                    "wheat cheaper abroad)."),
    "crowded_short": ("“Buy wheat when everyone else is bearish”",
                      "Owns wheat when hedge funds are more pessimistic about wheat than they've been 75% of the "
                      "time over the past 3 years (CFTC positioning). Funds are often heavily short wheat."),
    "blacksea_news": ("“Buy wheat when the Black Sea is in the news”",
                      "Buys the day after a news spike about Russian and Ukrainian grain exports and holds for a "
                      "week (news history starts in 2015)."),
    "weather_news": ("“Buy wheat on drought news”",
                     "Buys the day after a news spike about drought and crop weather and holds for a week."),
}
TEST = "Test 2017-now"


def run_all(f: pd.DataFrame):
    return bt.run_rules(f, STRATEGIES)


def render(results: dict, table: pd.DataFrame, futures: pd.Series) -> None:
    """`futures`: the wheat futures price, shown next to the fund's for comparison."""
    test = table[table["period"] == TEST].set_index("strategy")
    hold = test.loc["buy_and_hold"]
    rules = test.drop(index="buy_and_hold")
    rules = rules[rules["trades"] > 0]
    beat = rules[rules["annual_return_pct"] > hold["annual_return_pct"]]
    gained = rules[rules["annual_return_pct"] > 0]
    safer = rules[rules["sharpe"] > hold["sharpe"]]
    best = rules["annual_return_pct"].idxmax()
    fund = results["buy_and_hold"]
    fund_change = ((1 + fund.loc[fund.index >= bt.SPLIT, "return"]).prod() - 1) * 100
    futures = futures[futures.index >= bt.SPLIT]
    futures_change = (futures.iloc[-1] / futures.iloc[0] - 1) * 100 if len(futures) > 1 else None

    st.subheader("Popular wheat rules, tested", anchor=False)
    st.markdown("You'll often read that wheat rises on drought, on trouble in the Black Sea or when the dollar "
                "weakens. We turned six of these beliefs into simple rules that decide each day whether to **own "
                "wheat or sit in cash**, using only what was public at the time, and compared each one with "
                "simply holding wheat.")
    headline = (f"None of the {len(rules)} rules beat simply holding wheat since 2017" if beat.empty else
                f"{len(beat)} of the {len(rules)} rules beat simply holding wheat since 2017")
    if len(beat) and len(gained) < len(beat):
        headline += f", but {'none' if gained.empty else f'only {len(gained)}'} made money"
    with st.container(border=True):
        ui.eyebrow("The verdict")
        st.markdown(f"<div class='dialog-topic'>{headline}</div>", unsafe_allow_html=True)
        st.markdown(f"Holding wheat returned **{hold['annual_return_pct']:.1f}% a year** from 2017 to now; the best "
                    f"rule, {CLAIMS[best][0]}, returned **{rules.loc[best, 'annual_return_pct']:.1f}%**. "
                    + ("None did better after allowing for risk." if safer.empty else
                       f"After allowing for risk, {len(safer)} did better than holding: "
                       + ", ".join(CLAIMS[k][0] for k in safer.index) + "."))
        for key in gained.index:
            luck = gas_lab.one_year_wonder(results[key])
            if luck:
                year, gain, without = luck
                st.markdown(f"**But look closer at {CLAIMS[key][0]}:** almost all of it came from **{year}** "
                            f"({gain:+.0f}% that year); without {year} it made **{without:+.1f}% a year**. "
                            "One exceptional year is not a pattern you can count on.")
        if futures_change is not None and fund_change < futures_change - 20:
            st.markdown(f"**Why holding did badly:** wheat futures changed **{futures_change:+.0f}%** over that "
                        f"time, but the wheat fund changed **{fund_change:+.0f}%**. A fund can't store wheat, so it "
                        "holds futures and swaps them for later ones before delivery; wheat for later months "
                        "usually costs more, so it keeps selling cheap and buying dear. Any rule that spends time "
                        "in cash dodges part of that, so beating *holding* is a low bar: the fairer test is "
                        "whether a rule **made money**.")

    st.write("")
    st.markdown("**Each belief, 2017 to now**")
    cards = []
    for key, row in rules.iterrows():
        good = row["annual_return_pct"] > max(hold["annual_return_pct"], 0)
        cards.append((CLAIMS[key][0], f"{row['annual_return_pct']:.1f}% a year",
                      f"vs {hold['annual_return_pct']:.1f}% holding wheat · worst drop {row['max_drawdown_pct']:.0f}% "
                      f"(holding: {hold['max_drawdown_pct']:.0f}%) · owned wheat {row['time_in_market_pct']:.0f}% "
                      "of the time", "#1d8a5e" if good else "#c43a39"))
    ui.kpi_row(cards, columns=3)
    ui.tip("Green: the rule made money AND beat holding wheat. Red: it lost money, or did worse than holding.",
           "Colours")

    st.write("")
    st.markdown("**Growth of $10,000**")
    fig = go.Figure()
    for key, res in results.items():
        equity = 10_000 * (1 + res["return"]).cumprod()
        is_hold = key == "buy_and_hold"
        fig.add_trace(go.Scatter(
            x=equity.index, y=equity.values, mode="lines",
            name="Holding wheat (WEAT fund)" if is_hold else CLAIMS[key][0].strip("“”"),
            line=dict(color="#1d1d1b" if is_hold else STRATEGIES[key][2], width=2.6 if is_hold else 1.3),
            opacity=1 if is_hold else 0.75, hovertemplate="$%{y:,.0f}"))
    fig.add_hline(y=10_000, line_color=ui.MUTED, line_width=1)
    fig.add_vline(x=pd.Timestamp(bt.SPLIT), line_color=ui.MUTED, line_dash="dot")
    fig.add_annotation(x=pd.Timestamp(bt.SPLIT), y=0.98, yref="paper", yanchor="top", xanchor="left",
                       showarrow=False, text=" Test period →", font=dict(size=11, color=ui.MUTED))
    ui.base_layout(fig, 460, hovermode="x unified", yaxis_type="log", yaxis_title="Value (log scale)",
                   yaxis_tickprefix="$")
    fig.update_layout(margin=dict(l=8, r=8, t=60, b=8))
    st.plotly_chart(fig, width="stretch", config=ui.CHART_CONFIG, key="wheat_lab_equity")
    ui.tip("The thick black line is simply holding the wheat fund (WEAT); the thin grey line is where you started. "
           "Log scale: equal vertical distances = equal % changes. The fund's closes already include its fees and "
           "the cost of rolling its futures.")

    with st.expander("How the test works, and every number"):
        st.markdown(f"""
- **Owning wheat = owning WEAT**, the biggest wheat fund, from late 2011, so the comparison period is
  2011–2016 rather than 2007–2016.
- **Fair rules.** Each rule only uses information public by that day's close: the dollar index from a week
  later, hedge-fund positioning from the Monday after its Friday release, and a day's news count from the next
  trading day.
- **Costs.** Every buy or sell costs {bt.COST_PCT:.2f}%.
- **No tuning.** The rules are the textbook versions, written down before any results were seen.
""")
        for key, (claim, how) in CLAIMS.items():
            st.markdown(f"**{claim}**: {how}")
        shown = table[(table["trades"] > 0) | (table["strategy"] == "buy_and_hold")]
        shown = shown.assign(label=["Holding wheat" if k == "buy_and_hold" else CLAIMS[k][0]
                                    for k in shown["strategy"]])
        st.dataframe(shown.set_index(["label", "period"])[["annual_return_pct", "annual_volatility_pct", "sharpe",
                                                           "max_drawdown_pct", "time_in_market_pct", "trades"]],
                     width="stretch", key="wheat_lab_table", column_config={
            "annual_return_pct": st.column_config.NumberColumn("Return / year", format=ui.PCT),
            "annual_volatility_pct": st.column_config.NumberColumn("Volatility", format="%.1f%%"),
            "sharpe": st.column_config.NumberColumn("Sharpe", format="%.2f"),
            "max_drawdown_pct": st.column_config.NumberColumn("Worst drop", format="%.1f%%"),
            "time_in_market_pct": st.column_config.NumberColumn("Time owning wheat", format="%.0f%%"),
            "trades": st.column_config.NumberColumn("Trades"),
        })
    st.caption("Not investment advice. Past results don't promise future ones, in either direction.")
