"""
News: match today's oil news to similar moments in the past, and show what
the oil market did next.

Source: the GDELT Project (gdeltproject.org), a free database that monitors
news worldwide. For each news TOPIC (e.g. "attacks on tankers") we save how
much of the world's news coverage it got every day since 2017.

The latest headlines, the search box and a second, market-news view of each
topic come from market_news.py (Alpaca/Benzinga), because GDELT's rate
limits make live requests from the website unreliable.

A "news spike" is a day when a topic suddenly got far more coverage than
usual (at least 3x its normal share of all news). Each spike is treated as
an event, and we measure how Brent moved afterwards - just like the OPEC+,
EIA and Fed event studies.

The history is refreshed once a day by a GitHub Action
(.github/workflows/news.yml), which saves it to news_data/timelines.csv, so
the website loads it instantly instead of querying GDELT on every visit.

Run it with:
    python news.py update           refresh the topic history (slow: GDELT rate limits)
"""

import re
import sys
import time
from pathlib import Path

import pandas as pd
import requests

GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
HISTORY_START = "20170101000000"     # GDELT's searchable history starts in 2017
TIMELINES_PATH = Path(__file__).parent / "news_data" / "timelines.csv"

# How a spike is defined (chosen for a sensible NUMBER of spikes per topic,
# never by looking at what oil did afterwards)
SPIKE_RATIO = 3.0        # coverage at least 3x its normal share...
MIN_ARTICLES = 20        # ...with at least this many articles that day
BASELINE_DAYS = 60       # "normal" = median share over the previous 60 days
COOLDOWN_DAYS = 30       # a new spike needs 30 days of separation

# Each topic: label, GDELT search query, headline keywords (regex), colour
TOPICS = {
    "shipping": {
        "label": "Attacks on tankers & shipping lanes",
        "query": '(tanker OR "Strait of Hormuz" OR "Red Sea" OR Houthi) (attack OR seized OR missile OR drone)',
        "keywords": r"tanker|hormuz|red sea|houthi|shipping lane|bab.el.mandeb",
        "color": "#2a78d6",
    },
    "infrastructure": {
        "label": "Attacks & outages at oil facilities",
        "query": '(refinery OR pipeline OR oilfield OR "oil facility" OR "oil facilities") (attack OR explosion OR drone OR outage OR fire)',
        "keywords": r"refiner|pipeline|oil ?field|oil facilit|terminal|abqaiq|outage",
        "color": "#eb6834",
    },
    "sanctions": {
        "label": "Oil sanctions & embargoes",
        "query": '(sanctions OR embargo OR "price cap") (oil OR crude)',
        "keywords": r"sanction|embargo|price cap",
        "color": "#1baf7a",
    },
    "opec": {
        "label": "OPEC+ supply decisions",
        "query": "OPEC (output OR production OR cut OR cuts OR quota)",
        "keywords": r"opec",  # GDELT queries can't contain "+", so "OPEC" covers OPEC+
        "color": "#eda100",
    },
    "middle_east": {
        "label": "Middle East conflict",
        "query": '(Iran OR Israel OR Iraq OR Saudi OR Yemen) (war OR strike OR airstrike OR missile) oil',
        "keywords": r"\biran|israel|iraq|saudi|yemen|gaza|lebanon|hezbollah",
        "color": "#e87ba4",
    },
    "hurricane": {
        "label": "Hurricanes hitting U.S. oil",
        "query": 'hurricane ("Gulf of Mexico" OR "Gulf Coast" OR refineries OR offshore) oil',
        "keywords": r"hurricane|tropical storm|gulf of mexico|gulf coast",
        "color": "#008300",
        "months": [6, 7, 8, 9, 10, 11],   # Atlantic hurricane season (Jun-Nov)
    },
    "demand": {
        "label": "Oil demand & recession fears",
        # A worry about demand or the economy, in a story about oil prices
        # (picks out the 2015-16 crash, 2019 and 2022 slowdown fears, Covid)
        "query": '(recession OR "economic slowdown" OR "demand destruction" OR "demand fears" OR '
                 '"demand worries" OR "demand concerns" OR "weak demand" OR "oil demand" OR '
                 '"crude demand" OR "fuel demand") ("oil prices" OR "crude prices" OR '
                 '"oil price" OR "crude oil")',
        "keywords": r"demand|recession|slowdown|china.*(import|economy)",
        "color": "#6250d6",
    },
    "spr": {
        "label": "Strategic reserve releases",
        "query": '("Strategic Petroleum Reserve" OR "emergency oil stocks" OR "IEA release")',
        "keywords": r"strategic petroleum reserve|\bspr\b|emergency (oil )?stock|iea release",
        "color": "#e34948",
    },
}

