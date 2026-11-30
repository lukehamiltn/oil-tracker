"""
Market news: an archive of oil-related financial news since 2015, from
Alpaca's news feed (mostly Benzinga). It uses the same Alpaca keys as the bots.

Why this exists alongside worldwide news (Media Cloud): that covers the whole world's
news but rate-limits hard, so the website can't ask it anything live. Alpaca
allows 200 requests a minute on our own keys, and its archive is small
enough (~5-40 oil articles a day) to save in full. That makes the website's
search instant and lets every past news spike show what the headlines said.

Stories are found through oil-related tickers (oil funds, oil majors and
oil-service firms), then tagged by topic using the headline keywords from
news.TOPICS.

The archive lives in news_data/market_news/, one CSV per month. A GitHub
Action refreshes the current month every few hours.

Gold has its own archive (news_data/gold_news/), collected the same way
through gold tickers (GOLD_SYMBOLS: gold funds and the big miners):
    python market_news.py update-gold

Run it with:
    python market_news.py update     download missing months + refresh this month
    python market_news.py latest     show the latest oil headlines
"""

import html
import re
import sys
import time
from pathlib import Path

import pandas as pd
import requests

import flash_sources
import news
import credentials

NEWS_URL = "https://data.alpaca.markets/v1beta1/news"
ARCHIVE_DIR = Path(__file__).parent / "news_data" / "market_news"
ARCHIVE_START = pd.Timestamp("2015-01-01")
MARKET_TZ = "America/New_York"     # news is dated by the New York trading day

# Tickers whose news we collect: oil funds, majors, producers, services, refiners
SYMBOLS = ["USO", "BNO", "UCO", "SCO", "XLE", "XOP", "OIH", "XOM", "CVX", "COP",
           "OXY", "BP", "SHEL", "SLB", "HAL", "MPC", "VLO", "PSX"]
COLUMNS = ["time", "headline", "summary", "source", "url", "topics"]
GOLD_DIR = Path(__file__).parent / "news_data" / "gold_news"
GOLD_SYMBOLS = ["GLD", "IAU", "GDX", "GDXJ", "NEM", "GOLD", "AEM", "KGC", "AU", "FNV", "WPM"]
WHEAT_DIR = Path(__file__).parent / "news_data" / "wheat_news"
# Grain funds and the big grain traders, fertilizer and farm-equipment makers
WHEAT_SYMBOLS = ["WEAT", "DBA", "CORN", "SOYB", "ADM", "BG", "MOS", "NTR", "CF", "DE"]
WHEAT_WORDS = re.compile(r"\bwheat\b|\bgrains?\b|black sea|wasde|\busda\b", re.I)
# A gold archive story must actually be about gold (miners' news is often not)
GOLD_WORDS = re.compile(r"\bgold\b|bullion|precious metal|\bounce", re.I)

# Words that make a headline about oil (used to drop e.g. "Exxon stock split" noise
# from the headline list; topic-tagged headlines are always kept)
OIL_WORDS = (r"\boil|crude|opec|brent|\bwti\b|barrel|gasoline|diesel|refin|pipeline|"
             r"tanker|rig count|petroleum|\blng\b|natural gas|fuel|hormuz|drilling|shale")


# ---------------------------------------------------------------------------
# Talking to Alpaca
# ---------------------------------------------------------------------------
def _headers() -> dict:
    """Alpaca keys as request headers (see credentials.py)."""
    key, secret = credentials.alpaca()
    return {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}


def _clean(text: str, limit: int) -> str:
    text = re.sub(r"<[^>]+>", " ", html.unescape(text or ""))
    text = text.replace("\ufffd", "'")      # broken apostrophes in the source data
    return " ".join(text.split())[:limit]


def fetch(start: pd.Timestamp, end: pd.Timestamp, timeout: float = 30,
          max_pages: int | None = None, waits: int = 3, symbols: list[str] = SYMBOLS) -> pd.DataFrame:
    """All articles for our tickers between start and end (UTC timestamps).
    If Alpaca says "too many requests", wait 20s and retry, at most `waits`
    times (the website passes 0, so it never waits)."""
    headers, rows, token, pages = _headers(), [], None, 0
    while True:
        params = {"symbols": ",".join(symbols), "limit": 50, "sort": "desc",
                  "start": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "end": end.strftime("%Y-%m-%dT%H:%M:%SZ")}
        if token:
            params["page_token"] = token
        response = requests.get(NEWS_URL, headers=headers, params=params, timeout=timeout)
        if response.status_code == 429 and waits > 0:   # over 200 a minute
            waits -= 1
            time.sleep(20)
            continue
        response.raise_for_status()
        data = response.json()
        rows += data.get("news", [])
        token, pages = data.get("next_page_token"), pages + 1
        if not token or (max_pages and pages >= max_pages):
            break
        time.sleep(0.35)                        # stay well under the limit
    return to_table(rows)


