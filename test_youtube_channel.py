"""Offline tests for the channel adapter: requests.get is faked, no network."""
import os

import pytest
import requests

from rawfetch import youtube_channel
from rawfetch.errors import RawfetchError

HERE = os.path.dirname(__file__)
CHANNEL_ID = "UCabcdefghijklmnopqrstuv"
PAGE_URL = "https://www.youtube.com/@SomeChannel"


def fixture(name):
    with open(os.path.join(HERE, "tests", "fixtures", name), encoding="utf-8") as f:
        return f.read()


class FakeResp:
    def __init__(self, status_code=200, text="", url=PAGE_URL):
        self.status_code = status_code
        self.text = text
        self.url = url


def fake_get(responses, calls=None):
    """requests.get stand-in: pops responses in order, records (url, params)."""
    queue = list(responses)

    def get(url, params=None, timeout=None, headers=None):
        if calls is not None:
            calls.append((url, params))
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
    return get


@pytest.fixture
def no_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network used")
    monkeypatch.setattr(youtube_channel.requests, "get", boom)


def code_of(fn, *args):
    with pytest.raises(RawfetchError) as e:
        fn(*args)
    return e.value.exit_code, str(e.value)


# --- resolve_channel_id -------------------------------------------------------------

def test_resolve_id_ref_needs_no_network(no_network):
    assert youtube_channel.resolve_channel_id(("id", CHANNEL_ID)) == CHANNEL_ID


def test_resolve_page_uses_canonical_not_first_match(monkeypatch):
    monkeypatch.setattr(youtube_channel.requests, "get",
                        fake_get([FakeResp(text=fixture("channel_page.html"))]))
    assert youtube_channel.resolve_channel_id(("page", PAGE_URL)) == CHANNEL_ID


def test_resolve_falls_back_to_external_id(monkeypatch):
    page = '<html><a href="/channel/UCzzzzzzzzzzzzzzzzzzzzzz">x</a>' \
           '<script>{"externalId":"%s"}</script></html>' % CHANNEL_ID
    monkeypatch.setattr(youtube_channel.requests, "get", fake_get([FakeResp(text=page)]))
    assert youtube_channel.resolve_channel_id(("page", PAGE_URL)) == CHANNEL_ID


def test_resolve_consent_page_exit6_with_hint(monkeypatch):
    resp = FakeResp(text="<html>Before you continue to YouTube</html>",
                    url="https://consent.youtube.com/m?continue=https://www.youtube.com/@x")
    monkeypatch.setattr(youtube_channel.requests, "get", fake_get([resp]))
    code, msg = code_of(youtube_channel.resolve_channel_id, ("page", PAGE_URL))
    assert code == 6
    assert "/channel/UC" in msg


def test_resolve_404_exit5(monkeypatch):
    monkeypatch.setattr(youtube_channel.requests, "get", fake_get([FakeResp(404)]))
    assert code_of(youtube_channel.resolve_channel_id, ("page", PAGE_URL))[0] == 5


def test_resolve_429_exit4(monkeypatch):
    monkeypatch.setattr(youtube_channel.requests, "get", fake_get([FakeResp(429)]))
    assert code_of(youtube_channel.resolve_channel_id, ("page", PAGE_URL))[0] == 4


def test_resolve_no_id_on_page_exit6(monkeypatch):
    monkeypatch.setattr(youtube_channel.requests, "get",
                        fake_get([FakeResp(text="<html>nothing here</html>")]))
    assert code_of(youtube_channel.resolve_channel_id, ("page", PAGE_URL))[0] == 6


def test_network_error_exit7(monkeypatch):
    monkeypatch.setattr(youtube_channel.requests, "get",
                        fake_get([requests.ConnectionError("Connection refused")]))
    assert code_of(youtube_channel.resolve_channel_id, ("page", PAGE_URL))[0] == 7


# --- list_long_form -----------------------------------------------------------------

