#!/usr/bin/env python3
"""Command line entry point: route a URL to the right adapter, print verbatim text.

Routing is deliberately dumb and readable (host match, then video id) so a reader can
tell at a glance which source a URL will hit. No network happens in this module.
"""
import argparse
import json
import os
import random
import re
import sys
import time

from rawfetch import (__version__, notes, reddit_fetch, website_fetch, youtube_channel,
                      youtube_fetch)
from rawfetch.errors import RawfetchError, EXIT_BLOCKED, EXIT_UNEXPECTED, EXIT_USAGE


def route(url):
    """Classify url -> ("youtube", video_id), ("youtube_channel", ref), ("reddit", None)
    or ("website", None). ref is ("id", "UC…") or ("page", url), see _channel_ref.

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
        if re.match(r"^https?://[^/]+/channel/", url, re.IGNORECASE):
            raise RawfetchError(
                "youtube channel URL, but no valid channel id in it (UC followed by "
                "22 characters)", EXIT_USAGE)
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
    # Intermixed: options may sit between URLs (`rawfetch A --json B`), as people and
    # agents tend to write them.
    args = parser.parse_intermixed_args(argv)
    if args.save:  # a quoted "~/Vault" reaches us unexpanded; agents often quote paths
        args.save = os.path.expanduser(args.save)
    try:
        limit = _parse_limit(args.limit)
        pause = _parse_pause(args.pause)
        # Route everything before any network: a typo in the third URL should not
        # surface only after the first two were fetched and paused over.
        items, seen = [], set()
        for url in args.url:
            source_type, ref = route(url)
            # A YouTube video is the same item under any URL form (youtu.be/X, watch?v=X&t=30).
            key = ref if source_type == "youtube" else url
            if key in seen:
                print("rawfetch: skipping duplicate link: {}".format(url), file=sys.stderr)
                continue
            seen.add(key)
            items.append((url, source_type, ref))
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
    if args.save is not None:  # a link already saved costs no request
        notes.refuse_if_saved(args.save, url, same=_same_item)
    if source_type == "youtube_channel":
        return youtube_channel.fetch(ref, limit=limit)
    if source_type == "youtube":
        languages = ([s.strip() for s in args.lang.split(",") if s.strip()]
                     if args.lang else None)
        if args.save is not None:  # one oEmbed request gives title and channel name
            return youtube_fetch.fetch(ref, url, languages=languages, want_author=True)
        return youtube_fetch.fetch(ref, url, languages=languages)
    if source_type == "reddit":
        return reddit_fetch.fetch(url)
    return website_fetch.fetch(url)


def _run_single(item, args, limit):
    """One URL: exactly the 0.3.1 contract (text or one JSON object, classed exit)."""
    url, source_type, ref = item
    try:
        result = _fetch_one(url, source_type, ref, args, limit)
        if args.save is not None:
            _emit(source_type, url, ref, result, args, header=False)
            return 0
    except RawfetchError as e:
        print("rawfetch: {}".format(e), file=sys.stderr)
        return e.exit_code
    except Exception as e:  # honest catch-all: report, never fabricate
        print("rawfetch: unexpected error: {!r}".format(e), file=sys.stderr)
        return EXIT_UNEXPECTED
    # Printing stays outside the try, as in 0.3.1: a closed pipe (`| head`) is not a
    # fetch error and is not reported as one.
    _emit(source_type, url, ref, result, args, header=False)
    return 0


def _run_batch(items, args, limit, pause):
    """Several URLs, in order, with a pause between them.

    A block (exit 4) stops the run: every further request from that IP would only
    deepen it. Ctrl-C stops it too (exit 130). Either way the links not fetched are
    named. Other failures are per-item; the exit code is the first failure's.
    """
    first_failure = 0
    if args.save is not None:  # already saved: no request, so no pause for it either
        todo = []
        for item in items:
            path = notes.find_saved(args.save, item[0], same=_same_item)
            if path:
                print("rawfetch: {}: already saved, not overwritten: {}".format(item[0], path),
                      file=sys.stderr)
                first_failure = first_failure or EXIT_USAGE
            else:
                todo.append(item)
        items = todo
    i = 0
    try:
        for i, (url, source_type, ref) in enumerate(items):
            if i:
                _pause(pause)
            code = _batch_item(url, source_type, ref, args, limit)
            if code == EXIT_BLOCKED:
                _not_fetched(items[i + 1:], "stopped after a block")
                return EXIT_BLOCKED
            first_failure = first_failure or code
    except KeyboardInterrupt:
        _not_fetched(items[i:], "interrupted")
        return 130
    return first_failure


def _same_item(saved_url, url):
    """Two links are one item: the same string, or the same YouTube video under any URL."""
    if saved_url == url:
        return True
    try:
        a, b = route(saved_url), route(url)
    except RawfetchError:
        return False
    return a[0] == b[0] == "youtube" and a[1] == b[1]


def _pause(pause):
    wait = random.uniform(*pause)
    if wait > 0:
        print("rawfetch: waiting {} s before the next link".format(int(round(wait))),
              file=sys.stderr)
    time.sleep(wait)


def _batch_item(url, source_type, ref, args, limit):
    """Fetch and emit one batch item; 0 on success, else the failure's exit code."""
    try:
        result = _fetch_one(url, source_type, ref, args, limit)
        _emit(source_type, url, ref, result, args, header=True)
        # Piped stdout is block-buffered: without this, an agent that kills a long
        # run during a pause gets nothing of what was already fetched.
        sys.stdout.flush()
    except RawfetchError as e:
        print("rawfetch: {}: {}".format(url, e), file=sys.stderr)
        return e.exit_code
    except Exception as e:  # honest catch-all: report, never fabricate
        print("rawfetch: {}: unexpected error: {!r}".format(url, e), file=sys.stderr)
        return EXIT_UNEXPECTED
    return 0


def _not_fetched(rest, why):
    for url, _, _ in rest:
        print("rawfetch: not fetched ({}): {}".format(why, url), file=sys.stderr)


def _emit(source_type, url, ref, result, args, header):
    if args.save is not None:
        fallback = ref if source_type == "youtube" else None  # the video id
        path = notes.save(args.save, source_type, url, result, fallback=fallback,
                          same=_same_item)
        print("saved: " + path)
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
