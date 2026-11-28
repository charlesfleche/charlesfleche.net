"""Finds a book, a comic, a game, a play or a show, and its cover or image.

Usage:
    python3 find.py books QUERY
    python3 find.py wiki fr|en QUERY
    python3 find.py image fr|en TITLE

books searches Open Library, and prints one line per result: <title> |
<authors> | <first publication year> | <Open Library page> | <cover URL>.

wiki searches Wikipedia in one language, and prints one line per result:
<title> | <short description> | <page URL> | <image URL>, the image being the
main one of the page: the cover of a book or a game, the poster of a show.
The description tells what the work is: "2018 video game", "roman de ...".
Wikipedia leaves out the non-free images, such as most game covers: then the
image is "no image", and image gives it.

image prints the URL of the image of the infobox of the Wikipedia page TITLE.

None of them needs a token.
"""

import json
import re
import sys
import urllib.parse
import urllib.request

# A generic client name: no personal detail goes to these services
_HEADERS = {"User-Agent": "vulu-find/1.0", "Accept": "application/json"}


def get(url: str, **params: str) -> dict:
    request = urllib.request.Request(f"{url}?" + urllib.parse.urlencode(params), headers=_HEADERS)
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def books(query: str) -> None:
    results = get(
        "https://openlibrary.org/search.json",
        q=query,
        limit="10",
        fields="key,title,author_name,first_publish_year,cover_i",
    )["docs"]
    if not results:
        raise SystemExit(f"no book found for {query!r}")
    for result in results:
        cover = result.get("cover_i")
        print(
            result["title"],
            ", ".join(result.get("author_name", ["no author"])),
            result.get("first_publish_year", "no year"),
            f"https://openlibrary.org{result['key']}",
            f"https://covers.openlibrary.org/b/id/{cover}-L.jpg" if cover else "no cover",
            sep=" | ",
        )


def wiki(language: str, query: str) -> None:
    pages = (
        get(
            f"https://{language}.wikipedia.org/w/api.php",
            action="query",
            format="json",
            formatversion="2",
            generator="search",
            gsrsearch=query,
            gsrlimit="8",
            prop="pageimages|description|info",
            piprop="original",
            inprop="url",
        )
        .get("query", {})
        .get("pages", [])
    )
    if not pages:
        raise SystemExit(f"nothing found on {language}.wikipedia.org for {query!r}")
    for page in sorted(pages, key=lambda page: page["index"]):
        print(
            page["title"],
            page.get("description", "no description"),
            page["fullurl"],
            page.get("original", {}).get("source", "no image"),
            sep=" | ",
        )


def image(language: str, title: str) -> None:
    api = f"https://{language}.wikipedia.org/w/api.php"
    page = get(
        api, action="parse", format="json", formatversion="2", page=title, prop="wikitext", redirects="1"
    )["parse"]
    # | image = Far Cry 5 boxart.jpg, or [[File:...]] in some infoboxes
    match = re.search(r"^\s*\|\s*(?:image|cover|poster|affiche|couverture)\s*=\s*(?:\[\[)?(?:(?:File|Fichier|Image):)?([^|\]\n<]+)", page["wikitext"], re.MULTILINE | re.IGNORECASE)
    if match is None or not match[1].strip():
        raise SystemExit(f"no infobox image on {language}.wikipedia.org/wiki/{page['title']}")
    pages = get(
        api, action="query", format="json", formatversion="2", titles=f"File:{match[1].strip()}", prop="imageinfo", iiprop="url"
    )["query"]["pages"]
    if "imageinfo" not in pages[0]:
        raise SystemExit(f"{match[1].strip()} of {page['title']} has no file")
    print(pages[0]["imageinfo"][0]["url"])


command = sys.argv[1]
if command == "books":
    books(sys.argv[2])
elif command == "wiki":
    if sys.argv[2] not in ("fr", "en"):
        raise SystemExit(f"language must be fr or en, not {sys.argv[2]}")
    wiki(sys.argv[2], sys.argv[3])
elif command == "image":
    if sys.argv[2] not in ("fr", "en"):
        raise SystemExit(f"language must be fr or en, not {sys.argv[2]}")
    image(sys.argv[2], sys.argv[3])
else:
    raise SystemExit(f"command must be books, wiki or image, not {command}")