# Natural gas topics (the gas page). Same fields as TOPICS; keys start with
# "gas_" so they never clash with the oil topics.
GAS_TOPICS = {
    "gas_lng": {
        "label": "LNG exports & terminals",
        "query": '("LNG" OR "liquefied natural gas") (export OR exports OR terminal OR outage OR shipment OR cargo)',
        "keywords": r"\blng\b|liquefied natural gas|freeport|sabine pass",
        "color": "#2a78d6",
    },
    "gas_weather": {
        "label": "Cold snaps & heat waves",
        "query": '("natural gas" OR "gas prices" OR "power demand") ("cold snap" OR "winter storm" OR '
                 '"polar vortex" OR "arctic blast" OR "heat wave" OR heatwave OR "deep freeze")',
        "keywords": r"cold snap|winter storm|polar vortex|arctic blast|heat ?wave|freeze|frigid|blizzard",
        "color": "#6250d6",
    },
    "gas_europe": {
        "label": "Europe & Russia gas supply",
        "query": '("natural gas" OR "gas supply" OR "gas supplies") (Russia OR Gazprom OR "Nord Stream" OR '
                 'Europe OR TTF OR Ukraine)',
        "keywords": r"gazprom|nord stream|\bttf\b|europe.{0,30}gas|russia.{0,30}gas|gas.{0,30}(europe|russia)",
        "color": "#e87ba4",
    },
    "gas_pipeline": {
        "label": "Pipeline & plant outages",
        "query": '("natural gas" OR "gas pipeline" OR "gas plant" OR "gas field") (explosion OR outage OR '
                 'shutdown OR leak OR "force majeure" OR fire)',
        "keywords": r"pipeline|outage|explosion|force majeure|shut ?down|leak",
        "color": "#eb6834",
    },
    "gas_hurricane": {
        "label": "Hurricanes in the Gulf",
        "query": 'hurricane ("Gulf of Mexico" OR "Gulf Coast" OR LNG OR offshore) ("natural gas" OR gas)',
        "keywords": r"hurricane|tropical storm|gulf of mexico|gulf coast",
        "color": "#008300",
        "months": [6, 7, 8, 9, 10, 11],
    },
}


