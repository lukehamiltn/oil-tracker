"""
The USDA's monthly WASDE report (World Agricultural Supply and Demand
Estimates): the scheduled event that moves wheat, like the EIA reports for
oil and gas. Out around the 10th of each month at 12:00pm ET.

Past release dates come from the USDA's report archive (ESMIS), saved to
events/wasde_dates.csv; future ones are hand-kept in events/upcoming.csv
(kind "wasde"), from the USDA's published schedule.

There's no free record of what traders expected each report to say, so we
can't measure a "surprise" the way the storage reports do. Reports are grouped
by the time of year instead, since they matter differently through the crop
year:
  May      the first look at the NEW crop year's supply and demand
  summer   June to August: the U.S. winter wheat harvest, the first estimates
           based on farm surveys
  other    the other eight months
"""

from pathlib import Path

import pandas as pd
import requests

URL = "https://esmis.nal.usda.gov/api/v1/release/findByIdentifier/wasde"
PATH = Path(__file__).parent / "events" / "wasde_dates.csv"
START = "2000-01-01"
CATEGORIES = ["first_new_crop", "harvest", "other"]
LABELS = {"first_new_crop": "May (first look at the new crop)", "harvest": "Summer (the harvest)",
          "other": "Other months"}
COLORS = {"first_new_crop": "#1baf7a", "harvest": "#eda100", "other": "#898781"}


def download_dates(path: Path = PATH) -> None:
    """Every WASDE release date in the USDA's archive (one page of 25 at a time)."""
    dates, page = [], 0
    while page < 60:
        response = requests.get(URL, params={"latest": "false", "page": page},
                                headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
        response.raise_for_status()
        results = response.json().get("results") or []
        if not results:
            break
        dates += [r["release_datetime"] for r in results]
        page += 1
    days = pd.to_datetime(pd.Series(dates), utc=True).dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
    days = sorted(set(days))
    if len(days) < 600:
        raise ValueError(f"only {len(days)} release dates returned")
    pd.DataFrame({"date": days}).to_csv(path, index=False)
    print(f"Saved {len(days)} WASDE release dates ({days[0]} to {days[-1]})")


def load_dates(path: Path = PATH) -> pd.DatetimeIndex:
    return pd.DatetimeIndex(pd.read_csv(path, parse_dates=["date"])["date"])


def category(day: pd.Timestamp) -> str:
    return "first_new_crop" if day.month == 5 else "harvest" if day.month in (6, 7, 8) else "other"


def build_events(dates: pd.DatetimeIndex | None = None) -> pd.DataFrame:
    """One row per report since 2000 (the wheat price history starts then)."""
    dates = load_dates() if dates is None else dates
    dates = dates[dates >= START]
    return pd.DataFrame({"date": dates, "category": [category(d) for d in dates],
                         "description": [f"USDA WASDE report, {d:%B %Y}" for d in dates]})


def upcoming(today: pd.Timestamp) -> list[pd.Timestamp]:
    """Future report days from the hand-kept file."""
    try:
        t = pd.read_csv(Path(__file__).parent / "events" / "upcoming.csv", parse_dates=["date"])
        return sorted(d for d in t.loc[t["kind"] == "wasde", "date"] if d >= today)
    except Exception:
        return []


if __name__ == "__main__":
    download_dates()
