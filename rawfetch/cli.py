#!/usr/bin/env python3
"""Command line entry point: route a URL to the right adapter, print verbatim text.

Routing is deliberately dumb and readable (host match, then video id) so a reader can
tell at a glance which source a URL will hit. No network happens in this module.
"""
import argparse
import json
import random
import re
import sys
import time

from rawfetch import (__version__, notes, reddit_fetch, website_fetch, youtube_channel,
                      youtube_fetch)
from rawfetch.errors import RawfetchError, EXIT_BLOCKED, EXIT_UNEXPECTED, EXIT_USAGE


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
    parser.add_argument("url", nargs="+",
                        help="one URL, or several to fetch one after another "
                             "(a channel URL must be on its own)")
    parser.add_argument("--lang", metavar="ru,en",
                        help="caption language priority for YouTube (ordered)")
    parser.add_argument("--limit", metavar="N", default="10",
                        help="channel URLs: how many of the latest long-form videos to "
                             "list, 1..15 (default 10)")
    parser.add_argument("--pause", metavar="SECONDS", default="30-110",
                        help="several URLs: wait between them, a range for a random "
                             "wait (default 30-110) or a fixed number")
    parser.add_argument("--save", metavar="DIR",
                        help="write each fetched item as a Markdown note into DIR "
                             "(must exist; never overwrites) and print the file paths")
    parser.add_argument("--json", action="store_true", dest="as_json",
                        help="print {source_type, url, title, text} as JSON "
                             "(one object per line for several URLs)")
    parser.add_argument("--version", action="version",
                        version="rawfetch {}".format(__version__))
    args = parser.parse_args(argv)
    try:
        limit = _parse_limit(args.limit)
        pause = _parse_pause(args.pause)
        # Route everything before any network: a typo in the third URL should not
        # surface only after the first two were fetched and paused over.
        items = [(url,) + route(url) for url in args.url]
        if len(items) > 1 and any(t == "youtube_channel" for _, t, _ in items):
            raise RawfetchError(
                "a channel URL must be the only URL: list the channel first, then "
                "pass the video URLs you picked", EXIT_USAGE)
        if args.save is not None:
            if any(t == "youtube_channel" for _, t, _ in items):
                raise RawfetchError(
                    "--save does not apply to a channel list; save the videos you pick "
                    "from it", EXIT_USAGE)
            notes.check_folder(args.save)
    except RawfetchError as e:
        print("rawfetch: {}".format(e), file=sys.stderr)
        return e.exit_code
    if len(items) == 1:
        return _run_single(items[0], args, limit)
    return _run_batch(items, args, limit, pause)


def _fetch_one(url, source_type, ref, args, limit):
    """One adapter call -> {"title", "text"}. Raises like the adapters do."""
    if source_type == "youtube_channel":
        return youtube_channel.fetch(ref, limit=limit)
    if source_type == "youtube":
        languages = ([s.strip() for s in args.lang.split(",") if s.strip()]
                     if args.lang else None)
        return youtube_fetch.fetch(ref, url, languages=languages)
    if source_type == "reddit":
        return reddit_fetch.fetch(url)
    return website_fetch.fetch(url)


def _run_single(item, args, limit):
    """One URL: exactly the 0.3.1 contract (text or one JSON object, classed exit)."""
    url, source_type, ref = item
    try:
        result = _fetch_one(url, source_type, ref, args, limit)
        _emit(source_type, url, result, args, header=False)
    except RawfetchError as e:
        print("rawfetch: {}".format(e), file=sys.stderr)
        return e.exit_code
    except Exception as e:  # honest catch-all: report, never fabricate
        print("rawfetch: unexpected error: {!r}".format(e), file=sys.stderr)
        return EXIT_UNEXPECTED
    return 0


def _run_batch(items, args, limit, pause):
    """Several URLs, in order, with a pause between them.

    A block (exit 4) stops the run: every further request from that IP would only
    deepen it. Other failures are per-item; the exit code is the first failure's.
    """
    first_failure = 0
    for i, (url, source_type, ref) in enumerate(items):
        if i:
            wait = random.uniform(*pause)
            if wait > 0:
                print("rawfetch: waiting {} s before the next link".format(int(round(wait))),
                      file=sys.stderr)
            time.sleep(wait)
        try:
            result = _fetch_one(url, source_type, ref, args, limit)
            _emit(source_type, url, result, args, header=True)
            # Piped stdout is block-buffered: without this, an agent that kills a long
            # run during a pause gets nothing of what was already fetched.
            sys.stdout.flush()
        except RawfetchError as e:
            print("rawfetch: {}: {}".format(url, e), file=sys.stderr)
            if e.exit_code == EXIT_BLOCKED:
                for rest, _, _ in items[i + 1:]:
                    print("rawfetch: not fetched (stopped after a block): {}".format(rest),
                          file=sys.stderr)
                return EXIT_BLOCKED
            first_failure = first_failure or e.exit_code
            continue
        except Exception as e:  # honest catch-all: report, never fabricate
            print("rawfetch: {}: unexpected error: {!r}".format(url, e), file=sys.stderr)
            first_failure = first_failure or EXIT_UNEXPECTED
            continue
    return first_failure


def _emit(source_type, url, result, args, header):
    if args.save is not None:
        if source_type == "youtube":
            result = dict(result, author=youtube_fetch.author(url))
        print("saved: " + notes.save(args.save, source_type, url, result))
    elif args.as_json:
        print(json.dumps({"source_type": source_type, "url": url,
                          "title": result["title"], "text": result["text"]},
                         ensure_ascii=False))
    elif header:
        print("===== {} =====\n{}\n\n{}".format(result["title"] or url, url, result["text"]))
    else:
        print(result["text"])


def _parse_pause(text):
    """--pause "30-110" -> (30.0, 110.0); "15" -> (15.0, 15.0). Exit 2 on anything else."""
    m = re.match(r"^(\d+(?:\.\d+)?)(?:-(\d+(?:\.\d+)?))?$", text.strip())
    if m:
        lo = float(m.group(1))
        hi = float(m.group(2)) if m.group(2) else lo
        if lo <= hi:
            return lo, hi
    raise RawfetchError(
        "--pause takes seconds, a number like 15 or a range like 30-110 (low first), "
        "got {!r}".format(text), EXIT_USAGE)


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
