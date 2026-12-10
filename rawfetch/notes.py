"""Save a fetched item as a Markdown note: YAML frontmatter, then the verbatim text.

WHY: people who keep notes (an Obsidian vault, a folder of Markdown) want the capture to
land as a file, not in a terminal. The note carries where the text came from and when,
so it still makes sense after the browser tab is gone.

Never overwrites: a second save of the same item is refused and the first file stays as
it was. The folder must already exist, so a typo in the path cannot create a stray folder.
"""
import datetime
import json
import os
from urllib.parse import urlsplit

from rawfetch.errors import RawfetchError, EXIT_USAGE

TYPES = {"youtube": "youtube-transcript", "reddit": "reddit", "website": "article"}
SLUG_MAX = 60


def save(folder, source_type, url, result, today=None, fallback=None, same=None):
    """Write one note into folder; return its path. RawfetchError (exit 2) on refusal.

    fallback names the file when there is no title (the caller passes the video id for
    YouTube); by default it is the last segment of the URL's path. same(saved_url, url)
    decides whether an existing note is this item (default: the same URL string).
    """
    check_folder(folder)
    today = today or datetime.date.today().isoformat()
    if not fallback:
        fallback = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1] or "untitled"
    name = filename(result.get("title"), fallback, today)
    refuse_if_saved(folder, url, same)
    body = render(source_type, url, result.get("title"), result["text"], today,
                  result.get("author"))
    # Two different items can share a name (long titles cut to the same 60-char slug,
    # or the same title twice). Only the same source is a duplicate; a different one
    # gets "-2", "-3", … so its text is not thrown away.
    stem = name[:-len(".md")]
    for n in range(1, 100):
        path = os.path.join(folder, name if n == 1 else "{}-{}.md".format(stem, n))
        try:
            with open(path, "x", encoding="utf-8") as f:
                f.write(body)
            return path
        except FileExistsError:
            if _is_same(_source_of(path), url, same):
                raise RawfetchError(
                    "file exists, not overwritten: {}".format(path), EXIT_USAGE)
    raise RawfetchError("too many notes with this name in {}".format(folder), EXIT_USAGE)


def find_saved(folder, url, same=None):
    """Path of a note in folder whose source: is url (any name, any day), else None.

    Reads only the frontmatter of the folder's own .md files, not subfolders, so the
    CLI can skip a link before fetching it again.
    """
    for entry in sorted(os.listdir(folder)):
        if entry.endswith(".md"):
            path = os.path.join(folder, entry)
            if _is_same(_source_of(path), url, same):
                return path
    return None


def _is_same(saved_url, url, same):
    if saved_url is None:
        return False
    return same(saved_url, url) if same else saved_url == url


def refuse_if_saved(folder, url, same=None):
    path = find_saved(folder, url, same)
    if path:
        raise RawfetchError("already saved, not overwritten: {}".format(path), EXIT_USAGE)


def _source_of(path):
    """The source: line of an existing note, or None if it has none or cannot be read."""
    try:
        with open(path, encoding="utf-8") as f:
            head = f.read(4096).split("\n---", 1)[0]  # frontmatter only
    except (OSError, UnicodeDecodeError):
        return None
    for line in head.splitlines():
        if line.startswith("source: "):
            return line[len("source: "):].strip()
    return None


def check_folder(folder):
    if not folder:
        raise RawfetchError("--save needs a folder (got an empty name)", EXIT_USAGE)
    if not os.path.isdir(folder):
        raise RawfetchError(
            "--save folder does not exist: {} (create it first)".format(folder), EXIT_USAGE)


def filename(title, fallback, today):
    """"{today}-{slug}.md"; slug from the title, else from fallback (e.g. the video id)."""
    # The fallback keeps its case: YouTube video ids are case-sensitive.
    slug = _slug(title or "") or _slug(fallback, lower=False) or "untitled"
    return "{}-{}.md".format(today, slug)


def render(source_type, url, title, text, today, author=None):
    lines = ["---"]
    if title:
        lines.append("title: " + _yaml_str(title))
    lines.append("source: " + url)
    if author:
        lines.append("author: " + _yaml_str(author))
    lines += ["type: " + TYPES.get(source_type, source_type), "fetched: " + today, "---", ""]
    if title:
        lines += ["# " + title, ""]
    return "\n".join(lines + [text]) + "\n"


def _slug(text, lower=True):
    out, dash = [], False
    for ch in (text.lower() if lower else text):
        if ch.isalnum():
            out.append(ch)
            dash = False
        elif not dash:
            out.append("-")
            dash = True
    return "".join(out).strip("-")[:SLUG_MAX].strip("-")


def _yaml_str(value):
    # A JSON string is a valid YAML double-quoted scalar: quotes, colons and
    # backslashes are escaped, and non-ASCII stays readable.
    return json.dumps(value, ensure_ascii=False)
