"""
Spike alerts: a push notification when an oil news topic starts spiking,
with what history says happened after past spikes in that topic.

Sent through ntfy.sh, a free notification service: anyone can subscribe to
the channel below in the ntfy app or browser, with no account. Run every 3
hours by .github/workflows/alerts.yml (after the news refresh).

Each topic alerts at most once per spike: the dates sent are remembered in
news_data/alerts_sent.json, and a topic can alert again only after
news.COOLDOWN_DAYS.

Natural gas has its own channel (GAS_CHANNEL): `--gas` checks the gas news
topics instead and sends there. Gas topics are remembered as "gas:<topic>".
Gold works the same way: `--gold`, GOLD_CHANNEL, "gold:<topic>"; and wheat:
`--wheat`, WHEAT_CHANNEL, "wheat:<topic>".

Every spike alert also goes to that topic's own channel (news.alert_url),
for visitors who only want one topic.

`--all --weekly` sends the Saturday summary of every market side by side
(cross_market.py) to its own channel, WEEKLY_CHANNEL (no spike alerts there).

Run it yourself:
    python alerts.py --dry-run          # print what would be sent, send nothing
    python alerts.py --test             # send one test message to the channel
    python alerts.py --gas --dry-run    # the same for natural gas
"""

import argparse
import json
from pathlib import Path

import pandas as pd
import requests

import fetch_prices
import market_news as mn
import markets as mk
import news

CHANNEL = "oiltracker-q7rq-alerts"
NTFY_URL = "https://ntfy.sh/"
SITE_URL = "https://oil-tracker-q7rqjuftmvvqnrgbkzwjcd.streamlit.app/"
SUBSCRIBE_URL = NTFY_URL + CHANNEL
GAS_CHANNEL = "gastracker-q7rq-alerts"
GAS_SITE_URL = SITE_URL + "gas"
GAS_SUBSCRIBE_URL = NTFY_URL + GAS_CHANNEL
GOLD_CHANNEL = "goldtracker-q7rq-alerts"
GOLD_SITE_URL = SITE_URL + "gold"
GOLD_SUBSCRIBE_URL = NTFY_URL + GOLD_CHANNEL
WHEAT_CHANNEL = "wheattracker-q7rq-alerts"
WHEAT_SITE_URL = SITE_URL + "wheat"
WHEAT_SUBSCRIBE_URL = NTFY_URL + WHEAT_CHANNEL
WEEKLY_CHANNEL = "markettracker-q7rq-weekly"     # Saturdays only: every market's week
WEEKLY_SUBSCRIBE_URL = NTFY_URL + WEEKLY_CHANNEL
# For each market with its own channel: (channel, page, button label)
CHANNELS = {"oil": (CHANNEL, SITE_URL, "Open Oil Tracker"),
            "gas": (GAS_CHANNEL, GAS_SITE_URL, "Open Natural Gas Tracker"),
            "gold": (GOLD_CHANNEL, GOLD_SITE_URL, "Open Gold Tracker"),
            "wheat": (WHEAT_CHANNEL, WHEAT_SITE_URL, "Open Wheat Tracker"),
            "all": (WEEKLY_CHANNEL, SITE_URL, "Open Market Tracker")}
STATE_PATH = Path(__file__).parent / "news_data" / "alerts_sent.json"


def send(title: str, message: str, tags: list[str], gas: bool = False, market: str | None = None,
         topic: str | None = None) -> None:
    """Send to the market's channel and, for a topic's spike, to that topic's
    own channel too (for people who only follow one topic)."""
    channel, site, label = CHANNELS[market or ("gas" if gas else "oil")]
    channels = [channel] + ([news.alert_url(topic).removeprefix(NTFY_URL)] if topic else [])
    for name in channels:
        response = requests.post(NTFY_URL, timeout=20, json={
            "topic": name, "title": title, "message": message, "tags": tags,
            "click": site, "actions": [{"action": "view", "label": label, "url": site}]})
        response.raise_for_status()


def load_state() -> dict:
    return json.loads(STATE_PATH.read_text()) if STATE_PATH.exists() else {}


def save_state(state: dict) -> None:
    STATE_PATH.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")


def history_lines(topic: str, by_market: dict, sig: mk.Significance) -> list[str]:
    """What happened after past spikes in this topic: Brent, plus any market
    where the pattern passes the 'is it real?' check."""
    lines, strong = [], []
    for key, (results, _) in by_market.items():
        if results.empty:
            continue
        week = results.loc[results["topic"] == topic, "day_5_pct"].dropna()
        if week.empty:
            continue
        verdict = sig.check(key, 5, week)
        name = mk.MARKETS[key][1]
        if key == "BRENT":
            lines.append(f"After {len(week)} past spikes, Brent averaged {week.mean():+.1f}% "
                         f"over the next week and rose {(week > 0).mean():.0%} of the time "
                         f"({mk.VERDICTS[verdict][0].lower()}).")
        elif verdict in ("strong", "possible"):
            strong.append(f"{name} {week.mean():+.1f}% ({verdict})")
    if strong:
        lines.append("Clearer patterns: " + ", ".join(strong) + ".")
    return lines