# Analyst rating changes ("Mizuho Maintains Neutral on Marathon, Lowers Price
# Target to $440") are stock-picking notes, not oil news
ANALYST_NOTE = re.compile(
    r"price target|initiates coverage|\b(?:maintains|reiterates|upgrades?|downgrades?)\b.*"
    r"\b(?:buy|sell|hold|neutral|overweight|underweight|outperform|underperform|"
    r"equal[- ]weight|market perform|sector perform|in-line|peer perform)\b", re.I)


def is_analyst_note(headline) -> bool:
    return bool(ANALYST_NOTE.search(str(headline)))


def is_flash(summary) -> bool:
    """Benzinga "newsdesk" flashes are a single headline with no article behind
    them (their page is empty), and come with no summary."""
    return not isinstance(summary, str) or not summary.strip()


def read_url(row) -> str:
    """Where a reader should go for a story: the article, or for a flash,
    the source it cites (or a web search for it) - see flash_sources.py."""
    if not is_flash(row["summary"]):
        return row["url"]
    return flash_sources.links(row["headline"], row["time"])[0][1]


def to_table(rows: list[dict]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=COLUMNS)
    t = pd.DataFrame(rows)
    t["time"] = pd.to_datetime(t["created_at"], utc=True)
    t["headline"] = t["headline"].map(lambda s: _clean(s, 300))
    t["summary"] = t["summary"].map(lambda s: _clean(s, 300))
    t["topics"] = t["headline"].map(lambda s: "|".join(news.classify(s)))
    t = t.drop_duplicates("headline").sort_values("time")
    return t[COLUMNS]


# ---------------------------------------------------------------------------
# The archive: one CSV per month
# ---------------------------------------------------------------------------
def _month_file(month: pd.Period, folder: Path = ARCHIVE_DIR) -> Path:
    return folder / f"{month}.csv"


def update(folder: Path = ARCHIVE_DIR, symbols: list[str] = SYMBOLS, keep=None) -> None:
    """Download any missing months, and refresh the current month (plus the
    previous month during the first days of a new month). `keep`: optional
    function(table) -> the rows worth saving."""
    folder.mkdir(parents=True, exist_ok=True)
    now = pd.Timestamp.now(tz="UTC")
    this_month = now.tz_localize(None).to_period("M")
    refresh = {this_month} | ({this_month - 1} if now.day <= 3 else set())
    for month in pd.period_range(ARCHIVE_START, this_month, freq="M"):
        path = _month_file(month, folder)
        if path.exists() and month not in refresh:
            continue
        start = month.start_time.tz_localize("UTC")
        end = min(month.end_time.tz_localize("UTC"), now)
        table = fetch(start, end, symbols=symbols)
        if keep is not None:
            table = keep(table)
        if path.exists():
            saved = len(pd.read_csv(path, usecols=["headline"]))
            if len(table) < 0.8 * saved:      # a glitch, not news disappearing
                print(f"{month}: got {len(table):,} articles but {saved:,} are saved; "
                      "keeping the saved copy")
                continue
        table.to_csv(path, index=False)
        print(f"{month}: {len(table):,} articles")


def about_gold(table: pd.DataFrame) -> pd.DataFrame:
    text = table["headline"].fillna("") + " " + table["summary"].fillna("")
    return table[text.str.contains(GOLD_WORDS) & ~table["headline"].map(is_analyst_note)]


def update_gold() -> None:
    update(GOLD_DIR, GOLD_SYMBOLS, keep=about_gold)


def load_gold_archive() -> pd.DataFrame:
    return load_archive(GOLD_DIR)


def about_wheat(table: pd.DataFrame) -> pd.DataFrame:
    text = table["headline"].fillna("") + " " + table["summary"].fillna("")
    return table[text.str.contains(WHEAT_WORDS) & ~table["headline"].map(is_analyst_note)]