# Gold topics (the gold page); keys start with "gold_".
GOLD_TOPICS = {
    "gold_fed": {
        "label": "Fed & interest rates",
        "query": '(gold OR bullion) ("Federal Reserve" OR "Fed chair" OR "rate cut" OR "rate cuts" OR '
                 '"rate hike" OR "rate hikes" OR "interest rates")',
        "keywords": r"\bfed\b|federal reserve|powell|warsh|rate cut|rate hike|interest rate|fomc|yields?\b",
        "color": "#2a78d6",
    },
    "gold_inflation": {
        "label": "Inflation worries",
        "query": '(gold OR bullion) (inflation OR "consumer prices" OR CPI OR stagflation)',
        "keywords": r"inflation|\bcpi\b|consumer prices|stagflation",
        "color": "#eb6834",
    },
    "gold_haven": {
        "label": "Safe-haven rush (wars & crises)",
        "query": '(gold OR bullion) ("safe haven" OR "safe-haven" OR "flight to safety")',
        "keywords": r"safe.haven|flight to safety|\bwar\b|crisis|turmoil|geopolitic|tariff",
        "color": "#e87ba4",
    },
    "gold_central_banks": {
        "label": "Central banks buying gold",
        "query": '("central bank" OR "central banks" OR "People\'s Bank of China" OR PBOC) '
                 '("gold reserves" OR "gold buying" OR "gold purchases" OR "bought gold" OR "buying gold")',
        "keywords": r"central banks?.{0,40}gold|gold.{0,40}central banks?|gold reserves|\bpboc\b",
        "color": "#1baf7a",
    },
    "gold_asia": {
        "label": "India & China demand",
        "query": 'gold (India OR China OR Chinese OR Indian) (demand OR imports OR jewellery OR jewelry)',
        "keywords": r"india|china|chinese|jewel|diwali|akshaya|shanghai gold",
        "color": "#6250d6",
    },
}


TOPIC_ALERTS = "https://ntfy.sh/mkttracker-q7rq-"     # + topic: one alert channel per topic


# Wheat topics (the wheat page); keys start with "wheat_".
WHEAT_TOPICS = {
    "wheat_blacksea": {
        "label": "Black Sea & Ukraine grain",
        "query": '(wheat OR grain) (Ukraine OR Russia OR "Black Sea" OR Odesa) (export OR exports OR corridor OR '
                 'port OR ports OR shipments OR attack)',
        "keywords": r"black sea|ukrain|russia|odesa|odessa|grain corridor|grain deal",
        "color": "#2a78d6",
    },
    "wheat_weather": {
        "label": "Drought & crop weather",
        "query": 'wheat (drought OR "dry weather" OR heatwave OR "heat wave" OR frost OR freeze OR flooding OR '
                 '"crop damage" OR "crop conditions")',
        "keywords": r"drought|dry weather|heat ?wave|frost|freeze|flood|crop (damage|condition|stress)|rain",
        "color": "#eb6834",
    },
    "wheat_bans": {
        "label": "Export bans & curbs",
        "query": 'wheat ("export ban" OR "export bans" OR "export curbs" OR "export restrictions" OR '
                 '"export quota" OR "export tax" OR "bans exports")',
        "keywords": r"export (ban|curb|restriction|quota|tax)|bans? (wheat )?exports",
        "color": "#e34948",
    },
    "wheat_usda": {
        "label": "USDA crop reports",
        "query": '(USDA OR WASDE) wheat (report OR forecast OR estimate OR outlook OR stocks OR acreage)',
        "keywords": r"\busda\b|wasde|crop report|acreage|ending stocks|crop progress",
        "color": "#1baf7a",
    },
    "wheat_demand": {
        "label": "Import demand (China, Egypt...)",
        "query": 'wheat (China OR Chinese OR Egypt OR Egyptian OR Algeria OR "Saudi") (import OR imports OR '
                 'purchase OR purchases OR tender OR buying)',
        "keywords": r"china|chinese|egypt|algeri|saudi|tender|imports?\b|purchases?",
        "color": "#6250d6",
    },
}


def alert_url(topic: str) -> str:
    """The ntfy channel that gets only this topic's spike alerts (alerts.py)."""
    return TOPIC_ALERTS + topic.replace("_", "-")


def topic_info(key: str) -> dict:
    """A topic's settings, oil, gas or gold."""
    return TOPICS.get(key) or GAS_TOPICS.get(key) or GOLD_TOPICS.get(key) or WHEAT_TOPICS.get(key) or {}


def classify_gold(title: str) -> list[str]:
    title = title.lower()
    return [key for key, t in GOLD_TOPICS.items() if re.search(t["keywords"], title)]


def classify_in(topics: dict, title: str) -> list[str]:
    """The topics (of a market's topic list) a headline is about."""
    title = str(title).lower()
    return [key for key, t in topics.items() if re.search(t["keywords"], title)]


