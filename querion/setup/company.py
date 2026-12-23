"""Who asks: the company, its money, its clock and its calendar. The computer already knows most of it."""

from __future__ import annotations

import os
import re
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from querion.setup.book import Book
from querion.setup.talk import Option, Talk

MONTHS = "January February March April May June July August September October November December".split()

# country: currency, first month of the usual financial year
_COUNTRIES = {
    "IN": ("INR", 4),
    "US": ("USD", 1),
    "GB": ("GBP", 4),
    "CA": ("CAD", 1),
    "AU": ("AUD", 7),
    "NZ": ("NZD", 4),
    "SG": ("SGD", 1),
    "AE": ("AED", 1),
    "JP": ("JPY", 4),
    "ZA": ("ZAR", 3),
    "CH": ("CHF", 1),
    "SE": ("SEK", 1),
    "NO": ("NOK", 1),
    "DK": ("DKK", 1),
    "PL": ("PLN", 1),
    "BR": ("BRL", 1),
    "MX": ("MXN", 1),
    "ID": ("IDR", 1),
    "MY": ("MYR", 1),
    "TH": ("THB", 1),
    "PH": ("PHP", 1),
    "VN": ("VND", 1),
    "KR": ("KRW", 1),
    "HK": ("HKD", 4),
    "TW": ("TWD", 1),
    "CN": ("CNY", 1),
    "SA": ("SAR", 1),
    "IL": ("ILS", 1),
    "TR": ("TRY", 1),
    "NG": ("NGN", 1),
    "KE": ("KES", 7),
    "EG": ("EGP", 7),
    "BD": ("BDT", 7),
    "LK": ("LKR", 4),
    "NP": ("NPR", 7),
    "PK": ("PKR", 7),
    **dict.fromkeys("AT BE CY DE EE ES FI FR GR HR IE IT LT LU LV MT NL PT SI SK".split(), ("EUR", 1)),
}


def time_zone() -> str:
    """The time zone of this computer, by its name."""
    tried = [os.environ.get("TZ", "").lstrip(":")]
    try:
        tried.append(str(Path("/etc/localtime").resolve()).partition("zoneinfo/")[2])
    except OSError:
        pass
    named = Path("/etc/timezone")
    if named.exists():
        tried.append(named.read_text(encoding="utf-8").strip())
    return next((name for name in tried if name and _known(name)), "UTC")


def _known(name: str) -> bool:
    try:
        ZoneInfo(name)
        return True
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return False


def _country(zone: str) -> str:
    for place in ("/usr/share/zoneinfo/zone.tab", "/var/db/timezone/zoneinfo/zone.tab"):
        try:
            for line in Path(place).read_text(encoding="utf-8").splitlines():
                parts = line.split("\t")
                if len(parts) > 2 and parts[2] == zone:
                    return parts[0]
        except OSError:
            continue
    return {"Asia/Kolkata": "IN", "Asia/Calcutta": "IN", "Europe/London": "GB", "Asia/Singapore": "SG", "Asia/Dubai": "AE"}.get(
        zone, "US" if zone.startswith("America/") else ""
    )


def zone(given: str) -> str:
    given = given.strip().replace(" ", "_")
    if not _known(given):
        raise ValueError("Write it as an area and a city, for example Asia/Kolkata or Europe/London.")
    return given


def currency(given: str) -> str:
    if not re.fullmatch(r"[A-Za-z]{3}", given.strip()):
        raise ValueError("Use the three letters, for example INR, USD or EUR.")
    return given.strip().upper()


def month(given: str) -> str:
    """A month by its name or number, as its name."""
    found = [
        m for n, m in enumerate(MONTHS, 1) if given.strip() == str(n) or (len(given.strip()) > 2 and m.lower().startswith(given.strip().lower()))
    ]
    if len(found) != 1:
        raise ValueError("Write the name of a month, for example April.")
    return found[0]


def ask_company(talk: Talk, book: Book) -> None:
    now = book.data
    book.put("company", talk.ask("What is your company called?", str(now.get("company") or "")))
    about = talk.ask("What does it do? One or two sentences help Querion understand questions.", str(now.get("about") or ""), optional=True)
    if about:
        book.put("about", about)
    here = talk.ask("Time zone", str(now.get("timezone") or time_zone()), check=zone)
    book.put("timezone", here)
    money, first = _COUNTRIES.get(_country(here), ("USD", 1))
    chosen = talk.ask("Currency", str(now.get("currency") or money), check=currency)
    book.put("currency", chosen)
    book.put(
        "week_starts",
        talk.choose(
            "A week starts on",
            [Option("monday", "Monday"), Option("sunday", "Sunday"), Option("saturday", "Saturday")],
            str(now.get("week_starts") or "monday"),
        ),
    )
    begins = talk.ask("The financial year starts in", MONTHS[int(now.get("year_starts") or first) - 1], check=month)
    book.put("year_starts", MONTHS.index(begins) + 1)
    outputs = dict(now.get("outputs") or {})
    if chosen in ("INR", "NPR", "BDT", "PKR", "LKR"):
        if talk.yes("Write large numbers in lakh and crore?", outputs.get("numbers", "indian") == "indian"):
            book.put("outputs", {**outputs, "numbers": "indian"})
        elif outputs.pop("numbers", None):
            book.put("outputs", outputs or None)
    book.save()