def update_wheat() -> None:
    update(WHEAT_DIR, WHEAT_SYMBOLS, keep=about_wheat)


def load_wheat_archive() -> pd.DataFrame:
    return load_archive(WHEAT_DIR)


def load_archive(folder: Path = ARCHIVE_DIR) -> pd.DataFrame:
    files = sorted(folder.glob("*.csv"))
    if not files:
        return pd.DataFrame(columns=COLUMNS).assign(time=pd.Series(dtype="datetime64[ns, UTC]"))
    t = pd.concat([pd.read_csv(f, keep_default_na=False) for f in files], ignore_index=True)
    t["time"] = pd.to_datetime(t["time"], utc=True, format="ISO8601")
    for column in ("headline", "summary"):   # (older files: broken apostrophes)
        t[column] = t[column].str.replace("\ufffd", "'", regex=False)
    t["day"] = t["time"].dt.tz_convert(MARKET_TZ).dt.tz_localize(None).dt.normalize()
    t["topics"] = t["topics"].map(lambda s: [k for k in s.split("|") if k in news.TOPICS])
    t["text"] = (t["headline"] + " " + t["summary"]).str.lower()   # for searching
    return t.sort_values("time").reset_index(drop=True)


# ---------------------------------------------------------------------------
# Daily counts (same shape as the worldwide timelines, so news.find_spikes works)
# ---------------------------------------------------------------------------
def counts(archive: pd.DataFrame, match: pd.Series, name: str) -> pd.DataFrame:
    """Daily number of matching articles and of all articles in the archive."""
    days = pd.date_range(archive["day"].min(), archive["day"].max(), freq="D")
    total = archive.groupby("day").size().reindex(days, fill_value=0)
    hits = archive[match].groupby("day").size().reindex(days, fill_value=0)
    return pd.DataFrame({"topic": name, "date": days, "articles": hits.values,
                         "all_articles": total.values})


def topic_timelines(archive: pd.DataFrame) -> pd.DataFrame:
    if archive.empty:
        return news.load_timelines().iloc[0:0]
    parts = [counts(archive, archive["topics"].map(lambda ts, k=key: k in ts), key)
             for key in news.TOPICS]
    return pd.concat(parts, ignore_index=True)


def search_mask(archive: pd.DataFrame, query: str) -> pd.Series:
    """Articles matching a search. Words must all appear; "exact phrases" in
    quotes; OR between alternatives, e.g.  Libya OR "Strait of Hormuz"."""
    match = pd.Series(False, index=archive.index)
    for option in re.split(r"\s+OR\s+", query.strip()):
        terms = re.findall(r'"([^"]+)"|(\S+)', option)
        terms = [(phrase or word).lower() for phrase, word in terms]
        terms = [t for t in terms if t not in ("and", "+")]
        if not terms:
            continue
        hit = pd.Series(True, index=archive.index)
        for term in terms:
            hit &= archive["text"].str.contains(r"\b" + re.escape(term), regex=True)
        match |= hit
    return match


def add_headlines(spikes: pd.DataFrame, archive: pd.DataFrame,
                  match_for: callable) -> pd.DataFrame:
    """Attach a headline from around each spike, so every past spike shows
    what the news actually said. Looks on the spike day first, then the day
    before, the day after and two days before (the archive holds only ~10
    oil-market stories a day, so the spike day alone often has none)."""
    if spikes.empty or archive.empty:
        return spikes.assign(headline="")
    by_day = {day: rows for day, rows in archive.groupby("day")}
    found = []
    for _, spike in spikes.iterrows():
        headline = ""
        for offset in (0, -1, 1, -2):
            window = by_day.get(spike["spike_day"] + pd.Timedelta(days=offset))
            if window is None:
                continue
            hits = window[match_for(window, spike)]
            if len(hits):
                headline = hits["headline"].iloc[-1]
                break
        found.append(headline)
    spikes = spikes.assign(headline=found)
    spikes["description"] = [f"{h}<br>{d}" if h else d
                             for h, d in zip(spikes["headline"], spikes["description"])]
    return spikes


