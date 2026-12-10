#!/usr/bin/env python3
"""Command line entry point: route a URL to the right adapter, print verbatim text.

Routing is deliberately dumb and readable (host match, then video id) so a reader can
tell at a glance which source a URL will hit. No network happens in this module.
"""
import argparse
import json
import re
import sys

from rawfetch import (__version__, reddit_fetch, website_fetch, youtube_channel,
                      youtube_fetch)
from rawfetch.errors import RawfetchError, EXIT_UNEXPECTED, EXIT_USAGE


def route(url):
    """Classify url -> ("youtube", video_id), ("reddit", None) or ("website", None).

    RawfetchError on junk. Lookalike hosts (notreddit.com, myyoutube.com) are websites.
    """
    # Scheme is case-insensitive per RFC 3986; browsers and curl accept HTTPS://.
    if not re.match(r"^https?://", url, re.IGNORECASE):
        hint = ""
        if re.match(r"^[\w-]+(\.[\w-]+)+(/\S*)?$", url):  # looks like a bare domain
            hint = "; did you mean https://{} ?".format(url)
        raise RawfetchError("not an http(s) URL: {}{}".format(url, hint), EXIT_USAGE)
    m = re.match(r"^https?://([^/]+)", url, re.IGNORECASE)
    if not m:
        # "https://" and "https:///path" have a scheme but no host. Without this the
        # regex returns None and the caller sees a bare AttributeError as exit 1.
        raise RawfetchError("no host in URL: {}".format(url), EXIT_USAGE)
    host = m.group(1).lower().split(":")[0]
    if host in ("reddit.com", "redd.it") or host.endswith(".reddit.com"):
        return "reddit", None
    if host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com"):
        vid = _video_id(url, host)
        if vid:
            return "youtube", vid
        ref = _channel_ref(url)
        if ref:
            return "youtube_channel", ref
        raise RawfetchError(
            "youtube URL, but no 11-char video id found in it", EXIT_USAGE)
    return "website", None


def _channel_ref(url):
    """Channel URL -> ("id", "UC…") when the id is in the URL, ("page", url) when it must
    be read from the channel page (@handle, /c/, /user/). None for anything else.

    A video id always wins (checked first by route), so a watch URL carrying a channel
    hint stays a video.
    """
    m = re.search(r"^https?://[^/]+/channel/(UC[A-Za-z0-9_-]{22})(?:[/?#]|$)", url,
                  re.IGNORECASE)
    if m:
        return "id", m.group(1)
    if re.match(r"^https?://[^/]+/(?:@[^/?#]+|c/[^/?#]+|user/[^/?#]+)", url, re.IGNORECASE):
        return "page", url
    return None


def _video_id(url, host):
    if host == "youtu.be":
        m = re.match(r"^https?://youtu\.be/([A-Za-z0-9_-]{11})", url, re.IGNORECASE)
        return m.group(1) if m else None
    m = re.search(r"[?&]v=([A-Za-z0-9_-]{11})", url)
    if m:
        return m.group(1)
    m = re.search(r"/(?:shorts|live|embed)/([A-Za-z0-9_-]{11})", url)
    return m.group(1) if m else None


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="rawfetch",
        description="Print verbatim text from a URL: YouTube captions, a Reddit post "
                    "with its top comments (or a list of posts), or the article text "
                    "of a plain web page. No LLM, no summaries.")
    parser.add_argument("url")
    parser.add_argument("--lang", metavar="ru,en",
                        help="caption language priority for YouTube (ordered)")
    parser.add_argument("--limit", metavar="N", default="10",
                        help="channel URLs: how many of the latest long-form videos to "
                             "list, 1..15 (default 10)")
    parser.add_argument("--json", action="store_true", dest="as_json",
                        help="print {source_type, url, title, text} as JSON")
    parser.add_argument("--version", action="version",
                        version="rawfetch {}".format(__version__))
    args = parser.parse_args(argv)
    try:
        limit = _parse_limit(args.limit)
        source_type, video_id = route(args.url)
        if source_type == "youtube_channel":
            result = youtube_channel.fetch(video_id, limit=limit)
        elif source_type == "youtube":
            languages = ([s.strip() for s in args.lang.split(",") if s.strip()]
                         if args.lang else None)
            result = youtube_fetch.fetch(video_id, args.url, languages=languages)
        elif source_type == "reddit":
            result = reddit_fetch.fetch(args.url)
        else:
            result = website_fetch.fetch(args.url)
    except RawfetchError as e:
        print("rawfetch: {}".format(e), file=sys.stderr)
        return e.exit_code
    except Exception as e:  # honest catch-all: report, never fabricate
        print("rawfetch: unexpected error: {!r}".format(e), file=sys.stderr)
        return EXIT_UNEXPECTED
    if args.as_json:
        print(json.dumps({"source_type": source_type, "url": args.url,
                          "title": result["title"], "text": result["text"]},
                         ensure_ascii=False))
    else:
        print(result["text"])
    return 0


def _parse_limit(text):
    """--limit as an int in 1..15 (the channel feed holds at most 15), else exit 2."""
    try:
        n = int(text)
    except ValueError:
        n = 0
    if not 1 <= n <= youtube_channel.MAX_FEED:
        raise RawfetchError(
            "--limit must be a whole number in 1..15 (a channel feed holds at most 15 "
            "videos), got {!r}".format(text), EXIT_USAGE)
    return n


if __name__ == "__main__":
    sys.exit(main())