def classify_gas(title: str) -> list[str]:
    title = title.lower()
    return [key for key, t in GAS_TOPICS.items() if re.search(t["keywords"], title)]


# ---------------------------------------------------------------------------
# A polite GDELT client: GDELT allows one request every 5 seconds
# ---------------------------------------------------------------------------
_last_request = [0.0]


def gdelt(params: dict, tries: int = 3, spacing: float = 6, timeout: float = 120,
          backoff: float = 45) -> dict:
    """Call GDELT politely, waiting out its rate limits. Only the daily
    GitHub job calls this; the website never asks GDELT anything live."""
    for attempt in range(tries):
        wait = spacing - (time.time() - _last_request[0])
        if wait > 0:
            time.sleep(wait)
        response = requests.get(GDELT_URL, params={**params, "format": "json"}, timeout=timeout)
        _last_request[0] = time.time()
        if response.status_code == 429:      # too many requests: back off
            if attempt < tries - 1:
                time.sleep(backoff * (attempt + 1))
            continue
        response.raise_for_status()
        try:
            return response.json()
        except ValueError:
            # Empty body = no results. Any text = GDELT explaining a problem with
            # the search (e.g. a disallowed character) - show it so it gets fixed.
            if response.text.strip():
                print(f"  GDELT said: {response.text.strip()[:200]}")
            return {}
    raise RuntimeError("GDELT is busy (rate limit). Please try again in a minute.")


def timeline(query: str, start: str = HISTORY_START, spacing: float = 6) -> pd.DataFrame:
    """Daily article counts for a query, plus all articles GDELT saw that day."""
    params = {"query": query, "mode": "timelinevolraw", "startdatetime": start,
              "enddatetime": pd.Timestamp.now(tz="UTC").strftime("%Y%m%d%H%M%S")}
    data = gdelt(params, spacing=spacing)
    points = (data.get("timeline") or [{}])[0].get("data", [])
    table = pd.DataFrame(points, columns=["date", "value", "norm"])
    table["date"] = pd.to_datetime(table["date"].str[:8])
    return table.rename(columns={"value": "articles", "norm": "all_articles"})


# ---------------------------------------------------------------------------
# History and spikes
# ---------------------------------------------------------------------------
def update(searches: dict | None = None, path: Path = TIMELINES_PATH) -> bool:
    """Bring every search's coverage history up to date (run daily).
    searches: {key: (label, query)}; defaults to the news TOPICS.

    Searches already saved only fetch the last 3 weeks (recent days get revised
    as GDELT finishes counting); new ones fetch the full history. Progress is
    saved after each one, so an interrupted run resumes where it stopped.
    If GDELT refuses one search (rate limit), we move on to the next; the job
    runs every 3 hours, so a refused search is retried soon.
    Returns False if any search was refused."""
    if searches is None:
        searches = {k: (t["label"], t["query"]) for k, t in TOPICS.items()}
    path.parent.mkdir(exist_ok=True)
    table = load_timelines(path)
    today = pd.Timestamp.now(tz="UTC").tz_localize(None).normalize()
    last_saved = table.groupby("topic")["date"].max()
    # Missing searches first (they matter most), then ones not refreshed today
    missing = [k for k in searches if k not in last_saved]
    stale = [k for k in searches if k in last_saved and last_saved[k] < today]
    all_ok = True
    for key in missing + stale:
        label, query = searches[key]
        if key in missing:
            start, kind = HISTORY_START, "full history"
        else:
            start, kind = (last_saved[key] - pd.Timedelta(days=21)).strftime("%Y%m%d000000"), "recent days"
        print(f"Fetching {kind}: {label}...")
        try:
            fresh = timeline(query, start=start, spacing=10)
        except (RuntimeError, requests.RequestException) as error:
            print(f"  Skipped for now ({error}); the next run will try again.")
            all_ok = False
            continue
        if fresh.empty:
            print("  (no data returned - keeping what we had)")
            continue
        fresh.insert(0, "topic", key)
        keep = table[~((table["topic"] == key) & (table["date"] >= fresh["date"].min()))]
        table = pd.concat([keep, fresh], ignore_index=True).sort_values(["topic", "date"])
        table.to_csv(path, index=False, date_format="%Y-%m-%d")
    print(f"Saved {len(table):,} rows to {path}"
          + ("" if all_ok else " (some searches were refused and will be retried)"))
    return all_ok


