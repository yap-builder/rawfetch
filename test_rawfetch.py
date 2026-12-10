"""Offline tests for routing and the CLI contract (adapters mocked)."""
import json
import socket

import pytest

from rawfetch import cli
from rawfetch.errors import RawfetchError, network_error


@pytest.mark.parametrize("url,vid", [
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ("https://youtube.com/watch?foo=1&v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ("https://youtu.be/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ("https://m.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ("https://music.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ("https://www.youtube.com/shorts/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ("https://www.youtube.com/live/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ("https://www.youtube.com/embed/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ("HTTPS://WWW.YOUTUBE.COM/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),  # scheme+host case
    ("HTTPS://youtu.be/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
])
def test_route_youtube(url, vid):
    assert cli.route(url) == ("youtube", vid)


@pytest.mark.parametrize("url,ref", [
    ("https://www.youtube.com/channel/UCabcdefghijklmnopqrstuv",
     ("id", "UCabcdefghijklmnopqrstuv")),
    ("https://www.youtube.com/channel/UCabcdefghijklmnopqrstuv/featured",
     ("id", "UCabcdefghijklmnopqrstuv")),
    ("https://www.youtube.com/@SomeChannel",
     ("page", "https://www.youtube.com/@SomeChannel")),
    ("https://www.youtube.com/@SomeChannel/videos",
     ("page", "https://www.youtube.com/@SomeChannel/videos")),
    ("https://youtube.com/@Some.Channel-1/streams?si=x",
     ("page", "https://youtube.com/@Some.Channel-1/streams?si=x")),
    ("https://www.youtube.com/@%D0%9A%D0%B0%D0%BD%D0%B0%D0%BB",
     ("page", "https://www.youtube.com/@%D0%9A%D0%B0%D0%BD%D0%B0%D0%BB")),
    ("https://www.youtube.com/c/SomeName",
     ("page", "https://www.youtube.com/c/SomeName")),
    ("https://www.youtube.com/user/SomeName",
     ("page", "https://www.youtube.com/user/SomeName")),
])
def test_route_youtube_channel(url, ref):
    assert cli.route(url) == ("youtube_channel", ref)


def test_route_video_wins_over_channel_path():
    assert cli.route("https://www.youtube.com/watch?v=dQw4w9WgXcQ&ab_channel=X") == \
        ("youtube", "dQw4w9WgXcQ")


def test_route_youtube_playlist_still_rejected_exit2():
    with pytest.raises(RawfetchError) as e:
        cli.route("https://www.youtube.com/playlist?list=PLxyz")
    assert e.value.exit_code == 2


@pytest.mark.parametrize("url", [
    "https://example.com/article",
    "http://blog.example.org/post?v=dQw4w9WgXcQ",   # v= param on non-youtube host
    "https://myyoutube.com/watch?v=dQw4w9WgXcQ",     # lookalike host
    "HTTP://Example.COM/article",                    # uppercase scheme, plain site
])
def test_route_website(url):
    assert cli.route(url) == ("website", None)


@pytest.mark.parametrize("url", [
    "ftp://example.com/x",
    "not a url",
    "https://www.youtube.com/feed/history",          # youtube host, no video id
    "https://",                                      # scheme, no host
    "http://",
    "https:///path",                                 # empty host, non-empty path
])
def test_route_rejects_exit2(url):
    with pytest.raises(RawfetchError) as ei:
        cli.route(url)
    assert ei.value.exit_code == 2


def test_main_plain_prints_only_text(monkeypatch, capsys):
    monkeypatch.setattr(cli.website_fetch, "fetch",
                        lambda url: {"title": "T", "text": "verbatim body"})
    rc = cli.main(["https://example.com/a"])
    out = capsys.readouterr()
    assert rc == 0
    assert out.out == "verbatim body\n"   # no title, pipe-clean


def test_main_json_shape(monkeypatch, capsys):
    monkeypatch.setattr(cli.youtube_fetch, "fetch",
                        lambda vid, url, languages=None: {"title": "T", "text": "txt"})
    rc = cli.main(["https://youtu.be/dQw4w9WgXcQ", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert data == {"source_type": "youtube",
                    "url": "https://youtu.be/dQw4w9WgXcQ",
                    "title": "T", "text": "txt"}


def test_main_passes_lang_priority(monkeypatch):
    seen = {}

    def fake(vid, url, languages=None):
        seen["languages"] = languages
        return {"title": None, "text": "x"}

    monkeypatch.setattr(cli.youtube_fetch, "fetch", fake)
    cli.main(["https://youtu.be/dQw4w9WgXcQ", "--lang", "ru,en"])
    assert seen["languages"] == ["ru", "en"]


def test_main_rawfetcherror_to_stderr_and_code(monkeypatch, capsys):
    def fail(url):
        raise RawfetchError("website fetch failed: HTTP 404", 6)

    monkeypatch.setattr(cli.website_fetch, "fetch", fail)
    rc = cli.main(["https://example.com/gone"])
    err = capsys.readouterr()
    assert rc == 6
    assert "HTTP 404" in err.err and err.out == ""


def test_main_unexpected_exit1(monkeypatch, capsys):
    def boom(url):
        raise RuntimeError("surprise")

    monkeypatch.setattr(cli.website_fetch, "fetch", boom)
    rc = cli.main(["https://example.com/x"])
    assert rc == 1
    assert "unexpected" in capsys.readouterr().err


def _refused_local_port():
    """A localhost port that was just free; connecting to it gets refused, fast."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture
def dead_proxy_env(monkeypatch):
    """Route everything through a proxy that refuses connections. Offline by design:
    the real libraries run, but the only connection attempted is to localhost."""
    proxy = "http://127.0.0.1:{}".format(_refused_local_port())
    monkeypatch.setenv("HTTPS_PROXY", proxy)
    monkeypatch.setenv("HTTP_PROXY", proxy)
    for var in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(var, raising=False)


def test_dead_proxy_youtube_is_exit7_not_unexpected(dead_proxy_env, capsys):
    """End-to-end proof that env proxies are honoured on the YouTube path and that a
    broken proxy lands as a classed network error, not exit 1."""
    rc = cli.main(["https://www.youtube.com/watch?v=jNQXAC9IVRw"])
    assert rc == 7
    assert "network error" in capsys.readouterr().err


def test_dead_proxy_website_is_exit7_not_unexpected(dead_proxy_env, capsys):
    rc = cli.main(["https://example.com/article"])
    assert rc == 7
    assert "network error" in capsys.readouterr().err


def test_version_flag_prints_version(capsys):
    with pytest.raises(SystemExit) as ei:
        cli.main(["--version"])
    assert ei.value.code == 0
    assert "rawfetch" in capsys.readouterr().out


# --- found by the QA pass: newcomer-friendly messages --------------------------------------

def test_bare_domain_suggests_https():
    with pytest.raises(RawfetchError) as ei:
        cli.route("example.com/page")
    assert ei.value.exit_code == 2
    assert "did you mean https://example.com/page" in str(ei.value)


def test_plain_word_gets_no_suggestion():
    with pytest.raises(RawfetchError) as ei:
        cli.route("hello")
    assert "did you mean" not in str(ei.value)


@pytest.mark.parametrize("raw,short", [
    ("HTTPSConnectionPool(host='x.invalid', port=443): Max retries exceeded "
     "(Caused by NameResolutionError(\"Failed to resolve 'x.invalid'\"))",
     "could not resolve the host name"),
    ("HTTPConnectionPool(host='localhost', port=9): Max retries exceeded "
     "(Caused by NewConnectionError('[Errno 61] Connection refused'))",
     "connection refused"),
    ("HTTPSConnectionPool(host='a.b', port=443): Read timed out. (read timeout=20)",
     "timed out"),
])
def test_network_error_is_short_and_plain(raw, short, monkeypatch):
    for var in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY",
                "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    msg = str(network_error(Exception(raw)))
    assert msg.startswith("network error: could not reach the source: " + short)
    assert "Max retries" not in msg


# --- channel URLs (0.4.0) ------------------------------------------------------------

CHANNEL = "https://www.youtube.com/@SomeChannel"


def _fake_channel(seen=None):
    def fetch(ref, limit=10):
        if seen is not None:
            seen["ref"], seen["limit"] = ref, limit
        return {"title": "Some Channel", "text": "Some Channel: list"}
    return fetch


def test_main_channel_prints_listing(monkeypatch, capsys):
    monkeypatch.setattr(cli.youtube_channel, "fetch", _fake_channel())
    rc = cli.main([CHANNEL])
    assert rc == 0
    assert capsys.readouterr().out == "Some Channel: list\n"


def test_main_channel_json_shape(monkeypatch, capsys):
    monkeypatch.setattr(cli.youtube_channel, "fetch", _fake_channel())
    rc = cli.main([CHANNEL, "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out) == {
        "source_type": "youtube_channel", "url": CHANNEL,
        "title": "Some Channel", "text": "Some Channel: list"}


def test_main_limit_passed_through(monkeypatch):
    seen = {}
    monkeypatch.setattr(cli.youtube_channel, "fetch", _fake_channel(seen))
    assert cli.main([CHANNEL, "--limit", "3"]) == 0
    assert seen == {"ref": ("page", CHANNEL), "limit": 3}


def test_main_limit_default_10(monkeypatch):
    seen = {}
    monkeypatch.setattr(cli.youtube_channel, "fetch", _fake_channel(seen))
    cli.main([CHANNEL])
    assert seen["limit"] == 10


@pytest.mark.parametrize("bad", ["0", "16", "-1", "x"])
def test_main_limit_out_of_range_exit2(bad, monkeypatch, capsys):
    monkeypatch.setattr(cli.youtube_channel, "fetch",
                        lambda *a, **k: pytest.fail("network before validation"))
    rc = cli.main([CHANNEL, "--limit", bad])
    assert rc == 2
    assert "1..15" in capsys.readouterr().err


def test_main_limit_on_video_url_is_ignored(monkeypatch, capsys):
    monkeypatch.setattr(cli.youtube_fetch, "fetch",
                        lambda vid, url, languages=None: {"title": "T", "text": "txt"})
    assert cli.main(["https://youtu.be/dQw4w9WgXcQ", "--limit", "3"]) == 0
    assert capsys.readouterr().out == "txt\n"


# --- several URLs per call (0.4.0) -----------------------------------------------------

A, B, C = ("https://example.com/a", "https://example.com/b", "https://example.com/c")


def _site(results, calls):
    """website_fetch.fetch stand-in: results maps url -> dict or RawfetchError."""
    def fetch(url):
        calls.append(url)
        r = results[url]
        if isinstance(r, Exception):
            raise r
        return r
    return fetch


@pytest.fixture
def sleeps(monkeypatch):
    seen = []
    monkeypatch.setattr(cli.time, "sleep", seen.append)
    return seen


def _ok(url):
    return {"title": "T " + url[-1], "text": "text " + url[-1]}


def test_batch_default_pause_is_random_30_110(monkeypatch, capsys, sleeps):
    drawn, args = iter([31.5, 99.0]), []

    def uniform(lo, hi):
        args.append((lo, hi))
        return next(drawn)
    monkeypatch.setattr(cli.random, "uniform", uniform)
    calls = []
    monkeypatch.setattr(cli.website_fetch, "fetch", _site({u: _ok(u) for u in (A, B, C)}, calls))
    assert cli.main([A, B, C]) == 0
    assert calls == [A, B, C]
    assert args == [(30.0, 110.0), (30.0, 110.0)]
    assert sleeps == [31.5, 99.0]
    assert "waiting 32 s before the next link" in capsys.readouterr().err


def test_batch_fixed_pause(monkeypatch, sleeps):
    monkeypatch.setattr(cli.website_fetch, "fetch", _site({u: _ok(u) for u in (A, B, C)}, []))
    assert cli.main([A, B, C, "--pause", "2"]) == 0
    assert sleeps == [2.0, 2.0]


def test_batch_custom_range(monkeypatch, sleeps):
    args = []
    monkeypatch.setattr(cli.random, "uniform", lambda lo, hi: args.append((lo, hi)) or lo)
    monkeypatch.setattr(cli.website_fetch, "fetch", _site({u: _ok(u) for u in (A, B)}, []))
    assert cli.main([A, B, "--pause", "5-9"]) == 0
    assert args == [(5.0, 9.0)]


@pytest.mark.parametrize("bad", ["-1", "9-5", "a-b", "5-", ""])
def test_bad_pause_exit2(bad, monkeypatch, capsys):
    monkeypatch.setattr(cli.website_fetch, "fetch",
                        lambda url: pytest.fail("network before validation"))
    assert cli.main([A, B, "--pause", bad]) == 2
    assert "--pause" in capsys.readouterr().err


def test_batch_stops_on_block_and_lists_rest(monkeypatch, capsys, sleeps):
    calls = []
    monkeypatch.setattr(cli.website_fetch, "fetch", _site(
        {A: _ok(A), B: RawfetchError("blocked: rate-limited", 4), C: _ok(C)}, calls))
    assert cli.main([A, B, C, "--pause", "0"]) == 4
    assert calls == [A, B]
    err = capsys.readouterr().err
    assert "blocked: rate-limited" in err
    assert "not fetched (stopped after a block): " + C in err


def test_batch_continues_after_other_failure(monkeypatch, capsys, sleeps):
    calls = []
    monkeypatch.setattr(cli.website_fetch, "fetch", _site(
        {A: RawfetchError("no captions: none", 3), B: _ok(B)}, calls))
    assert cli.main([A, B, "--pause", "0"]) == 3
    assert calls == [A, B]
    out = capsys.readouterr().out
    assert out == "===== T b =====\n{}\n\ntext b\n".format(B)


def test_batch_json_lines(monkeypatch, capsys, sleeps):
    monkeypatch.setattr(cli.website_fetch, "fetch", _site({u: _ok(u) for u in (A, B)}, []))
    assert cli.main([A, B, "--json", "--pause", "0"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [json.loads(x) for x in lines] == [
        {"source_type": "website", "url": A, "title": "T a", "text": "text a"},
        {"source_type": "website", "url": B, "title": "T b", "text": "text b"}]


def test_batch_channel_mixed_with_other_urls_exit2(monkeypatch, capsys):
    monkeypatch.setattr(cli.website_fetch, "fetch", lambda url: pytest.fail("fetched"))
    monkeypatch.setattr(cli.youtube_channel, "fetch", lambda *a, **k: pytest.fail("fetched"))
    assert cli.main([CHANNEL, A]) == 2
    assert "channel" in capsys.readouterr().err


def test_batch_bad_url_rejected_before_any_fetch(monkeypatch, capsys):
    monkeypatch.setattr(cli.website_fetch, "fetch", lambda url: pytest.fail("fetched"))
    assert cli.main([A, "not a url"]) == 2


def test_single_url_output_unchanged(monkeypatch, capsys, sleeps):
    monkeypatch.setattr(cli.website_fetch, "fetch", _site({A: _ok(A)}, []))
    assert cli.main([A]) == 0
    assert capsys.readouterr().out == "text a\n"
    assert sleeps == []


# --- --save DIR (0.4.0) ----------------------------------------------------------------

def test_cli_save_prints_paths_not_text(monkeypatch, tmp_path, capsys, sleeps):
    monkeypatch.setattr(cli.website_fetch, "fetch", _site({u: _ok(u) for u in (A, B)}, []))
    assert cli.main([A, B, "--save", str(tmp_path), "--pause", "0"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 2 and all(line.startswith("saved: " + str(tmp_path)) for line in out)
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        p.split("/")[-1] for p in sorted(line[len("saved: "):] for line in out)]
    assert "text a" not in capsys.readouterr().out


def test_cli_save_with_channel_url_exit2(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cli.youtube_channel, "fetch", lambda *a, **k: pytest.fail("fetched"))
    assert cli.main([CHANNEL, "--save", str(tmp_path)]) == 2
    assert "--save" in capsys.readouterr().err


def test_cli_save_missing_folder_checked_before_network(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cli.website_fetch, "fetch", lambda url: pytest.fail("fetched"))
    assert cli.main([A, "--save", str(tmp_path / "missing")]) == 2
    assert "does not exist" in capsys.readouterr().err


def test_cli_save_youtube_puts_author_in_frontmatter(monkeypatch, tmp_path):
    seen = {}

    def fetch(vid, url, languages=None, want_author=False):
        seen["want_author"] = want_author
        return {"title": "V", "text": "words", "author": "Some Channel"}
    monkeypatch.setattr(cli.youtube_fetch, "fetch", fetch)
    assert cli.main(["https://youtu.be/dQw4w9WgXcQ", "--save", str(tmp_path)]) == 0
    assert seen == {"want_author": True}
    (note,) = list(tmp_path.iterdir())
    assert 'author: "Some Channel"' in note.read_text(encoding="utf-8")


def test_cli_save_youtube_without_title_named_by_video_id(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.youtube_fetch, "fetch",
                        lambda vid, url, languages=None, want_author=False:
                        {"title": None, "text": "words", "author": None})
    assert cli.main(["https://youtu.be/dQw4w9WgXcQ?si=zzz", "--save", str(tmp_path)]) == 0
    (note,) = list(tmp_path.iterdir())
    assert note.name.endswith("-dQw4w9WgXcQ.md")


def test_cli_save_existing_file_is_item_failure_exit2(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cli.website_fetch, "fetch", _site({A: _ok(A)}, []))
    assert cli.main([A, "--save", str(tmp_path)]) == 0
    assert cli.main([A, "--save", str(tmp_path)]) == 2
    assert "not overwritten" in capsys.readouterr().err


def test_batch_flushes_each_item_before_the_pause(monkeypatch):
    import io

    class Out(io.StringIO):
        flushes = 0

        def flush(self):
            Out.flushes += 1
            super().flush()
    out = Out()
    monkeypatch.setattr(cli.sys, "stdout", out)
    seen = []
    monkeypatch.setattr(cli.time, "sleep", lambda s: seen.append((Out.flushes, out.getvalue())))
    monkeypatch.setattr(cli.website_fetch, "fetch", _site({u: _ok(u) for u in (A, B)}, []))
    assert cli.main([A, B, "--pause", "1"]) == 0
    flushes_at_pause, written_at_pause = seen[0]
    assert "text a" in written_at_pause
    assert flushes_at_pause >= 1


def test_cli_save_empty_string_exit2(monkeypatch, capsys):
    monkeypatch.setattr(cli.website_fetch, "fetch", lambda url: pytest.fail("fetched"))
    assert cli.main([A, "--save", ""]) == 2
    assert "needs a folder" in capsys.readouterr().err


def test_options_between_urls_work(monkeypatch, capsys, sleeps):
    monkeypatch.setattr(cli.website_fetch, "fetch", _site({u: _ok(u) for u in (A, B)}, []))
    assert cli.main([A, "--json", B, "--pause", "0"]) == 0
    assert len(capsys.readouterr().out.splitlines()) == 2


def test_route_malformed_channel_id_says_channel(capsys):
    with pytest.raises(RawfetchError) as e:
        cli.route("https://www.youtube.com/channel/UCshort")
    assert e.value.exit_code == 2
    assert "channel id" in str(e.value)


def test_single_url_broken_pipe_propagates_like_031(monkeypatch):
    monkeypatch.setattr(cli.website_fetch, "fetch", _site({A: _ok(A)}, []))

    class Broken:
        def write(self, s):
            raise BrokenPipeError()

        def flush(self):
            pass
    monkeypatch.setattr(cli.sys, "stdout", Broken())
    with pytest.raises(BrokenPipeError):
        cli.main([A])


def test_batch_skips_duplicate_url(monkeypatch, capsys, sleeps):
    calls = []
    monkeypatch.setattr(cli.website_fetch, "fetch", _site({u: _ok(u) for u in (A, B)}, calls))
    assert cli.main([A, A, B, "--pause", "1"]) == 0
    assert calls == [A, B]
    assert sleeps == [1.0]
    assert "duplicate" in capsys.readouterr().err


def test_batch_ctrl_c_during_pause_lists_not_fetched(monkeypatch, capsys):
    def interrupt(s):
        raise KeyboardInterrupt
    monkeypatch.setattr(cli.time, "sleep", interrupt)
    calls = []
    monkeypatch.setattr(cli.website_fetch, "fetch", _site({u: _ok(u) for u in (A, B, C)}, calls))
    assert cli.main([A, B, C, "--pause", "1"]) == 130
    captured = capsys.readouterr()
    assert calls == [A]
    assert "text a" in captured.out
    assert "not fetched (interrupted): " + B in captured.err
    assert "not fetched (interrupted): " + C in captured.err


def test_cli_save_already_saved_link_is_not_fetched_again(monkeypatch, tmp_path, capsys):
    calls = []
    monkeypatch.setattr(cli.website_fetch, "fetch", _site({A: _ok(A)}, calls))
    assert cli.main([A, "--save", str(tmp_path)]) == 0
    assert cli.main([A, "--save", str(tmp_path)]) == 2
    assert calls == [A]
    assert "already saved" in capsys.readouterr().err


def test_batch_skips_same_video_in_another_url_form(monkeypatch, capsys, sleeps):
    calls = []

    def fetch(vid, url, languages=None, want_author=False):
        calls.append(vid)
        return {"title": "V", "text": "words"}
    monkeypatch.setattr(cli.youtube_fetch, "fetch", fetch)
    assert cli.main(["https://youtu.be/dQw4w9WgXcQ",
                     "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=30", "--pause", "0"]) == 0
    assert calls == ["dQw4w9WgXcQ"]
    assert "duplicate" in capsys.readouterr().err


def test_batch_already_saved_items_cost_no_pause(monkeypatch, tmp_path, capsys, sleeps):
    calls = []
    monkeypatch.setattr(cli.website_fetch, "fetch", _site({u: _ok(u) for u in (A, B, C)}, calls))
    assert cli.main([A, B, "--save", str(tmp_path), "--pause", "5"]) == 0
    sleeps.clear()
    calls.clear()
    assert cli.main([A, B, C, "--save", str(tmp_path), "--pause", "5"]) == 2
    assert calls == [C]
    assert sleeps == []
    err = capsys.readouterr().err
    assert "already saved" in err and A in err and B in err


def test_cli_save_same_video_other_url_refused_before_fetch(monkeypatch, tmp_path, capsys):
    calls = []

    def fetch(vid, url, languages=None, want_author=False):
        calls.append(url)
        return {"title": "V", "text": "words", "author": None}
    monkeypatch.setattr(cli.youtube_fetch, "fetch", fetch)
    assert cli.main(["https://youtu.be/dQw4w9WgXcQ", "--save", str(tmp_path)]) == 0
    assert cli.main(["https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=30",
                     "--save", str(tmp_path)]) == 2
    assert len(calls) == 1
    assert len(list(tmp_path.iterdir())) == 1
    assert "already saved" in capsys.readouterr().err


def test_cli_save_quoted_tilde_path_expands(monkeypatch, tmp_path):
    (tmp_path / "Vault").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(cli.website_fetch, "fetch", _site({A: _ok(A)}, []))
    assert cli.main([A, "--save", "~/Vault"]) == 0
    assert len(list((tmp_path / "Vault").iterdir())) == 1