def topic_match(window: pd.DataFrame, spike) -> pd.Series:
    """Stories tagged with the spike's topic, or whose summary mentions it."""
    tagged = window["topics"].map(lambda ts: spike["topic"] in ts)
    words = re.sub(r"\((?!\?)", "(?:", news.TOPICS[spike["topic"]]["keywords"])  # no capture groups
    return tagged | window["text"].str.contains(words, regex=True)


# ---------------------------------------------------------------------------
# "Like this before": past headlines most similar to a given headline
# ---------------------------------------------------------------------------
def build_matcher(archive: pd.DataFrame, related=None):
    """Turn every oil-related story into a word-weight vector (TF-IDF): words
    that are rare across the archive (e.g. "Abqaiq") count for more than
    common ones (e.g. "oil"). The headline counts double vs the summary.
    `related` picks which stories to use (default: oil-related ones)."""
    from sklearn.feature_extraction.text import TfidfVectorizer
    pool = (related or oil_related)(archive)
    vectorizer = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), min_df=2,
                                 max_df=0.3, sublinear_tf=True)
    matrix = vectorizer.fit_transform(pool["headline"] + " " + pool["headline"] + " "
                                      + pool["summary"])
    return pool, vectorizer, matrix


# Words too common in oil news to show two stories are about the same thing
_BROAD = set("""oil oils crude prices price brent wti barrel barrels market markets stock
stocks energy gas fuel global world week weeks day today report reports news says said
shares company companies trade trading looms loom""".split())


def _specific_words(text: str) -> set[str]:
    from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS   # (only the site needs this)
    words = set(re.findall(r"[a-z][a-z0-9'\-]+", text.lower()))
    return {w.strip("'") for w in words
            if len(w) > 2 and w not in _BROAD and w not in flash_sources.FILLER
            and w not in flash_sources.GENERIC and w not in ENGLISH_STOP_WORDS}


def similar(matcher, text: str, before: pd.Timestamp, n: int = 10,
            min_score: float = 0.2, gap_days: int = 7) -> pd.DataFrame:
    """The n past stories most similar to `text`, published before `before`,
    at least gap_days apart (so one story can't fill the list). Each match must
    also share at least one specific word with `text` (a name, a place, a
    thing - not "oil", "prices" or "looms"), so a match on wording alone
    doesn't count."""
    pool, vectorizer, matrix = matcher
    scores = (matrix @ vectorizer.transform([text + " " + text]).T).toarray().ravel()
    found = pool.assign(score=scores)
    found = found[(found["score"] >= min_score) & (found["time"] < before)]
    mine = _specific_words(text)
    picked = []
    for _, row in found.sort_values("score", ascending=False).iterrows():
        if not mine & _specific_words(row["headline"]):
            continue
        if all(abs((row["day"] - p["day"]).days) >= gap_days for p in picked):
            picked.append(row)
        if len(picked) == n:
            break
    columns = ["time", "day", "headline", "source", "url", "topics", "score"]
    if not picked:
        return pd.DataFrame(columns=columns)
    found = pd.DataFrame(picked)
    found["url"] = [read_url(r) for _, r in found.iterrows()]   # flashes -> coverage search
    return found[columns]


# ---------------------------------------------------------------------------
# Latest headlines
# ---------------------------------------------------------------------------
def oil_related(t: pd.DataFrame) -> pd.DataFrame:
    tagged = t["topics"].str.len() > 0
    oily = t["headline"].str.lower().str.contains(OIL_WORDS, regex=True)
    return t[tagged | oily]


def latest(hours: int = 48) -> pd.DataFrame:
    """Live: the newest oil headlines (one quick request)."""
    now = pd.Timestamp.now(tz="UTC")
    t = fetch(now - pd.Timedelta(hours=hours), now, timeout=10, max_pages=4, waits=0)
    t["topics"] = t["topics"].map(lambda s: [k for k in s.split("|") if k])
    return oil_related(t).sort_values("time", ascending=False)


def main() -> None:
    command = sys.argv[1] if len(sys.argv) > 1 else "update"
    if command == "update":
        update()
    elif command == "update-gold":
        update_gold()
    elif command == "update-wheat":
        update_wheat()
    elif command == "latest":
        for _, h in latest().head(30).iterrows():
            print(f"{h['time']:%m-%d %H:%M} {', '.join(h['topics']) or '-':20} {h['headline'][:90]}")


if __name__ == "__main__":
    main()