def load_worldwide() -> pd.DataFrame:
    """Daily topic coverage in worldwide news: Media Cloud (since 2015), or the
    old GDELT file if the Media Cloud one isn't there."""
    import mediacloud_news
    table = mediacloud_news.load()
    return table if not table.empty else load_timelines()


def load_timelines(path: Path = TIMELINES_PATH) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame({"topic": pd.Series(dtype=str), "date": pd.Series(dtype="datetime64[ns]"),
                             "articles": pd.Series(dtype=float), "all_articles": pd.Series(dtype=float)})
    return pd.read_csv(path, parse_dates=["date"])


# Spike settings per news source. GDELT counts thousands of articles a day;
# the market news archive (market_news.py) only a few dozen, so it needs a
# lower article minimum and an average (not median) baseline - a median of
# mostly-zero days would be zero.
SOURCES = {
    # Worldwide news (Media Cloud; GDELT only as a fallback). Media Cloud counts
    # fewer stories per topic than GDELT did, so a spike needs 10 stories, not 20.
    "world": {"min_articles": 10, "baseline": "median", "skip_outages": True,
              "spike_articles": 50},
    "market": {"min_articles": 4, "baseline": "mean", "skip_outages": False,
               "spike_articles": 10},
}
# "Spiking" right now also needs real volume: at least spike_articles stories
# over the last 3 days. With little normal coverage, a few dozen extra
# articles can push the ratio past 3x; below this it shows as "Elevated".
ONE_DAY_SHARE = 0.6      # one day with 60%+ of the 3 days' stories = a one-day burst

# Distinct stories: Media Cloud's counts include copies of the same article on
# many sites and pages that only mention the topic in passing. The stories
# job (mediacloud_news.py stories) counts the different stories whose headline
# is about the topic. "Spiking" also needs at least this many of them.
SPIKE_DISTINCT = 15
STORY_COUNTS_PATH = Path(__file__).parent / "news_data" / "mc_story_counts.csv"
STORY_COUNTS_MAX_AGE = pd.Timedelta(hours=12)    # older counts are ignored

# OPEC's monthly report (supply/demand estimates, members' output) brings a
# burst of OPEC headlines without any policy decision. Dates are hand-kept
# from opec.org; months not listed fall back to the usual window (10th-16th).
OPEC_REPORTS_PATH = Path(__file__).parent / "events" / "opec_reports.csv"


def load_story_counts(path: Path = STORY_COUNTS_PATH) -> pd.DataFrame:
    """Distinct stories per topic (empty if missing or out of date)."""
    if not path.exists():
        return pd.DataFrame(columns=["topic", "distinct", "capped", "updated"])
    t = pd.read_csv(path, parse_dates=["updated"])
    if t.empty or pd.Timestamp.now(tz="UTC") - t["updated"].max() > STORY_COUNTS_MAX_AGE:
        return pd.DataFrame(columns=["topic", "distinct", "capped", "updated"])
    return t


def opec_report_dates(path: Path = OPEC_REPORTS_PATH) -> pd.DatetimeIndex:
    if not path.exists():
        return pd.DatetimeIndex([])
    return pd.DatetimeIndex(pd.read_csv(path, parse_dates=["date"])["date"])


