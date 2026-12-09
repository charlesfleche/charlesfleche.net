#!/usr/bin/env python3
"""vulu.py — the #VuLu log: the works the author saw, read or played.

Each VuLu is two files of the VuLu page, content/page/2026-11-28-vulu, with the same
stem, <YYYY-MM-DD>-<name>: the date the author finished the work, then a name
of lowercase letters, digits and dashes.

- <stem>.yml, the data: type, title and language, and optionally year,
  author, comment and alt (the alt text, English / French). See ENTRY_KEYS.
- <stem>.jpg, .jpeg or .png: the poster, the cover or a photo.

bin/mkbuild.py builds the page from them, grouped by year, then by type. Once
posted to Mastodon, <stem>.mastodon.json holds the API response: it marks the
VuLu as posted, and is committed.

add writes a VuLu: the yml, and a copy of the image. It commits nothing.
--dry-run only prints the caption and the status.

queue prints the VuLus not posted to Mastodon yet, one per line, oldest
first: nothing when every VuLu is posted. It runs no git, and needs no token.

post posts every VuLu of the queue to Mastodon, oldest first, then commits
and pushes their json. It refuses any uncommitted file of the VuLu page: a
VuLu is committed before it is posted. It first fetches, and pulls (rebase)
if the upstream branch has new commits: a VuLu posted from another clone is
not posted again. Right before the call that makes a post public, it writes
<stem>.mastodon.pending, and removes it once the json is written. A marker
left by a crash stops later posts: check Mastodon, write the json by hand if
the VuLu is posted, and delete the marker. The same Idempotency-Key for a
given VuLu also makes a retry within an hour, from any clone, return the
first post. --dry-run only prints the statuses: no git, no network, no token.

alt edits the Mastodon post of each posted VuLu whose alt in its yml is not
the description of its image on Mastodon: the text of the post does not
change, only the alt text of its image. Mastodon shows the post as edited,
and notifies the accounts that boosted it. It then commits and pushes the
updated json, with the same checks as post. --dry-run only prints the VuLus
it would edit: no git, no network, no token.

post and alt read the Mastodon access token from POSTER_MASTODON_API_TOKEN, which
bin/secrets.sh run sets. The token never reaches its child processes.

Usage, from the root of the repository:

    uv run python bin/vulu.py add 2026-11-28-soylent-green --image poster.jpg --type Film \\
        --title "Soylent Green" --year 1973 --language en --alt "Poster of ... / Affiche de ..."
    uv run python bin/vulu.py queue
    bin/secrets.sh run uv run python bin/vulu.py post
    bin/secrets.sh run uv run python bin/vulu.py alt
"""

import argparse
import contextlib
import dataclasses
import datetime
import fcntl
import json
import mimetypes
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
VULU_DIR = REPO_ROOT / "content" / "page" / "2026-11-28-vulu"

# The hashtag of each type, posted as is, and its section name on the page,
# in French as the page, in the order of the page. Hashtags have no accent: Mastodon makes #Serie
# and #Série the same hashtag, and #Serie is the one the author always wrote
TYPES = {
    "Film": "Films",
    "Serie": "Séries",
    "Livre": "Livres",
    "BD": "BD",
    "Joué": "Jeux",
    "Théâtre": "Théâtre",
    "Vu": "Spectacles",
    "Podcast": "Podcasts",
}
LANGUAGES = ("en", "fr")
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png")

# The keys of a yml, and whether they are required
ENTRY_KEYS = {
    "type": True,
    "title": True,
    "language": True,
    "year": False,
    "author": False,
    "comment": False,
    "alt": False,
}
# The files of the VuLu page that are not VuLus
PAGE_FILES = ("fr.md",)

_STEM_RE = re.compile(r"(?P<date>\d{4}-\d{2}-\d{2})-[a-z0-9]+(-[a-z0-9]+)*")
_TOKEN_RE = re.compile(r"[A-Za-z0-9._-]+")

_INSTANCE = "https://mamot.fr"
_NETWORK = "mastodon"
_USER_AGENT = "vulu.py (+https://charlesfleche.net)"


