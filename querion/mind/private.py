"""Recognises what belongs to a person, and what is a password or key.

Personal data is found by the column's name and, because names lie, by its values. It is
only ever looked at here, inside this process: a personal value never goes into a prompt, a
file or a log. When in doubt a column counts as personal.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

# What a column holds, by the words in its name.
_NAMES: list[tuple[str, re.Pattern[str]]] = [
    ("secret", re.compile(r"password|passwd|pwd|secret|token|api_?key|private_?key|salt|otp|pin_?code_?hash|cvv|session_?id|cookie")),
    ("email", re.compile(r"e_?mail")),
    ("phone", re.compile(r"phone|mobile|whats_?app|contact_?(no|num)|telephone|\btel\b|cell_?(no|num)|msisdn|\bfax\b")),
    ("identity", re.compile(
        r"aadh?aa?r|\bpan(_?(no|num|number|card))?\b|passport|\bssn\b|social_?security|national_?id|tax_?id|\bdl_?no\b|licen[cs]e_?(no|num)|voter")),
    ("bank", re.compile(r"\biban\b|account_?(no|num|number)|card_?(no|num|number|last)|\bifsc\b|\bupi\b|\bvpa\b|routing_?(no|num)")),
    ("birth", re.compile(r"\bdob\b|birth|\bage\b")),
    ("address", re.compile(r"address|street|\baddr\b|addr_?(1|2|line)|line_?[12]\b|\blat(itude)?\b|\b(lng|lon|longitude)\b|\bgeo")),
    ("network", re.compile(r"\bip\b|ip_?addr|device_?id|user_?agent|\bimei\b|mac_?addr|advertising_?id")),
    ("health", re.compile(r"diagnos|medical|disease|blood_?group|disabilit|religion|caste|ethnic")),
    ("pay", re.compile(r"salary|\bctc\b|compensation|wage")),
    ("name", re.compile(
        r"\b(created|updated|approved|handled|assigned|closed|signed|checked|requested|reported|entered|sold)_(by|to)\b|assignee|sales_?(person|rep)\b|cashier|"
        r"(first|last|full|middle|sur|given|family|nick|display|user|customer|client|contact|patient|student|employee|staff|driver|owner|holder"
        r"|recipient|receiver|billing|shipping|father|mother|spouse|guardian|nominee|author|agent|rep|manager|person)_?names?\b|\bsurname\b|\buser_?name\b")),
]
# Tables that hold people, so that a plain "name" in them is somebody's.
_PEOPLE = re.compile(
    r"(^|[._])(customers?|users?|people|persons?|contacts?|leads?|employees?|staffs?|members?|patients?|students?|drivers?|clients?|subscribers?"
    r"|accounts?|profiles?|applicants?|candidates?|guests?|teachers?|doctors?|agents?|attendees?|recipients?|buyers?|sellers?|donors?|tenants?|riders?)($|_)")
_THINGS = re.compile(
    r"(product|item|categor|cit(y|ies)|state|countr|store|shop|branch|warehouse|brand|campaign|channel|plan|sku|region|zone|department|role|courier|vendor"
    r"|supplier|compan|project|event|page|file|status|type|tag|source|reason|service|feature|table|column|report|metric|segment|team|currenc|bank)")

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,200}\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?<![\w.])\+?\d[\d\s().\-]{7,16}\d(?![\w.])")
_CARD = re.compile(r"(?<!\d)(?:\d[ \-]?){13,19}(?!\d)")
_IDS = re.compile(r"(?<![A-Z0-9])[A-Z]{5}\d{4}[A-Z](?![A-Z0-9])|(?<!\d)\d{4}\s\d{4}\s\d{4}(?!\d)|(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")
_IP = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
_FULL_NAME = re.compile(r"(?:(?:Mr|Mrs|Ms|Dr|Shri|Smt)\.?\s)?[A-Z][a-z'\u2019\-]{1,20}(?:\s[A-Z]\.?)?(?:\s[A-Z][a-z'\u2019\-]{1,20}){1,2}")

_SECRETS = re.compile(
    r"(?:[a-z][a-z0-9+]{2,20}://[^\s:/@]*:)[^\s@]+(?=@)"                      # the password in a database address
    r"|\b(?:sk|pk|rk)[-_](?:live|test|ant|proj|or)?[-_]?[A-Za-z0-9_\-]{16,}"
    r"|\bxox[abeprs]-[A-Za-z0-9\-]{10,}|\bxapp-[A-Za-z0-9\-]{10,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}|\bglpat-[\w\-]{16,}"
    r"|\bAKIA[0-9A-Z]{16}\b|\bAIza[\w\-]{30,}|\bya29\.[\w\-]{20,}"
    r"|\beyJ[\w\-]{10,}\.[\w\-]{10,}\.[\w\-]{5,}"
    r"|\b\d{8,10}:AA[\w\-]{30,}"                                                # a Telegram bot token
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)"
    r"|(?i:\b(?:password|passwd|pwd|secret|api[_ ]?key|access[_ ]?token|auth[_ ]?token)\b\s*(?:is|=|:)\s*)[^\s,;]{4,}")


def words(name: str) -> str:
    """customerEmail and Customer-Email become customer_email."""
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name.strip().strip('"`[]'))
    return re.sub(r"[\s\-.]+", "_", name).lower()


def by_name(column: str, table: str = "") -> str:
    """What personal thing the names point at: "email", "phone", "name" and so on, or ""."""
    plain = words(column).replace("_", " _ ").replace(" _ ", "_")
    spaced = plain.replace("_", " ")
    for kind, pattern in _NAMES:
        if pattern.search(plain) or pattern.search(spaced):
            if kind == "name" and _THINGS.search(plain) and not re.search(r"customer|client|contact|person|user", plain):
                continue
            return kind
    if plain in ("name", "title_name", "names"):
        short = words(table.rsplit(".", 1)[-1])
        if _PEOPLE.search(short) and not _THINGS.search(short):
            return "name"
    return ""


def by_values(values: Iterable[Any]) -> str:
    """What personal thing the values look like. A few in many are enough, because one leaked address is too many."""
    texts = [str(v).strip() for v in values if isinstance(v, str) and str(v).strip()]
    if not texts:
        return ""
    few = max(1, len(texts) // 20)
    if sum(bool(_EMAIL.search(t)) for t in texts) >= few:
        return "email"
    if sum(any(_luhn(m.group(0)) for m in _CARD.finditer(t)) for t in texts) >= few:
        return "bank"
    if sum(bool(_IDS.search(t)) for t in texts) >= few:
        return "identity"
    if sum(bool(_PHONE.fullmatch(t)) and 10 <= sum(c.isdigit() for c in t) <= 15 and not _date(t) for t in texts) >= max(1, len(texts) // 4):
        return "phone"
    if sum(bool(_IP.fullmatch(t)) for t in texts) >= max(1, len(texts) // 4):
        return "network"
    if len(texts) >= 4 and sum(bool(_FULL_NAME.fullmatch(t)) for t in texts) >= 0.8 * len(texts) and len(set(texts)) > 0.6 * len(texts):
        return "name"
    return ""


def _date(text: str) -> bool:
    return bool(re.match(r"\d{4}-\d\d-\d\d", text))


def _luhn(text: str) -> bool:
    digits = [int(c) for c in text if c.isdigit()]
    if len(digits) < 13:
        return False
    total = sum(d if i % 2 == 0 else (d * 2 - 9 if d > 4 else d * 2) for i, d in enumerate(reversed(digits)))
    return total % 10 == 0


def redact(text: str) -> str:
    """Take keys and passwords out of text before it is kept."""
    return _SECRETS.sub(_covered, text)


def _covered(match: re.Match[str]) -> str:
    found = match.group(0)
    if "://" in found:
        return found[:found.index(":", found.index("://") + 3) + 1] + "[hidden]"
    label = re.match(r"(?i)(password|passwd|pwd|secret|api[_ ]?key|access[_ ]?token|auth[_ ]?token)\s*(is|=|:)\s*", found)
    return (label.group(0) if label else "") + "[hidden]"