def is_opec_report_day(day: pd.Timestamp, dates: pd.DatetimeIndex | None = None) -> bool:
    """True on an OPEC monthly report day or the day after (coverage often
    peaks the next day)."""
    dates = opec_report_dates() if dates is None else dates
    day = pd.Timestamp(day).normalize()
    listed = dates[(dates.year == day.year) & (dates.month == day.month)]
    if len(listed):
        return any(0 <= (day - d).days <= 1 for d in listed)
    return 10 <= day.day <= 17 and day.dayofweek < 6


def add_details(heat: pd.DataFrame) -> pd.DataFrame:
    """Distinct-story counts (and the stricter Spiking rule they allow), and
    whether an OPEC burst came on a monthly report day."""
    heat = heat.copy()
    counts = load_story_counts().set_index("topic")
    heat["distinct"] = heat["topic"].map(counts["distinct"]) if len(counts) else float("nan")
    heat["distinct_capped"] = (heat["topic"].map(counts["capped"]).fillna(False).astype(bool)
                               if len(counts) else False)
    few = heat["distinct"].notna() & ~heat["distinct_capped"] & (heat["distinct"] < SPIKE_DISTINCT)
    heat["big_enough"] = heat["big_enough"] & ~few
    dates = opec_report_dates()
    heat["report_day"] = [(t == "opec" and pd.notna(d) and is_opec_report_day(d, dates))
                          for t, d in zip(heat["topic"], heat["peak_day"])]
    return heat


def coverage(t: pd.DataFrame, source: str = "world") -> pd.DataFrame:
    """Add each day's share of all news, the 'normal' share and the ratio."""
    settings = SOURCES[source]
    t = t.sort_values("date").copy()
    # Drop today's partial day: it's still being collected
    t = t[t["date"] < pd.Timestamp.now(tz="UTC").tz_localize(None).normalize()]
    collected_ok = t["all_articles"] > 0
    if settings["skip_outages"]:
        # Skip days when GDELT itself collected far fewer articles than usual
        # (an outage): a topic's share of a tiny total looks like a fake spike.
        typical_total = t["all_articles"].shift(1).rolling(30, min_periods=10).median()
        collected_ok &= ~(t["all_articles"] < 0.5 * typical_total)
    t["share_per_million"] = (t["articles"] / t["all_articles"] * 1e6).where(collected_ok)
    past = t["share_per_million"].shift(1).rolling(BASELINE_DAYS, min_periods=30)
    t["normal"] = past.median() if settings["baseline"] == "median" else past.mean()
    t["ratio"] = t["share_per_million"] / t["normal"].where(t["normal"] > 0)
    return t


def find_spikes(t: pd.DataFrame, category: str = "topic", source: str = "world",
                min_articles: int | None = None) -> pd.DataFrame:
    """One event per news spike, in the same shape as the other event studies.

    The event date is set ONE business day before the spike day, so the
    starting price is from before the story broke even if it broke the
    previous evening (news is dated in UTC; markets are not)."""
    if min_articles is None:
        min_articles = SOURCES[source]["min_articles"]
    c = coverage(t, source)
    # A spike must also be a busy day by the topic's own standards: in the top
    # 10% of its daily article counts over the previous 12 months. This stops
    # usually-quiet topics "spiking" on a handful of articles.
    busy_day = c["articles"].shift(1).rolling(365, min_periods=90).quantile(0.90)
    hot = c[(c["ratio"] >= SPIKE_RATIO) & (c["articles"] >= min_articles)
            & ~(c["articles"] < busy_day)]
    topic = t["topic"].iloc[0] if "topic" in t and len(t) else None
    months = topic_info(topic).get("months")
    if months:   # seasonal topics (hurricanes) only count in season
        hot = hot[hot["date"].dt.month.isin(months)]
    rows, last = [], None
    for _, day in hot.iterrows():
        if last is not None and (day["date"] - last).days < COOLDOWN_DAYS:
            continue
        last = day["date"]
        rows.append({
            "date": day["date"] - pd.offsets.BDay(1),
            "spike_day": day["date"],
            category: t["topic"].iloc[0] if "topic" in t else category,
            "ratio": round(day["ratio"], 1),
            "articles": int(day["articles"]),
            "description": f"Coverage {day['ratio']:.1f}x normal ({int(day['articles']):,} articles)",
        })
    return pd.DataFrame(rows, columns=["date", "spike_day", category, "ratio",
                                       "articles", "description"])