class VuluError(Exception):
    """A failure that the message explains: printed without a traceback."""


@dataclasses.dataclass
class Entry:
    stem: str
    date: datetime.date
    image: pathlib.Path
    type: str
    title: str
    language: str
    year: int | None
    author: str | None
    comment: str | None
    alt: str | None

    @property
    def caption(self) -> str:
        """Title, author (year): the caption of the page, and the first line of the status."""
        caption = self.title
        if self.author:
            caption += f", {self.author}"
        if self.year:
            caption += f" ({self.year})"
        return caption

    @property
    def status(self) -> str:
        status = f"#VuLu #{self.type} {self.caption}"
        if self.comment:
            status += f"\n\n{self.comment}"
        return status

    @property
    def yml(self) -> pathlib.Path:
        return self.image.with_name(f"{self.stem}.yml")

    @property
    def posted_json(self) -> pathlib.Path:
        return self.image.with_name(f"{self.stem}.{_NETWORK}.json")

    @property
    def pending_marker(self) -> pathlib.Path:
        return self.image.with_name(f"{self.stem}.{_NETWORK}.pending")


def parse_stem(stem: str) -> datetime.date:
    match = _STEM_RE.fullmatch(stem)
    if match is None:
        raise VuluError(f"{stem} is not <YYYY-MM-DD>-<name>, the name in lowercase letters, digits and dashes")
    return datetime.date.fromisoformat(match["date"])


def check_data(data: object, origin: str) -> dict:
    """data, if it is the data of a VuLu."""
    if not isinstance(data, dict):
        raise VuluError(f"{origin} is not a mapping")
    unknown = set(data) - set(ENTRY_KEYS)
    if unknown:
        raise VuluError(f"{origin}: unknown keys {', '.join(sorted(unknown))}, not in {', '.join(ENTRY_KEYS)}")
    missing = [key for key, required in ENTRY_KEYS.items() if required and key not in data]
    if missing:
        raise VuluError(f"{origin}: missing keys {', '.join(missing)}")
    for key, value in data.items():
        expected = int if key == "year" else str
        # YAML reads some titles as numbers or booleans: they need quotes
        if not isinstance(value, expected) or isinstance(value, bool):
            raise VuluError(f"{origin}: {key} must be a {expected.__name__}, not {value!r}: quote it")
        if expected is str and not value.strip():
            raise VuluError(f"{origin}: {key} is empty: remove it, or fill it")
    if data["type"] not in TYPES:
        raise VuluError(f"{origin}: type {data['type']!r} is not one of {', '.join(TYPES)}")
    if data["language"] not in LANGUAGES:
        raise VuluError(f"{origin}: language {data['language']!r} is not one of {', '.join(LANGUAGES)}")
    if "\n" in data["title"] or "\n" in data.get("author", ""):
        raise VuluError(f"{origin}: the title and the author are one line each")
    return data


def load_entries(directory: pathlib.Path = VULU_DIR) -> list[Entry]:
    """Every VuLu of directory, oldest first. Fails on any file that is not part of one."""
    files = {path.name: path for path in directory.iterdir()}
    for name in PAGE_FILES:
        files.pop(name)
    entries = []
    for yml in sorted(path for path in files.values() if path.suffix == ".yml"):
        stem = yml.stem
        date = parse_stem(stem)
        images = [files[f"{stem}{suffix}"] for suffix in IMAGE_SUFFIXES if f"{stem}{suffix}" in files]
        if len(images) != 1:
            raise VuluError(f"{yml} needs one image, {stem} with one of {', '.join(IMAGE_SUFFIXES)}: found {len(images)}")
        data = check_data(yaml.safe_load(yml.read_text(encoding="utf-8")), str(yml))
        entry = Entry(stem=stem, date=date, image=images[0], **{key: data.get(key) for key in ENTRY_KEYS})
        for path in (yml, entry.image, entry.posted_json, entry.pending_marker):
            files.pop(path.name, None)
        entries.append(entry)
    if files:
        raise VuluError(f"files of {directory} that belong to no VuLu: {', '.join(sorted(files))}")
    return sorted(entries, key=lambda entry: entry.stem)