def latest_headline(archive: pd.DataFrame, topic: str) -> str | None:
    recent = archive[archive["time"] >= archive["time"].max() - pd.Timedelta(hours=48)]
    hits = recent[mn.topic_match(recent, {"topic": topic})]
    return hits.sort_values("time")["headline"].iloc[-1] if len(hits) else None


def main(dry_run: bool = False) -> None:
    timelines = news.load_worldwide()      # Media Cloud (same as the website)
    archive = mn.load_archive()
    heat, source = news.heat_now(timelines, mn.topic_timelines(archive))
    hot = heat[(heat["heat"] >= news.SPIKE_RATIO) & heat["enough"] & heat["big_enough"]]
    print(f"Coverage from {source}: " + ", ".join(
        f"{r.topic} {r.heat:.1f}x" for r in heat.itertuples()))
    state = load_state()
    today = pd.Timestamp.now(tz="UTC").normalize().tz_localize(None)
    due = [r for r in hot.itertuples()
           if r.topic not in state
           or (today - pd.Timestamp(state[r.topic])).days >= news.COOLDOWN_DAYS]
    if not due:
        print("No new spikes to alert on.")
        return

    # Past reactions in every market (prices first, so the history is current)
    fetch_prices.main()
    markets = mk.load_markets()
    sig = mk.Significance(markets, center="both")
    spikes = news.all_spikes(timelines) if source == "world" else \
        news.all_spikes(mn.topic_timelines(archive), "market")
    by_market = mk.reactions(markets, spikes)

    for r in due:
        title = f"{r.label}: news coverage {r.heat:.1f}x normal"
        lines = []
        if pd.notna(getattr(r, "distinct", float("nan"))):
            lines.append(f"{r.articles_3d:,} articles, {int(r.distinct)}"
                         f"{'+' if r.distinct_capped else ''} distinct stories.")
        if r.one_day:
            lines.append(f"Mostly one day: {r.peak_articles} of {r.articles_3d} stories came on "
                         f"{r.peak_day:%b} {r.peak_day.day}"
                         + (", OPEC's monthly report day (no policy decision)."
                            if getattr(r, "report_day", False) else "."))
        headline = latest_headline(archive, r.topic)
        if headline:
            lines.append(f"Latest: {headline}")
        lines += history_lines(r.topic, by_market, sig)
        lines.append("History, not a forecast.")
        message = "\n\n".join(lines)
        print(f"\n--- {title}\n{message}")
        if not dry_run:
            send(title, message, ["oil_drum", "chart_with_upwards_trend"], topic=r.topic)
            state[r.topic] = f"{today:%Y-%m-%d}"
    if not dry_run:
        save_state(state)


def gas_headline(topic: str, topics: dict = news.GAS_TOPICS) -> str | None:
    """The newest headline about this topic from the publishers' feeds."""
    try:
        import news_feeds as nf
        pool = nf.fetch(oil_only=False)
    except Exception as error:
        print(f"News feeds unavailable: {error!r}")
        return None
    if pool.empty:
        return None
    hits = pool[pool["headline"].fillna("").map(lambda h: topic in news.classify_in(topics, h))]
    return hits.sort_values("time")["headline"].iloc[-1] if len(hits) else None