def all_spikes(timelines: pd.DataFrame, source: str = "world") -> pd.DataFrame:
    parts = [find_spikes(group, source=source) for _, group in timelines.groupby("topic")]
    if not parts:
        return find_spikes(timelines.assign(topic="none")).iloc[0:0]
    return pd.concat(parts, ignore_index=True).sort_values("date").reset_index(drop=True)


def current_heat(timelines: pd.DataFrame, source: str = "world") -> pd.DataFrame:
    """For each topic: coverage over the last 3 days vs normal."""
    rows = []
    for key, group in timelines.groupby("topic"):
        c = coverage(group, source)
        if c.empty:
            continue
        # The last 3 usable days within the past week (days skipped as GDELT
        # collection outages don't count, so one bad day can't hide a topic)
        usable = c[c["share_per_million"].notna()]
        recent = usable[usable["date"] >= c["date"].iloc[-1] - pd.Timedelta(days=7)].tail(3)
        if recent.empty:
            continue
        normal = c["normal"].iloc[-1]
        ratio = recent["share_per_million"].mean() / normal if normal else float("nan")
        if pd.isna(ratio):          # not enough history to say what's normal
            continue
        articles = int(recent["articles"].sum())
        peak = recent.loc[recent["articles"].idxmax()]
        rows.append({"topic": key, "label": topic_info(key).get("label", key), "heat": ratio,
                     "articles_3d": articles,
                     # too few articles for the ratio to mean anything (one
                     # story on a quiet day can look like "6x normal")
                     "enough": articles >= SOURCES[source]["min_articles"],
                     # enough stories to call it a spike (see spike_articles)
                     "big_enough": articles >= SOURCES[source]["spike_articles"],
                     # the busiest of the 3 days, and whether it carries most of them
                     "peak_day": peak["date"], "peak_articles": int(peak["articles"]),
                     "one_day": len(recent) > 1 and articles > 0
                                and peak["articles"] >= ONE_DAY_SHARE * articles,
                     "last_day": c["date"].iloc[-1]})
    columns = ["topic", "label", "heat", "articles_3d", "enough", "big_enough", "peak_day",
               "peak_articles", "one_day", "last_day"]
    return pd.DataFrame(rows, columns=columns).sort_values(["enough", "heat"],
                                                           ascending=[False, False])


def heat_now(timelines: pd.DataFrame, market_timelines: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    """Topic heat from worldwide news, or from market news if the worldwide
    data is more than a few days old (e.g. GDELT blocked the daily update).
    Returns (heat, source). Used by the website and by the alerts job."""
    heat = current_heat(timelines)
    today = pd.Timestamp.now(tz="UTC").tz_localize(None).normalize()
    if not heat.empty and heat["last_day"].max() >= today - pd.Timedelta(days=4):
        return add_details(heat), "world"
    market = current_heat(market_timelines, "market")
    if not market.empty:
        market = market.assign(distinct=float("nan"), distinct_capped=False)
        dates = opec_report_dates()
        market["report_day"] = [(t == "opec" and is_opec_report_day(d, dates))
                                for t, d in zip(market["topic"], market["peak_day"])]
        return market, "market"
    return add_details(heat), "world"


# ---------------------------------------------------------------------------
# Headline tagging (used for the market news archive)
# ---------------------------------------------------------------------------
def classify(title: str) -> list[str]:
    title = title.lower()
    return [key for key, t in TOPICS.items() if re.search(t["keywords"], title)]


def main() -> None:
    command = sys.argv[1] if len(sys.argv) > 1 else "update"
    if command == "update":
        update()


if __name__ == "__main__":
    main()