def queue(entries: list[Entry]) -> list[Entry]:
    return [entry for entry in entries if not entry.posted_json.exists()]


def check_no_pending_post(entries: list[Entry]) -> None:
    for entry in entries:
        if entry.pending_marker.exists():
            raise VuluError(
                f"a post of {entry.stem} to Mastodon did not finish: check {_INSTANCE}/@charlesfleche for it. "
                f"If it is posted, write {entry.posted_json} by hand. In both cases, delete {entry.pending_marker}."
            )


class _Dumper(yaml.SafeDumper):
    """Writes the lines of a multiline string as they are: a | block."""


_Dumper.add_representer(
    str,
    lambda dumper, value: dumper.represent_scalar("tag:yaml.org,2002:str", value, style="|" if "\n" in value else None),
)


def dump_yml(data: dict) -> str:
    return yaml.dump(data, Dumper=_Dumper, allow_unicode=True, sort_keys=False, width=1000)


def write_json(path: pathlib.Path, data: object) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as fd:
        json.dump(data, fd, indent=4, sort_keys=True, ensure_ascii=False)
        fd.write("\n")
    tmp.replace(path)


# Git


def child_environment() -> dict[str, str]:
    """The environment of this process, without the token, nor the other
    secrets that bin/secrets.sh run lists in CHARLESFLECHE_SECRETS."""
    secrets = set(os.environ.get("CHARLESFLECHE_SECRETS", "").split()) | {"CHARLESFLECHE_SECRETS"}
    return {key: value for key, value in os.environ.items() if not key.startswith("POSTER_") and key not in secrets}


def git(*args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(REPO_ROOT), *args], check=True, env=child_environment(), stdout=subprocess.PIPE, text=True
    ).stdout


@contextlib.contextmanager
def repository_lock():
    """Serializes the posts of this clone."""
    git_dir = pathlib.Path(git("rev-parse", "--absolute-git-dir").strip())
    with open(git_dir / "vulu.lock", "w") as fd:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield


def check_committed() -> None:
    status = git("status", "--porcelain", "-z", "--untracked-files=all", "--", str(VULU_DIR))
    uncommitted = [entry for entry in status.split("\0") if entry]
    if uncommitted:
        raise VuluError(f"commit these files of the VuLu page first: {', '.join(uncommitted)}")


def pull_if_behind() -> None:
    """Pulls (rebase) if the upstream branch has commits this clone has not."""
    git("fetch", "--quiet")
    if git("rev-list", "--count", "HEAD..@{upstream}").strip() != "0":
        git("pull", "--rebase", "--quiet")


# Mastodon


def token() -> str:
    variable = "POSTER_MASTODON_API_TOKEN"
    if variable not in os.environ:
        raise VuluError(f"{variable} is not set: run this command through bin/secrets.sh run")
    # The error never shows the token
    if not _TOKEN_RE.fullmatch(os.environ[variable]):
        raise VuluError(f"{variable} is not a token: empty, or with other characters than letters, digits, ., _ and -")
    return os.environ[variable]


