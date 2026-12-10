#!/usr/bin/env python3
"""YouTube transcript adapter for rawfetch (verbatim capture, zero LLM).

WHY: an AI assistant can't pull YouTube captions itself. This adapter turns a video URL
into the raw caption text. Capture, not judgment: plain space-join of caption snippets,
no cleanup. Errors are classed (no captions != IP block != video gone) so the user can
tell what actually happened. Title comes from keyless oEmbed and is never fatal.

Except-order is load-bearing: IpBlocked subclasses RequestBlocked, so swapping those two
blocks would make the IP-block message unreachable. Same for AgeRestricted/VideoUnavailable.
"""
import requests
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import (
    TranscriptsDisabled, NoTranscriptFound, VideoUnavailable,
    IpBlocked, RequestBlocked, PoTokenRequired, AgeRestricted,
)

from rawfetch.errors import (
    RawfetchError, network_error,
    EXIT_NO_CAPTIONS, EXIT_BLOCKED, EXIT_UNAVAILABLE)

OEMBED = "https://www.youtube.com/oembed"


def fetch(video_id, url, languages=None):
    """Return {"title": str|None, "text": str}. Raises RawfetchError on known failures."""
    langs = list(languages) if languages else ["en"]
    api = YouTubeTranscriptApi()
    try:
        try:
            transcript = api.fetch(video_id, languages=langs)
        except NoTranscriptFound:
            transcript = _any_available(api, video_id)
    except (TranscriptsDisabled, NoTranscriptFound):
        raise RawfetchError(
            "no captions: this video has no transcripts at all "
            "(subtitles disabled or missing)", EXIT_NO_CAPTIONS)
    except PoTokenRequired:
        raise RawfetchError(
            "blocked: YouTube demands a PO token for this request "
            "(common on datacenter IPs; try a residential IP)", EXIT_BLOCKED)
    except IpBlocked:
        raise RawfetchError(
            "blocked: YouTube has blocked this IP for transcript requests "
            "(common on datacenter IPs; try a residential IP)", EXIT_BLOCKED)
    except RequestBlocked:
        raise RawfetchError(
            "blocked: YouTube rejected the request (bot protection); "
            "try again later or from a residential IP", EXIT_BLOCKED)
    except AgeRestricted:
        raise RawfetchError(
            "video unavailable: age-restricted, captions need a signed-in "
            "session which rawfetch does not do", EXIT_UNAVAILABLE)
    except VideoUnavailable:
        raise RawfetchError(
            "video unavailable: private, deleted or region-locked",
            EXIT_UNAVAILABLE)
    except requests.RequestException as e:
        # The library talks to YouTube through requests, honouring HTTPS_PROXY /
        # HTTP_PROXY from the environment. DNS failures, refused connections,
        # timeouts and dead proxies all surface here, a different fact than
        # "YouTube answered and said no" (exit 4/5).
        raise network_error(e)
    text = " ".join(s.text for s in transcript.snippets)
    if not text.strip():
        # A transcript that exists but carries no words is a failure, not a success:
        # printing nothing with exit 0 would read as "this video has no speech".
        raise RawfetchError(
            "no captions: a transcript exists but contains no text", EXIT_NO_CAPTIONS)
    return {"title": _title(url), "text": text}


def _any_available(api, video_id):
    """Requested languages missing -> first available transcript, else no-captions.

    Raises our own error rather than constructing the library's TranscriptsDisabled:
    its __init__ signature is not part of a stable contract across the 1.x range this
    package allows, and the tests already have to bypass it with __new__ for that reason.
    """
    transcripts = list(api.list(video_id))
    if not transcripts:
        raise RawfetchError(
            "no captions: this video has no transcripts at all "
            "(subtitles disabled or missing)", EXIT_NO_CAPTIONS)
    return transcripts[0].fetch()


def _title(url):
    """Video title via oEmbed (no API key). Any failure -> None, never fatal."""
    return _oembed(url, "title")


def author(url):
    """Channel name via oEmbed, for saved notes only. Any failure -> None, never fatal."""
    return _oembed(url, "author_name")


def _oembed(url, field):
    try:
        resp = requests.get(OEMBED, params={"url": url, "format": "json"}, timeout=10)
        if resp.status_code != 200:
            return None
        return resp.json().get(field)
    except Exception:
        return None
