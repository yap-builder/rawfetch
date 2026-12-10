"""Offline tests for saving a fetched item as a Markdown note."""
import pytest

from rawfetch import notes
from rawfetch.errors import RawfetchError

URL = "https://youtu.be/aaaaaaaaaa1"
TODAY = "2026-12-09"


def test_render_frontmatter():
    text = notes.render("youtube", URL, 'A "quoted": title', "words", TODAY, "Some Channel")
    assert text.splitlines()[:7] == [
        "---", 'title: "A \\"quoted\\": title"', "source: " + URL,
        'author: "Some Channel"', "type: youtube-transcript", "fetched: " + TODAY, "---"]
    assert text.endswith('# A "quoted": title\n\nwords\n')


def test_render_omits_author_when_none():
    text = notes.render("website", "https://example.com/a", "T", "body", TODAY)
    assert "author:" not in text
    assert "type: article" in text


def test_render_without_title_has_no_heading():
    text = notes.render("website", "https://example.com/a", None, "body", TODAY)
    assert "title:" not in text
    assert text.endswith("---\n\nbody\n")


@pytest.mark.parametrize("title,expected", [
    ("Build a 1-Person Business", "2026-12-09-build-a-1-person-business.md"),
    ('a/b\\c:d*e?f"g<h>i|j', "2026-12-09-a-b-c-d-e-f-g-h-i-j.md"),
    ("Как это работает", "2026-12-09-как-это-работает.md"),
    ("", "2026-12-09-aaaaaaaaaa1.md"),
    (None, "2026-12-09-aaaaaaaaaa1.md"),
    ("!!!", "2026-12-09-aaaaaaaaaa1.md"),
])
def test_filename(title, expected):
    assert notes.filename(title, "aaaaaaaaaa1", TODAY) == expected


def test_filename_long_title_capped_at_60_chars_slug():
    name = notes.filename("word " * 40, "x", TODAY)
    slug = name[len(TODAY) + 1:-len(".md")]
    assert len(slug) <= 60
    assert not slug.endswith("-")


def test_save_refuses_overwrite_keeps_first(tmp_path):
    first = {"title": "Same", "text": "first"}
    path = notes.save(str(tmp_path), "website", "https://example.com/a", first, TODAY)
    with pytest.raises(RawfetchError) as e:
        notes.save(str(tmp_path), "website", "https://example.com/a",
                   {"title": "Same", "text": "second"}, TODAY)
    assert e.value.exit_code == 2
    assert "not overwritten" in str(e.value)
    with open(path, encoding="utf-8") as f:
        assert f.read().endswith("first\n")


def test_save_missing_folder_exit2(tmp_path):
    with pytest.raises(RawfetchError) as e:
        notes.save(str(tmp_path / "nope"), "website", "https://example.com/a",
                   {"title": "T", "text": "x"}, TODAY)
    assert e.value.exit_code == 2


def test_save_uses_author_from_result(tmp_path):
    path = notes.save(str(tmp_path), "youtube", URL,
                      {"title": "T", "text": "x", "author": "Some Channel"}, TODAY)
    with open(path, encoding="utf-8") as f:
        assert 'author: "Some Channel"' in f.read()


LONG = "Complete Python Course for Beginners From Zero to Hero in One Video Part "


def test_save_distinct_items_same_slug_both_kept(tmp_path):
    a = notes.save(str(tmp_path), "youtube", "https://youtu.be/aaaaaaaaaa1",
                   {"title": LONG + "1", "text": "one"}, TODAY)
    b = notes.save(str(tmp_path), "youtube", "https://youtu.be/aaaaaaaaaa2",
                   {"title": LONG + "2", "text": "two"}, TODAY)
    assert a != b
    with open(a, encoding="utf-8") as f:
        assert f.read().endswith("one\n")
    with open(b, encoding="utf-8") as f:
        assert f.read().endswith("two\n")


def test_save_same_url_refused_even_after_suffix(tmp_path):
    notes.save(str(tmp_path), "youtube", "https://youtu.be/aaaaaaaaaa1",
               {"title": LONG + "1", "text": "one"}, TODAY)
    notes.save(str(tmp_path), "youtube", "https://youtu.be/aaaaaaaaaa2",
               {"title": LONG + "2", "text": "two"}, TODAY)
    with pytest.raises(RawfetchError) as e:
        notes.save(str(tmp_path), "youtube", "https://youtu.be/aaaaaaaaaa2",
                   {"title": LONG + "2", "text": "again"}, TODAY)
    assert "not overwritten" in str(e.value)
    assert len(list(tmp_path.iterdir())) == 2
