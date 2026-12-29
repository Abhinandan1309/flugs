"""Finding something out on the web the way a careful person does: from several sites, and not from the first page alone."""
from __future__ import annotations

import re
from urllib.parse import urlparse

LOOKS_UP = re.compile(r"\bbro\w{0,2}s(?:e|ing)\b|\bresearch|\b(?:search|look|find|gather|collect|read)\b.{0,60}\b(?:web|internet|online|net)\b|\b(?:from|on|across) the (?:web|internet|net)\b", re.I)
PUTS_TOGETHER = re.compile(r"\bpp?tx?s?\b|power ?point|slide|presentation|\bdeck|report|document|article|essay|summar|compar|overview|\bnotes?\b|write", re.I)
# One page that is there already, or that they name themselves: then that one is meant, and no others
ONE_PLACE = re.compile(r"\b(?:this|that|the (?:open|current|same))\b(?: [\w-]+){0,2} (?:pages?|sites?|websites?|articles?|tabs?|links?|posts?)\b|https?://|\bwww\.|\b[a-z0-9-]+\.(?:com|org|net|in|io|gov|edu|co)\b", re.I)
SEARCHES = re.compile(r"^(?:www\.)?(?:google|bing|duckduckgo|yahoo|ecosia|startpage|brave|baidu|naver)\.|^search\.|^(?:newtab|new-tab-page)")
ADDRESS = re.compile(r"address|search or enter|url", re.I)
ENOUGH = 3


def site(obs) -> str:
    """The website in front, or nothing if it is only a page of search results, or no website at all."""
    for e in obs.elements:
        if e.kind in ("edit", "combobox") and e.value and ADDRESS.search(e.name):
            value = e.value.strip()
            if " " in value or "." not in value:
                return ""
            host = (urlparse(value if "://" in value else "https://" + value).hostname or "").lower()
            return "" if not host or SEARCHES.search(host) else ".".join(host.removeprefix("www.").split(".")[-3:])
    return ""


def needed(request: str) -> bool:
    """Whether several sources are called for. A single fact, such as a price or an opening time, takes only one good page,
    and so does a page that they point at."""
    return bool(LOOKS_UP.search(request) and PUTS_TOGETHER.search(request) and not ONE_PLACE.search(request))


def missing(request: str, sites: set[str]) -> str:
    if not needed(request) or len(sites) >= ENOUGH:
        return ""
    so_far = f"only {', '.join(sorted(sites))}" if sites else "no website yet"
    return (f"The user asked you to find this out on the web, and you have read {so_far}. First search the web for it, open the best results from "
            f"other sites, at least {ENOUGH} different ones in all, and read them. Then put together what they say, and name them as sources")
