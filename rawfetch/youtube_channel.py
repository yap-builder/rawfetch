#!/usr/bin/env python3
"""YouTube channel adapter for rawfetch: a numbered list of the latest long-form videos.

WHY: someone who has not opened a channel for weeks wants "the last 10 full videos" and
then the captions of the ones they pick. Shorts are clips cut from those same videos and
would bury the list (on one channel, checked 2026-12-09, 13 of the last 15 uploads were
Shorts).

HOW: every channel has an uploads playlist whose id is the channel id with "UC" replaced.
The "UULF" variant holds long-form uploads only, and YouTube serves it as a public Atom
feed with the 15 newest entries, no key and no login. That prefix is undocumented: if
YouTube drops it, the feed answers 404 and the error says so, instead of guessing.

The channel id comes from the URL (/channel/UC…) or, for @handle, /c/ and /user/ URLs,
from the page's canonical link. A channel page also links other channels, so "the first
channel/UC… on the page" is the wrong id; the canonical link names the page itself.
"""
import re
import xml.etree.ElementTree as ET

import requests

from rawfetch.errors import (
    RawfetchError, network_error,
    EXIT_BLOCKED, EXIT_UNAVAILABLE, EXIT_WEBSITE_FAILED)

FEED = "https://www.youtube.com/feeds/videos.xml"
MAX_FEED = 15
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept-Language": "en"}
NS = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}

_CANONICAL = re.compile(
    r'<link rel="canonical" href="https://www\.youtube\.com/channel/(UC[A-Za-z0-9_-]{22})"')
_EXTERNAL_ID = re.compile(r'"externalId":"(UC[A-Za-z0-9_-]{22})"')


def fetch(ref, limit=10):
    """Return {"title": channel name or None, "text": numbered list}. RawfetchError on failure."""
    data = list_long_form(resolve_channel_id(ref), limit)
    return {"title": data["channel"], "text": format_listing(data)}


def resolve_channel_id(ref):
    """ref is ("id", "UC…") or ("page", url). Only the page form touches the network."""
    kind, value = ref
    if kind == "id":
        return value
    resp = _get(value)
    if "consent.youtube.com" in (resp.url or ""):
        raise RawfetchError(
            "youtube showed a cookie-consent page instead of the channel; pass the "
            "channel's /channel/UC… URL instead (it needs no page visit)", EXIT_WEBSITE_FAILED)
    _raise_for_status(resp.status_code, "channel page")
    m = _CANONICAL.search(resp.text) or _EXTERNAL_ID.search(resp.text)
    if not m:
        raise RawfetchError(
            "channel page loaded, but it does not name its channel id; pass the "
            "channel's /channel/UC… URL instead", EXIT_WEBSITE_FAILED)
    return m.group(1)


def list_long_form(channel_id, limit):
    """Newest-first long-form uploads: {"channel": str|None, "entries": [dict, …]}."""
    playlist_id = "UULF" + channel_id[2:]
    try:
        resp = requests.get(FEED, params={"playlist_id": playlist_id},
                            timeout=15, headers=HEADERS)
    except requests.RequestException as e:
        raise network_error(e)
    if resp.status_code == 404:
        raise RawfetchError(
            "no long-form video list for this channel (YouTube answered 404): the channel "
            "may have no full-length videos, or YouTube changed this undocumented feed",
            EXIT_UNAVAILABLE)
    _raise_for_status(resp.status_code, "video feed")
    try:
        root = ET.fromstring(resp.text.encode("utf-8"))
    except ET.ParseError:
        raise RawfetchError("the video feed is not valid XML", EXIT_WEBSITE_FAILED)
    entries = []
    for e in root.findall("atom:entry", NS):
        vid = e.findtext("yt:videoId", default="", namespaces=NS)
        entries.append({
            "video_id": vid,
            "title": e.findtext("atom:title", default="", namespaces=NS),
            "published": e.findtext("atom:published", default="", namespaces=NS)[:10],
            "url": "https://www.youtube.com/watch?v=" + vid,
        })
    if not entries:
        raise RawfetchError(
            "the channel's long-form video feed is empty", EXIT_WEBSITE_FAILED)
    return {"channel": root.findtext("atom:author/atom:name", namespaces=NS),
            "entries": entries[:limit]}


def format_listing(data):
    out = ["{}: latest long-form videos (Shorts excluded)".format(data.get("channel") or "channel")]
    for i, e in enumerate(data["entries"], 1):
        out += ["", "{}. {}".format(i, e["title"]), "   " + e["published"], "   " + e["url"]]
    out += ["", 'Fetch any of them: rawfetch "<url>" ["<url>" ...]']
    return "\n".join(out)


def _get(url):
    try:
        return requests.get(url, timeout=15, headers=HEADERS)
    except requests.RequestException as e:
        raise network_error(e)


def _raise_for_status(status, what):
    if status == 404:
        raise RawfetchError("{} not found (404)".format(what), EXIT_UNAVAILABLE)
    if status == 429:
        raise RawfetchError(
            "blocked: YouTube is rate-limiting this IP (429); try again later",
            EXIT_BLOCKED)
    if status != 200:
        raise RawfetchError("{} answered HTTP {}".format(what, status), EXIT_WEBSITE_FAILED)