def main_gas(dry_run: bool = False) -> None:
    """Alerts for natural gas news spikes, sent to the gas channel."""
    import gas_review
    import mediacloud_news
    timelines = mediacloud_news.load(mediacloud_news.GAS_PATH)
    if timelines.empty:
        print("No gas coverage saved yet.")
        return
    heat = news.current_heat(timelines)
    hot = heat[(heat["heat"] >= news.SPIKE_RATIO) & heat["enough"] & heat["big_enough"]]
    print("Gas coverage: " + ", ".join(f"{r.topic} {r.heat:.1f}x" for r in heat.itertuples()))
    state = load_state()
    today = pd.Timestamp.now(tz="UTC").normalize().tz_localize(None)
    due = [r for r in hot.itertuples()
           if f"gas:{r.topic}" not in state
           or (today - pd.Timestamp(state[f"gas:{r.topic}"])).days >= news.COOLDOWN_DAYS]
    if not due:
        print("No new gas spikes to alert on.")
        return
    data = gas_review.build_data()
    results = data["spike_react"][0]
    for r in due:
        title = f"{r.label}: gas news coverage {r.heat:.1f}x normal"
        lines = [f"{r.articles_3d:,} articles in the last 3 days."]
        headline = gas_headline(r.topic)
        if headline:
            lines.append(f"Latest: {headline}")
        week = results.loc[results["topic"] == r.topic, "day_5_pct"].dropna() if not results.empty else []
        if len(week):
            verdict = data["sig"].check("NATGAS", 5, week)
            lines.append(f"After {len(week)} past spikes, Henry Hub typically moved {week.median():+.1f}% over the "
                         f"next week and rose {(week > 0).mean():.0%} of the time "
                         f"({mk.VERDICTS[verdict][0].lower()}).")
        lines.append("History, not a forecast.")
        message = "\n\n".join(lines)
        print(f"\n--- {title}\n{message}")
        if not dry_run:
            send(title, message, ["fire", "chart_with_upwards_trend"], gas=True, topic=r.topic)
            state[f"gas:{r.topic}"] = f"{today:%Y-%m-%d}"
    if not dry_run:
        save_state(state)


def main_wheat(dry_run: bool = False) -> None:
    """Alerts for wheat news spikes, sent to the wheat channel."""
    import mediacloud_news
    import news_feeds as nf
    import wheat_review
    timelines = mediacloud_news.load(mediacloud_news.WHEAT_PATH)
    if timelines.empty:
        print("No wheat coverage saved yet.")
        return
    heat = news.current_heat(timelines)
    hot = heat[(heat["heat"] >= news.SPIKE_RATIO) & heat["enough"] & heat["big_enough"]]
    print("Wheat coverage: " + ", ".join(f"{r.topic} {r.heat:.1f}x" for r in heat.itertuples()))
    state = load_state()
    today = pd.Timestamp.now(tz="UTC").normalize().tz_localize(None)
    due = [r for r in hot.itertuples()
           if f"wheat:{r.topic}" not in state
           or (today - pd.Timestamp(state[f"wheat:{r.topic}"])).days >= news.COOLDOWN_DAYS]
    if not due:
        print("No new wheat spikes to alert on.")
        return
    data = wheat_review.build_data()
    results = data["spike_react"][0]
    for r in due:
        title = f"{r.label}: wheat news coverage {r.heat:.1f}x normal"
        lines = [f"{r.articles_3d:,} articles in the last 3 days."]
        try:
            pool = nf.fetch(terms=nf.WHEAT_TERMS)
            hits = pool[pool["headline"].map(lambda h: r.topic in news.classify_in(news.WHEAT_TOPICS, h))]
            if len(hits):
                lines.append(f"Latest: {hits.sort_values('time')['headline'].iloc[-1]}")
        except Exception as error:
            print(f"News feeds unavailable: {error!r}")
        week = results.loc[results["topic"] == r.topic, "day_5_pct"].dropna() if not results.empty else []
        if len(week):
            verdict = data["sig"].check("WHEAT", 5, week)
            lines.append(f"After {len(week)} past spikes, wheat averaged {week.mean():+.1f}% over the next week "
                         f"and rose {(week > 0).mean():.0%} of the time ({mk.VERDICTS[verdict][0].lower()}).")
        lines.append("History, not a forecast.")
        message = "\n\n".join(lines)
        print(f"\n--- {title}\n{message}")
        if not dry_run:
            send(title, message, ["ear_of_rice", "chart_with_upwards_trend"], market="wheat", topic=r.topic)
            state[f"wheat:{r.topic}"] = f"{today:%Y-%m-%d}"
    if not dry_run:
        save_state(state)