def test_list_requests_uulf_playlist(monkeypatch):
    calls = []
    monkeypatch.setattr(youtube_channel.requests, "get",
                        fake_get([FakeResp(text=fixture("uulf_feed.xml"))], calls))
    youtube_channel.list_long_form(CHANNEL_ID, 10)
    assert calls == [(youtube_channel.FEED, {"playlist_id": "UULFabcdefghijklmnopqrstuv"})]


def test_list_parses_entries_newest_first(monkeypatch):
    monkeypatch.setattr(youtube_channel.requests, "get",
                        fake_get([FakeResp(text=fixture("uulf_feed.xml"))]))
    data = youtube_channel.list_long_form(CHANNEL_ID, 10)
    assert data["channel"] == "Some Channel"
    assert data["entries"] == [
        {"video_id": "aaaaaaaaaa1", "title": "Newest video: tips & tricks",
         "published": "2026-12-09", "url": "https://www.youtube.com/watch?v=aaaaaaaaaa1"},
        {"video_id": "aaaaaaaaaa2", "title": "Второе видео на русском",
         "published": "2026-12-01", "url": "https://www.youtube.com/watch?v=aaaaaaaaaa2"},
        {"video_id": "aaaaaaaaaa3", "title": "Oldest one",
         "published": "2026-11-20", "url": "https://www.youtube.com/watch?v=aaaaaaaaaa3"},
    ]


def test_list_respects_limit(monkeypatch):
    monkeypatch.setattr(youtube_channel.requests, "get",
                        fake_get([FakeResp(text=fixture("uulf_feed.xml"))]))
    data = youtube_channel.list_long_form(CHANNEL_ID, 2)
    assert [e["video_id"] for e in data["entries"]] == ["aaaaaaaaaa1", "aaaaaaaaaa2"]


def test_list_feed_404_exit5_names_undocumented_feed(monkeypatch):
    monkeypatch.setattr(youtube_channel.requests, "get", fake_get([FakeResp(404)]))
    code, msg = code_of(youtube_channel.list_long_form, CHANNEL_ID, 10)
    assert code == 5
    assert "long-form" in msg and "undocumented" in msg


def test_list_empty_feed_exit6(monkeypatch):
    empty = ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">'
             '<title>Videos</title><author><name>Some Channel</name></author></feed>')
    monkeypatch.setattr(youtube_channel.requests, "get", fake_get([FakeResp(text=empty)]))
    assert code_of(youtube_channel.list_long_form, CHANNEL_ID, 10)[0] == 6


def test_list_malformed_xml_exit6(monkeypatch):
    monkeypatch.setattr(youtube_channel.requests, "get",
                        fake_get([FakeResp(text="<feed><entry>")]))
    assert code_of(youtube_channel.list_long_form, CHANNEL_ID, 10)[0] == 6


# --- format_listing / fetch -----------------------------------------------------------

def test_format_listing_shape():
    text = youtube_channel.format_listing({"channel": "Some Channel", "entries": [
        {"video_id": "aaaaaaaaaa1", "title": "First", "published": "2026-12-09",
         "url": "https://www.youtube.com/watch?v=aaaaaaaaaa1"}]})
    assert text.splitlines() == [
        "Some Channel: latest long-form videos (Shorts excluded)", "",
        "1. First", "   2026-12-09", "   https://www.youtube.com/watch?v=aaaaaaaaaa1", "",
        'Fetch any of them: rawfetch "<url>" ["<url>" ...]']


def test_fetch_page_ref_end_to_end(monkeypatch):
    monkeypatch.setattr(youtube_channel.requests, "get", fake_get([
        FakeResp(text=fixture("channel_page.html")),
        FakeResp(text=fixture("uulf_feed.xml"))]))
    result = youtube_channel.fetch(("page", PAGE_URL), limit=1)
    assert result["title"] == "Some Channel"
    assert "1. Newest video: tips & tricks" in result["text"]
    assert "aaaaaaaaaa2" not in result["text"]
