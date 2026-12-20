# SPDX-License-Identifier: GPL-3.0-or-later
"""Public Nexus Mods data. These requests need no account and never carry one."""

import json
import re
from datetime import datetime
from html import unescape
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from library import VERSION

ENDPOINT = "https://api.nexusmods.com/v2/graphql"
DOMAIN = "warhammer40kdarktide"
GAME_ID = 4943
PAGE = 50
TRENDING_DAYS = 45

LIST_FIELDS = (
    "modId name summary author pictureUrl modCategory{name} version endorsements downloads updatedAt"
)
SEARCH = (
    "query($f:ModsFilter,$s:[ModsSort!],$o:Int,$c:Int){mods(filter:$f,sort:$s,offset:$o,count:$c)"
    "{totalCount nodes{" + LIST_FIELDS + "}}}"
)
DETAILS = (
    "query($m:ID!,$g:ID!){mod(modId:$m,gameId:$g){" + LIST_FIELDS + " description "
    "modRequirements{nexusRequirements{nodes{modId modName notes gameId externalRequirement}}}}}"
)
SORTS = {
    "Trending": "endorsements",
    "Popular": "endorsements",
    "New": "createdAt",
    "Updated": "updatedAt",
}


def image_link(url):
    u = urlparse(url)
    return (
        u.hostname in ("staticdelivery.nexusmods.com", "images.nexusmods.com")
        and u.scheme == "https"
        and f"/{GAME_ID}/" in u.path
    )


def plain(text):
    """Nexus summaries can contain HTML breaks and entities."""
    return " ".join(unescape(re.sub(r"<[^>]*>|\[/?[a-z*][^\]]*\]", " ", unescape(text or ""))).split())


def query(text, variables):
    request = Request(
        ENDPOINT,
        data=json.dumps({"query": text, "variables": variables}).encode(),
        headers={
            "User-Agent": "Hammer/" + VERSION,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urlopen(request, timeout=15) as response:
            result = json.loads(response.read(8 * 1024**2))
    except HTTPError as error:
        error.close()
        raise ValueError(
            "Nexus rate limit reached. Try again later."
            if error.code == 429
            else f"Nexus Mods is unavailable right now (error {error.code})."
        ) from None
    if result.get("errors"):
        raise ValueError(str(result["errors"][0].get("message", "Nexus declined the request."))[:300])
    return result["data"]


def search(feed="Popular", text="", offset=0, now=None):
    filters = {
        "gameDomainName": [{"value": DOMAIN, "op": "EQUALS"}],
        "adultContent": [{"value": False, "op": "EQUALS"}],
    }
    # The wildcard filter already matches parts of words. Asterisks make it match nothing.
    if words := " ".join(re.findall(r"[\w'-]+", text)):
        filters["name"] = [{"value": words, "op": "WILDCARD"}]
    if feed == "Trending":
        since = int((now or datetime.now().astimezone()).timestamp()) - TRENDING_DAYS * 86400
        filters["createdAt"] = [{"value": str(since), "op": "GTE"}]
    page = query(SEARCH, {"f": filters, "s": [{SORTS[feed]: {"direction": "DESC"}}], "o": offset, "c": PAGE})[
        "mods"
    ]
    return page["totalCount"], page["nodes"]


def details(mid):
    mod = query(DETAILS, {"m": int(mid), "g": GAME_ID}).get("mod")
    if not mod:
        raise ValueError("This mod is not available on Nexus.")
    return mod


def images(mod):
    """Images in the description that Nexus itself hosts. Its API has no list of gallery images."""
    links = re.findall(
        r"\[img[^\]]*\]\s*(https://\S+?)\s*\[/img\]", mod.get("description") or "", re.IGNORECASE
    )
    return [u for u in dict.fromkeys(links) if image_link(u) and u != mod.get("pictureUrl")]


def requirements(mod):
    """Darktide mods that the author lists as required, as (Nexus ID, name, note)."""
    nodes = ((mod.get("modRequirements") or {}).get("nexusRequirements") or {}).get("nodes") or []
    return [
        (int(r["modId"]), r.get("modName") or f"Nexus {r['modId']}", plain(r.get("notes")))
        for r in nodes
        if not r.get("externalRequirement")
        and str(r.get("gameId")) == str(GAME_ID)
        and str(r.get("modId") or "").isdigit()
    ]


def short(number):
    """1234 becomes 1.2k."""
    for limit, suffix in ((1_000_000, "M"), (1000, "k")):
        if number >= limit:
            value = number / limit
            return (f"{value:.1f}".removesuffix(".0") if value < 100 else f"{value:.0f}") + suffix
    return str(number)


def day(value, style):
    try:
        return datetime.fromisoformat(value).astimezone().strftime(style)
    except (TypeError, ValueError):
        return ""