def main_gold(dry_run: bool = False) -> None:
    """Alerts for gold news spikes, sent to the gold channel."""
    import gold_review
    import mediacloud_news
    import news_feeds as nf
    timelines = mediacloud_news.load(mediacloud_news.GOLD_PATH)
    if timelines.empty:
        print("No gold coverage saved yet.")
        return
    heat = news.current_heat(timelines)
    hot = heat[(heat["heat"] >= news.SPIKE_RATIO) & heat["enough"] & heat["big_enough"]]
    print("Gold coverage: " + ", ".join(f"{r.topic} {r.heat:.1f}x" for r in heat.itertuples()))
    state = load_state()
    today = pd.Timestamp.now(tz="UTC").normalize().tz_localize(None)
    due = [r for r in hot.itertuples()
           if f"gold:{r.topic}" not in state
           or (today - pd.Timestamp(state[f"gold:{r.topic}"])).days >= news.COOLDOWN_DAYS]
    if not due:
        print("No new gold spikes to alert on.")
        return
    data = gold_review.build_data()
    results = data["spike_react"][0]
    for r in due:
        title = f"{r.label}: gold news coverage {r.heat:.1f}x normal"
        lines = [f"{r.articles_3d:,} articles in the last 3 days."]
        try:
            pool = nf.fetch(terms=nf.GOLD_TERMS)
            hits = pool[pool["headline"].map(lambda h: r.topic in news.classify_in(news.GOLD_TOPICS, h))]
            if len(hits):
                lines.append(f"Latest: {hits.sort_values('time')['headline'].iloc[-1]}")
        except Exception as error:
            print(f"News feeds unavailable: {error!r}")
        week = results.loc[results["topic"] == r.topic, "day_5_pct"].dropna() if not results.empty else []
        if len(week):
            verdict = data["sig"].check("GOLD", 5, week)
            lines.append(f"After {len(week)} past spikes, gold averaged {week.mean():+.1f}% over the next week "
                         f"and rose {(week > 0).mean():.0%} of the time ({mk.VERDICTS[verdict][0].lower()}).")
        lines.append("History, not a forecast.")
        message = "\n\n".join(lines)
        print(f"\n--- {title}\n{message}")
        if not dry_run:
            send(title, message, ["coin", "chart_with_upwards_trend"], market="gold", topic=r.topic)
            state[f"gold:{r.topic}"] = f"{today:%Y-%m-%d}"
    if not dry_run:
        save_state(state)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="print, don't send")
    parser.add_argument("--test", action="store_true", help="send one test message")
    parser.add_argument("--weekly", action="store_true",
                        help="send the Saturday 'week in review' summary")
    parser.add_argument("--gas", action="store_true", help="natural gas instead of oil")
    parser.add_argument("--gold", action="store_true", help="gold instead of oil")
    parser.add_argument("--wheat", action="store_true", help="wheat instead of oil")
    parser.add_argument("--all", action="store_true", help="every market (with --weekly or --test)")
    args = parser.parse_args()
    if args.all and args.weekly:
        import cross_market
        title, message = cross_market.weekly_message(cross_market.build(download=True))
        print(title)
        print(message)
        if not args.dry_run:
            send(title, message, ["calendar"], market="all")
    elif args.all and args.test:
        send("Market Tracker weekly recaps are working",
             "Every Saturday you'll get a message here with how oil, gas, gold and the dollar moved "
             "that week and the stories behind it.", ["white_check_mark"], market="all")
        print(f"Test message sent to {WEEKLY_SUBSCRIBE_URL}")
    elif args.wheat and args.weekly:
        import wheat_review
        title, message = wheat_review.weekly_message(wheat_review.build_data())
        print(title)
        print(message)
        if not args.dry_run:
            send(title, message, ["calendar"], market="wheat")
    elif args.wheat and args.test:
        send("Wheat Tracker alerts are working",
             "You'll get a message here when a wheat news topic starts spiking, "
             "with what happened after past spikes.", ["white_check_mark"], market="wheat")
        print(f"Test message sent to {WHEAT_SUBSCRIBE_URL}")
    elif args.wheat:
        main_wheat(dry_run=args.dry_run)
    elif args.gold and args.weekly:
        import gold_review
        title, message = gold_review.weekly_message(gold_review.build_data())
        print(title)
        print(message)
        if not args.dry_run:
            send(title, message, ["calendar"], market="gold")
    elif args.gold and args.test:
        send("Gold Tracker alerts are working",
             "You'll get a message here when a gold news topic starts spiking, "
             "with what happened after past spikes.", ["white_check_mark"], market="gold")
        print(f"Test message sent to {GOLD_SUBSCRIBE_URL}")
    elif args.gold:
        main_gold(dry_run=args.dry_run)
    elif args.gas and args.weekly:
        import gas_review
        title, message = gas_review.weekly_message(gas_review.build_data())
        print(title)
        print(message)
        if not args.dry_run:
            send(title, message, ["calendar"], gas=True)
    elif args.gas and args.test:
        send("Natural Gas Tracker alerts are working",
             "You'll get a message here when a natural gas news topic starts spiking, "
             "with what happened after past spikes.", ["white_check_mark"], gas=True)
        print(f"Test message sent to {GAS_SUBSCRIBE_URL}")
    elif args.gas:
        main_gas(dry_run=args.dry_run)
    elif args.weekly:
        import recap
        title, message = recap.weekly_message(recap.build_data())
        print(title)
        print(message)
        if not args.dry_run:
            send(title, message, ["calendar"])
    elif args.test:
        send("Oil Tracker alerts are working",
             "You'll get a message here when an oil news topic starts spiking, "
             "with what happened after past spikes.", ["white_check_mark"])
        print(f"Test message sent to {SUBSCRIBE_URL}")
    else:
        main(dry_run=args.dry_run)