def request(method: str, path: str, auth: str, body: bytes | None = None, headers: dict | None = None) -> tuple[int, dict]:
    request = urllib.request.Request(
        f"{_INSTANCE}{path}",
        data=body,
        method=method,
        headers={"Authorization": f"Bearer {auth}", "User-Agent": _USER_AGENT, **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        raise VuluError(f"{method} {_INSTANCE}{path} returned {error.code}: {error.read()[:500]!r}") from error


def multipart(image: pathlib.Path, description: str) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    mimetype = mimetypes.guess_type(image.name)[0]
    body = b"".join(
        [
            f'--{boundary}\r\nContent-Disposition: form-data; name="description"\r\n\r\n'.encode(),
            description.encode(),
            f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{image.name}"\r\n'.encode(),
            f"Content-Type: {mimetype}\r\n\r\n".encode(),
            image.read_bytes(),
            f"\r\n--{boundary}--\r\n".encode(),
        ]
    )
    return body, f"multipart/form-data; boundary={boundary}"


def post_entry(entry: Entry, auth: str) -> dict:
    """Posts entry to Mastodon, and writes its json."""
    body, content_type = multipart(entry.image, entry.alt)
    status, media = request("POST", "/api/v2/media", auth, body, {"Content-Type": content_type})
    # The server answers 202 to the upload, then 206 to the polls, while it
    # processes the image, and 200 once it is ready
    deadline = time.monotonic() + 120
    while status != 200:
        if time.monotonic() > deadline:
            raise VuluError(f"media {media['id']} was still processing after 120s")
        time.sleep(2)
        status, media = request("GET", f"/api/v1/media/{media['id']}", auth)

    write_json(entry.pending_marker, {"media": media})
    _, posted = request(
        "POST",
        "/api/v1/statuses",
        auth,
        json.dumps(
            {"status": entry.status, "media_ids": [media["id"]], "visibility": "public", "language": entry.language}
        ).encode(),
        # The same for a given VuLu: Mastodon answers a retry within an hour,
        # from any clone, with the first post
        {"Content-Type": "application/json", "Idempotency-Key": f"vulu-{entry.stem}"},
    )
    write_json(entry.posted_json, posted)
    entry.pending_marker.unlink()
    return posted


def posted_alt(entry: Entry) -> str:
    """The description of the image of the post of entry, as Mastodon has it."""
    return json.loads(entry.posted_json.read_text(encoding="utf-8"))["media_attachments"][0]["description"] or ""


def edit_alt(entry: Entry, auth: str) -> dict:
    """Edits the post of entry to give its image the alt of entry, and writes its json."""
    posted = json.loads(entry.posted_json.read_text(encoding="utf-8"))
    if len(posted["media_attachments"]) != 1:
        raise VuluError(f"the post of {entry.stem} has {len(posted['media_attachments'])} images, not 1")
    media_id = posted["media_attachments"][0]["id"]
    # The text as it was written, not the HTML Mastodon made of it
    _, source = request("GET", f"/api/v1/statuses/{posted['id']}/source", auth)
    _, edited = request(
        "PUT",
        f"/api/v1/statuses/{posted['id']}",
        auth,
        json.dumps(
            {
                "status": source["text"],
                "spoiler_text": source["spoiler_text"],
                "sensitive": posted["sensitive"],
                "language": posted["language"],
                "media_ids": [media_id],
                "media_attributes": [{"id": media_id, "description": entry.alt}],
            }
        ).encode(),
        {"Content-Type": "application/json"},
    )
    write_json(entry.posted_json, edited)
    # Mastodon renders the same text again: a difference is a change of its
    # renderer, or of the text
    if edited["content"] != posted["content"]:
        print(f"warning: the HTML of {entry.stem} changed, check its text: {edited['url']}", file=sys.stderr)
    return edited


def print_entry(entry: Entry) -> None:
    print(f"{entry.stem} ({entry.language}, {entry.image.name})")
    print("  " + entry.status.replace("\n", "\n  "))
    print(f"  alt: {entry.alt or '(none)'}")


# Commands


def cmd_add(args: argparse.Namespace) -> None:
    parse_stem(args.stem)
    data = {
        key: getattr(args, key)
        for key in ENTRY_KEYS
        if getattr(args, key) is not None
    }
    check_data(data, args.stem)
    suffix = args.image.suffix.lower()
    if suffix == ".jpeg":
        suffix = ".jpg"
    if suffix not in IMAGE_SUFFIXES:
        raise VuluError(f"{args.image} is not one of {', '.join(IMAGE_SUFFIXES)}")
    if not args.alt:
        raise VuluError("a new VuLu needs an alt text")
    yml = VULU_DIR / f"{args.stem}.yml"
    image = VULU_DIR / f"{args.stem}{suffix}"
    entry = Entry(stem=args.stem, date=parse_stem(args.stem), image=image, **{key: data.get(key) for key in ENTRY_KEYS})
    existing = [path.name for path in VULU_DIR.glob(f"{args.stem}.*")]
    if existing:
        raise VuluError(f"{args.stem} exists: {', '.join(existing)}")
    print(f"caption: {entry.caption}\n")
    print_entry(entry)
    if args.dry_run:
        return
    shutil.copyfile(args.image, image)
    yml.write_text(dump_yml(data), encoding="utf-8")
    # Read back as the build reads it
    load_entries()
    print(f"\nwrote {yml.relative_to(REPO_ROOT)} and {image.relative_to(REPO_ROOT)}")


def cmd_queue(args: argparse.Namespace) -> None:
    for entry in queue(load_entries()):
        print(entry.stem, entry.status.splitlines()[0])


def cmd_post(args: argparse.Namespace) -> None:
    if args.dry_run:
        for entry in queue(load_entries()):
            print_entry(entry)
        return
    auth = token()
    with repository_lock():
        check_no_pending_post(load_entries())
        check_committed()
        pull_if_behind()
        entries = queue(load_entries())
        missing_alt = [entry.stem for entry in entries if not entry.alt]
        if missing_alt:
            raise VuluError(f"these VuLus have no alt text: {', '.join(missing_alt)}")
        if not entries:
            print("no VuLu to post")
            return
        for entry in entries:
            print_entry(entry)
            posted = post_entry(entry, auth)
            path = str(entry.posted_json)
            git("add", "--", path)
            git("commit", "--quiet", "--message", f"Post the VuLu {entry.stem} to Mastodon", "--", path)
            print(f"  posted: {posted['url']}")
        pull_if_behind()
        git("push", "--quiet")


def cmd_alt(args: argparse.Namespace) -> None:
    def changed() -> list[Entry]:
        return [entry for entry in load_entries() if entry.posted_json.exists() and entry.alt and entry.alt != posted_alt(entry)]

    if args.dry_run:
        for entry in changed():
            print(f"{entry.stem}\n  was: {posted_alt(entry) or '(none)'}\n  now: {entry.alt}")
        return
    auth = token()
    with repository_lock():
        check_no_pending_post(load_entries())
        check_committed()
        pull_if_behind()
        entries = changed()
        if not entries:
            print("no alt text to edit")
            return
        for entry in entries:
            edited = edit_alt(entry, auth)
            path = str(entry.posted_json)
            git("add", "--", path)
            git("commit", "--quiet", "--message", f"Edit the alt text of the VuLu {entry.stem} on Mastodon", "--", path)
            print(f"{entry.stem}: {edited['url']}")
        pull_if_behind()
        git("push", "--quiet")


def main() -> int:
    parser = argparse.ArgumentParser(prog="vulu", description=__doc__.splitlines()[0])
    subparsers = parser.add_subparsers(required=True)

    add = subparsers.add_parser("add", help="write a VuLu: its yml and its image, without committing")
    add.add_argument("stem", help="<YYYY-MM-DD>-<name>: the date the work was finished, and a name")
    add.add_argument("--image", type=pathlib.Path, required=True, help="the poster, the cover or a photo")
    add.add_argument("--type", required=True, choices=list(TYPES))
    add.add_argument("--title", required=True)
    add.add_argument("--year", type=int)
    add.add_argument("--author")
    add.add_argument("--comment", help="a second paragraph of the status, in the author's words")
    add.add_argument("--language", required=True, choices=LANGUAGES, help="the language of the status")
    add.add_argument("--alt", required=True, help="the alt text: English / French")
    add.add_argument("-n", "--dry-run", action="store_true", help="only print the caption and the status")
    add.set_defaults(func=cmd_add)

    queue_parser = subparsers.add_parser("queue", help="print the VuLus not posted yet, oldest first")
    queue_parser.set_defaults(func=cmd_queue)

    post = subparsers.add_parser("post", help="post the VuLus of the queue to Mastodon, commit and push")
    post.add_argument(
        "-n", "--dry-run", action="store_true", help="only print the statuses: no git, no network, no token"
    )
    post.set_defaults(func=cmd_post)

    alt = subparsers.add_parser("alt", help="edit the alt text of the posted VuLus whose yml alt changed")
    alt.add_argument(
        "-n", "--dry-run", action="store_true", help="only print the VuLus to edit: no git, no network, no token"
    )
    alt.set_defaults(func=cmd_alt)

    args = parser.parse_args()
    try:
        args.func(args)
    except VuluError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
