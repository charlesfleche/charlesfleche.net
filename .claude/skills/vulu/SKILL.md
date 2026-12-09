---
name: vulu
description: Add a #VuLu to the VuLu page of the user's blog, https://charlesfleche.net/vulu/, and post it on their Mastodon account (@charlesfleche@mamot.fr), with the poster or cover and its alt text. Use when the user gives a title to log as a VuLu, asks to post, toot or log a #VuLu, or says they watched, read, played or saw a film, series, book, comic, game or show.
---

# Add a #VuLu

#VuLu ("Vu, Lu": seen, read) is the user's log of the works they finish. The blog is its source of truth: each VuLu is a file of the VuLu page, `content/page/2026-11-28-vulu`, which shows them by year, then by type. When the user publishes the blog, `bin/publish.sh` posts to Mastodon, https://mamot.fr/@charlesfleche, each VuLu that is not posted yet. Mastodon only: never Instagram.

A post is public as soon as it is sent, and stays in the feeds of its followers even if deleted. Always show the draft and ask before you publish.

## What the user gives

Usually a title only, such as "Soylent Green" or "Far Cry 5". Sometimes also a comment, a date, a type, a year or a season. Find the rest yourself.

## Find the type and the work

Search the title in all of these at once, then decide the type from the results:

```
bin/secrets.sh run python3 .claude/skills/vulu/tmdb.py search movie "Soylent Green"
bin/secrets.sh run python3 .claude/skills/vulu/tmdb.py search tv "Soylent Green"
python3 .claude/skills/vulu/find.py books "Soylent Green"
python3 .claude/skills/vulu/find.py wiki en "Soylent Green"
```

- `tmdb.py` finds films (`movie`) and series (`tv`). It reads `TMDB_API_TOKEN`, which `bin/secrets.sh run` sets. If the token is missing, ask the user to add it with `bin/secrets.sh edit`, in their own terminal. Do not scrape the TMDB website.
- `find.py books` searches Open Library: books and comics.
- `find.py wiki en|fr` searches Wikipedia. Its short description tells what the work is: "2018 video game", "bande dessinée", "pièce de théâtre", "one-man show". Use `fr` for a French title.

| Type | For |
|------|-----|
| `Film` | a film, also an animated film or a documentary |
| `Serie` | a TV series or a miniseries |
| `Livre` | a book, also an essay |
| `BD` | a comic, a graphic novel, a manga |
| `Joué` | a video game |
| `Théâtre` | a play |
| `Vu` | a live show, such as a concert, a comedy show or an exhibition |
| `Podcast` | a podcast |

Choose by yourself when one result is clearly the work: the exact title, and the most popular or the most recent among works of the same title. A recent title the user names is usually the recent work. Ask the user only when two different works match equally, for example a film and the book it adapts. Then give the candidates in one question, with their year.

A live show is usually not in these sources: if nothing matches and the title looks like a show ("Waly Dia à L'Olympia"), it is `Vu` or `Théâtre`. Ask which one, and for a photo.

## The data of a VuLu

- `title`: as the user wrote it, corrected only for case and accents when the source agrees. A French title for a French work.
- `year`: the year of release, of the first season for a series, of first publication for a book. Leave it out for a live show.
- `author`: for a `Livre` or a `BD` only, the author's name: `Louis Riel, Chester Brown`.
- `comment`: only when the user gives one, in their words. Do not write a review for them. Seasons go here: `Seasons 1 and 2`. A place or a person go here when the user names one: `Vu à #Montréal`, `@davduf`.
- `language`: the language of the comment, `fr` or `en`. Without a comment, `en`.
- The stem: `<YYYY-MM-DD>-<name>`, the date the user finished the work (today unless they say otherwise), then the title in lowercase ASCII letters, digits and dashes: `2026-11-28-soylent-green`.

The page shows the caption `Title, Author (year)`. The Mastodon status is:

```
#VuLu #<type> <caption>

[<comment>]
```

## The image

Every VuLu has one image: the poster, the cover or a photo.

- Film or series: the TMDB poster. `tmdb.py search` gives the default poster of each result, `tmdb.py posters movie|tv ID` the others, most voted first. Use the default poster, unless the user asks for another one or its language is not the one of the title: a French title takes a `fr` poster.
- Book or comic: the Open Library cover of `find.py books`. If it has none or it is too small (under 400 pixels wide), the Wikipedia image.
- Game, play or other: the image of `find.py wiki`. When it is `no image`, as for most game covers, get the image of the infobox: `python3 .claude/skills/vulu/find.py image en "Far Cry 5"`.
- Podcast: the `og:image` of the podcast's page, which is also its source.
- Live show, or nothing found: ask the user for a photo, a file or a URL.

Download the image into a new directory of the scratchpad: `curl -sfL <URL> -o <scratchpad>/vulu/<stem>.jpg` (`.png` for a PNG). Only `.jpg`, `.jpeg` and `.png` are accepted.

## The alt text

Look at the image with the Read tool. Write the alt text as one line: the English sentence, ` / `, then its French translation. Name the work, then describe what the image shows, in about 15 to 25 words for each language. Copy the main text of a poster: the title and a tagline, if any.

```
Poster of Jojo Rabbit: a boy in a Hitler Youth uniform, surrounded by the cast, among them a mustached Hitler, on a red background. / Affiche de Jojo Rabbit : un garçon en uniforme des Jeunesses hitlériennes, entouré des acteurs, dont un Hitler moustachu, sur fond rouge.
```

## Procedure

1. Find the type, the work, its year and its image, as above.
2. Write the alt text.
3. Make a dry run. Show its output to the user, with the image path and the source of the work (its TMDB, Open Library or Wikipedia page):
   ```
   uv run python bin/vulu.py add 2026-11-28-soylent-green --dry-run --image <file> \
       --type Film --title "Soylent Green" --year 1973 --language en --alt "<alt text>"
   ```
   Add `--author "<name>"` for a book or a comic, and `--comment "<text>"` for a comment. For a blank line in a comment, use `$'...\n\n...'`.
4. Ask the user to confirm. After a yes, run the same command without `--dry-run`. It writes `content/page/2026-11-28-vulu/<stem>.yml` and copies the image to `content/page/2026-11-28-vulu/<stem>.jpg`.
5. Commit the two files, `Add the VuLu <title>`, then pull with rebase and push.
6. Publish: `uv run bin/publish.sh`. It builds and uploads the blog, then posts the VuLus that are not posted yet, through `bin/vulu.py post`. That command commits and pushes `<stem>.mastodon.json`, which marks the VuLu as posted. Give the user the URL of the post it prints, and https://charlesfleche.net/vulu/.

To change a VuLu that is not posted yet, edit its yml, and run `uv run python bin/vulu.py post --dry-run` to see the statuses. A posted VuLu is not posted again, even when its yml changes: the page shows the new data, Mastodon keeps the old post. Only its alt text can change there: after a change of `alt` in a yml, commit it, run `uv run python bin/vulu.py alt --dry-run`, show its output, and after a yes, `bin/secrets.sh run uv run python bin/vulu.py alt`. Mastodon marks each edited post as edited, and notifies the accounts that boosted it.

## Rules

- Run the scripts that need a secret only through `bin/secrets.sh run`. Never decrypt `secrets.env.age` yourself, and never print the environment of such a command.
- `bin/vulu.py post` refuses any uncommitted file of `content/page/2026-11-28-vulu`, and a `<stem>.mastodon.pending` marker. A marker means a post did not finish: check the user's Mastodon account for the VuLu. If it is posted, write its json by hand. In both cases, delete the marker. Do not delete it without checking.
- Several VuLus at once: add them all, commit, then publish once.
