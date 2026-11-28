# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A static site generator for charlesfleche.net (a personal blog), built from scratch as a small Python + Ninja pipeline. There is no framework — `bin/mkbuild.py` is a Python script that *generates* a `build.ninja`, and `ninja` then does the actual work of converting Markdown to HTML, resizing images, and copying static assets.

## Commands

```sh
# Regenerate build/build.ninja from content/ and templates/, then build the site
uv run python bin/mkbuild.py && uv run ninja -C build

# Serve the built site locally
bin/serve.sh          # python -m http.server -d build/dist, http://localhost:8000

# Publish: rebuild, prune build/dist of files the graph no longer produces,
# then rsync --delete it to the production host over ssh, forcing IPv4, then
# post to Mastodon the VuLus not posted yet (bin/vulu.py post)
uv run bin/publish.sh
uv run bin/publish.sh --no-vulu       # without posting the VuLus
uv run bin/publish.sh /tmp/site/      # any other rsync destination, e.g. for tests: posts no VuLu

# VuLus: list those not posted yet, or add one (see the vulu skill)
uv run python bin/vulu.py queue
uv run python bin/vulu.py add <YYYY-MM-DD>-<name> --image FILE --type Film --title ... --language en --alt ... [--dry-run]

# Scaffold a new content file
uv run python bin/newcontent.py "My Post Title"                       # content/article/<date>-<slug>/en.md
uv run python bin/newcontent.py "My Post" --category til --lang fr    # content/til/<date>-<slug>/fr.md
uv run python bin/newcontent.py "My Post" --draft                     # content/draft/<date>-<slug>/en.md
```

`mkbuild.py` must be re-run (not just `ninja`) whenever content files are added/removed/renamed, or a Markdown file is edited, since it's what discovers `content/*/*/*.md`, converts the Markdown and regenerates the ninja graph. Running `ninja -C build` alone only re-executes existing build edges. Page edges list `render_html.py` and every theme template as implicit dependencies, and the combine edge lists `global.yml` and its script, so ninja alone picks up changes to those. `build.ninja` itself is a `generator` edge depending on `mkbuild.py`, `vulu.py`, the stylesheets and their directory, the directory of every `[[gallery]]` and `[[vulu]]` marker (directories whose mtime changes when a file is added, removed or renamed), and every VuLu yml: when one changes, ninja reruns `mkbuild.py` before building. ninja never deletes outputs of removed edges: `build/dist` can hold stale files, which `publish.sh` prunes (files not listed by `ninja -t targets all`, compared relative to `build/dist`; it aborts rather than prune more than half the site).

Dependencies, `ninja` included, are in `requirements.txt` (installed in `.venv`): there is no system ninja, so run the build through `uv run` (or with `.venv/bin` on `$PATH`), whose commands call `python` and the venv's `ninja`. Only `magick` (ImageMagick) must be available on `$PATH` as a system binary.

There is no test suite, linter config, or CI in this repo.

## Content model

Content lives at `content/<category>/[<date>-]<slug>/<lang>.md`, matched by this regex in `bin/mkbuild.py`:

```
.*?/(?P<category>\w+)/((?P<date>\d{4}-\d{2}-\d{2})-)?(?P<slug>[a-z0-9-]+)/(?P<lang>fr|en).md$
```

- **category**: `article`, `til`, `page`, or `draft` (drafts live under `content/draft/<date>-<slug>/` and get titled `DRAFT: ...`; they're still built and published, with `<meta name="robots" content="noindex">` and left out of the sitemap; a deeper `content/draft/<category>/<slug>/` is *not* matched by the `*/*/*.md` glob, and is never built).
- **date** is optional in the folder name; pages like `content/page/index` and `content/page/feed` have none and default to `2009-10-14`.
- **lang** must be `fr` or `en` — this is a per-file suffix, not a directory split; a post can exist in one or both languages as siblings (`en.md`, `fr.md`) in the same slug folder.
- Each `.md` file has a YAML-ish header parsed via the Python-Markdown `meta` extension (`Title:`, `Description:`, `Tags:`, `Template:`, `Path:`, `Robots:`, `og_image:`, one value per line), followed by the Markdown body. `Robots: noindex` keeps a page out of search engines and the sitemap (used by the 404 page).
- `category: page` is written to `/<slug>.html`; everything else to `/<slug>/index.html` — unless the meta header overrides with an explicit `Path:` (used by `content/page/feed` → `/feeds/all.atom.xml`, `content/page/sitemap` → `/sitemap.xml`, `content/page/404` → `/404.html`, `content/page/webmanifest` → `/site.webmanifest`, `content/page/til` → `/til/index.html`). That file path is `fs_path`; `path`, the URL used in links, is `fs_path` without a trailing `index.html` (`/velo-gaspesie/`, `/til/`, `/`), so links never hit the server's trailing-slash redirect. Feed entry IDs (`article_id`) are built from `path` without its trailing slash and must stay stable, or feed readers show old entries as new.
- Sibling files next to `<lang>.md` (images, `src/`, `code/`) are the article's own asset directory; images referenced from Markdown are located relative to the `.md` file, but emitted as root-relative URLs (`/<slug>/...`) so the HTML also works when aggregated in `/til/` and the feed.

Site-wide config (nav links, `<head>` entries, author/site metadata such as `site_title`, the blog's name, default template) lives in `global.yml` and is merged into every article's data by `bin/combine_all_articles_data.py`.

## Build pipeline (how a `.md` becomes a page)

1. **`bin/mkbuild.py`** walks `content/*/*/*.md`. For each file it:
   - Runs Python-Markdown over it with `codehilite`, `fenced_code`, `meta`, and a custom `MdExtension` (see below), whose `HeadingProcessor` shifts headings (with `baselevel=2`: Markdown `#` headings become `<h2>`, the page title being the only `<h1>`; a heading deeper than `<h6>` fails the build), producing an HTML fragment written to `build/<slug>/<lang>.html`. TILs are converted a second time into `build/<slug>/<lang>.nested.html` (`nested_content_path`), with headings starting at `<h3>`, for their aggregation in `/til/`.
   - Writes the parsed metadata + path info as `build/<slug>/<lang>.json`.
   - Emits a per-article `build/<slug>/build.ninja` (from `templates/ninja/article-build.ninja.j2`) with ninja rules for rendering the final page and processing any images/videos found in the content.
   - Also emits `build/static.ninja` to hardlink/copy everything under `templates/theme/static/` into `build/dist/` as-is (favicon, robots.txt, etc.), except stylesheets: `templates/theme/static/css/*.css` are concatenated, in the order of their names (which start with a number, `01-style.css`: the cascade order), into `css/site.<hash>.css`, the hash being the first 8 hex digits of the SHA-256 of the concatenation. Its URL goes to `build/stylesheets.json`, which the combine step passes to the templates as `stylesheets`. The server caches it forever: a changed stylesheet must change URL.
   - Finally emits the root `build/build.ninja` (from `templates/ninja/main-build.ninja.j2`), which `subninja`s every per-article file and adds one edge that combines *all* article JSON + `global.yml` into `build/all_articles_data.json`.
2. **`ninja -C build`** executes that graph:
   - `combine_all_articles_data` (→ `bin/combine_all_articles_data.py`) merges every article's JSON with `global.yml`, computes `url`/`article_id`/`<head>` tags (description, canonical, OpenGraph, robots)/`indexed`/RSS ordering, injects the Home/Mnémographe/#TIL/Rss nav items, gives each article and TIL its `previous`/`next` (path and title of its neighbours in `by_date`, articles and TILs together; the homepage at both ends; rendered by `article.html.j2` as `nav.adjacent`), and writes the single `build/all_articles_data.json` that every page render reads from.
   - `render_html` (→ `bin/render_html.py`) looks up one article's data by slug inside `all_articles_data.json` and renders it with its declared Jinja `Template` (from `templates/theme/templates/`), with the *entire* `all_articles_data.json` also passed in as `articles` — this is how `index.html.j2` and `til.html.j2` list/aggregate other articles, and how `feed.atom.j2` and `sitemap.xml.j2` build the Atom feed and the sitemap. Templates are autoescaped; `read_text` returns the Markdown fragments as `Markup`, unescaped.
   - `convert_img` shells out to ImageMagick (`magick ... -auto-orient -resize '<geometry>>'`) to produce `.avif`/`.webp`/`.jpeg` variants at fixed widths (`_CONVERT_WIDTHS`: 480/720/960 by default, 160/240/320 in galleries), never upscaling: widths above the image's own are skipped, the largest always exists. EXIF metadata is deliberately kept.
   - `ln` hardlinks (falls back to copy) static files/videos into `build/dist/` unmodified.

Everything lands under `build/dist/`, which is the document root served by `bin/serve.sh` and synced by `bin/publish.sh`.

### The `GalleryProcessor` Markdown preprocessor

A line holding only `[[gallery]]` is replaced, before parsing, by a bullet list of every `*.jpg`/`*.jpeg` of the `.md` file's directory, sorted by name (dates), with empty alts. `[[gallery reverse]]` sorts them the other way, most recent first (as in `content/page/2022-01-01-mnemographe`): `MediaProcessor` then makes it a gallery, described by the XMP sidecars. A marker in a directory without images fails the build.

### The `VuluProcessor` Markdown preprocessor

A line holding only `[[vulu]]` (in `content/page/2026-11-28-vulu/fr.md`, a French page) is replaced by the VuLus of the `.md` file's directory, loaded by `bin/vulu.py`'s `load_entries`: a `#` heading per year, most recent first, then a `##` heading per type (in the order of `vulu.TYPES`, which names them), then a bullet list of their images, most recent first. A VuLu is `<YYYY-MM-DD>-<name>.yml` (`type`, `title`, `language`, optionally `year`, `author`, `comment`, `alt`) and its `.jpg`/`.jpeg`/`.png`; `<stem>.mastodon.json` marks it as posted. Any other file in the directory, an unknown key or a wrong type fails the build. The alt and caption (`Title, Author (year)`) go to `MediaProcessor` through `md.media_descriptions`, by image name, never through Markdown, which does not escape them.

### The `MediaProcessor` Markdown extension

`bin/mkbuild.py` registers a custom `Treeprocessor` that runs after Markdown's image processor:
- Any `<ul>` whose every item is a lone `<img>` (also wrapped in `<p>`, in loose lists) becomes a `<section class="gallery">` (i.e. write a Markdown bullet list of images to get a gallery, with smaller variants: see `_CONVERT_WIDTHS`). A gallery image with a title (Markdown title, or `md.media_descriptions`) becomes a `<figure>`, its title a `<figcaption>`.
- An `.svg` `<img>` is served as is, in an `<a href="original">`, with no raster variants: its `width`/`height` come from its `viewBox` (an SVG without one fails the build).
- Every other `<img>` becomes an `<a href="original"><picture>` with AVIF/WebP/JPEG `<source>`s, each a `srcset` of widths with `sizes` (`_DISPLAY_SIZES`, to keep in sync with the layout of `03-main.css`), and every `<video>`-typed `src` becomes a native `<video controls preload="metadata">`. The inner `<img>` gets `width`/`height` (read with Pillow, scaled like ImageMagick does), `decoding="async"`, and `loading="lazy"` except for the page's first media (first three when in a gallery: its first row). Its `alt` is the Markdown alt, unless empty or the `alt text` placeholder: then the image's XMP sidecar `dc:description` (x-default first; a malformed sidecar fails the build), then the Markdown title. Without any, the wrapping `<a>` gets an `aria-label` ("Full size image <file>", in the page's language). Videos get the description as `aria-label`.
- This is also where the ninja build edges for image/video conversion get collected (`self.srcs`), later written into that article's `article-build.ninja.j2`.

## Templates

- `templates/theme/templates/*.j2` — page templates (`base.html.j2` is the shared shell with nav/head/footer; `article.html.j2`, `index.html.j2`, `til.html.j2`, `404.html.j2` extend it; `feed.atom.j2` and `sitemap.xml.j2` are standalone XML, `site.webmanifest.j2` JSON). Selected per-article via the `Template:` meta field or `global.yml`'s default (`article.html.j2`).
- `templates/theme/static/` — copied verbatim to `build/dist/` (icons, `robots.txt`, etc.), stylesheets concatenated into one hashed file.
- `templates/ninja/*.ninja.j2` — the ninja-file generators described above.
- `templates/content/content.md.j2` — the skeleton `bin/newcontent.py` fills in for new posts.

## VuLu

`bin/vulu.py` owns the VuLu format (see `[[vulu]]` above) and posts them to Mastodon: `add` writes a VuLu without committing, `queue` lists the unposted ones (no git, no token), `post [--dry-run]` posts every unposted one, oldest first, and `alt [--dry-run]` edits the posted ones whose yml `alt` differs from the image description of their json (the text is resent from `/source`, unchanged). `post` refuses uncommitted files of `content/page/2026-11-28-vulu` and leftover `<stem>.mastodon.pending` markers, fetches and pulls (rebase) if behind, posts with an `Idempotency-Key` of `vulu-<stem>`, commits each json and pushes, under a `flock` on `vulu.lock` in the git directory. Its token is `POSTER_MASTODON_API_TOKEN`, through `bin/secrets.sh run`, kept out of git's environment. `publish.sh` runs it after the rsync when the queue is not empty, only for the production destination and without `--no-vulu`; `mnemographe.py`'s ingest and autotag publish with `--no-vulu`. The `vulu` skill (`.claude/skills/vulu/`) turns a title into a VuLu: `tmdb.py` (films, series), `find.py` (Open Library, Wikipedia) find the type, year and image.

## Secrets

The secrets of the scripts (Mastodon, Instagram, TMDB) are in `secrets.env.age`, committed: one `KEY=value` per line, encrypted with [age](https://age-encryption.org) to the ssh public keys of `secrets.recipients` (ws's `~/.ssh/id_ed25519`, and pi's `~/.ssh/charlesfleche.net-secrets`, made by the mnemographe role of the `si` repository). `bin/secrets.sh edit` decrypts them in git's editor, in `/dev/shm`, and encrypts them again; `bin/secrets.sh rekey` encrypts them again after a change of `secrets.recipients` (a removed key can still decrypt the old versions in git: change the secrets themselves too); `bin/secrets.sh run COMMAND...` runs COMMAND with the secrets in its environment only, and their names in `CHARLESFLECHE_SECRETS` (`mnemographe.py` keeps both out of its child processes). The private key is `~/.ssh/id_ed25519`, or `CHARLESFLECHE_SECRETS_IDENTITY`. Never decrypt the file to read it, nor print the environment of a command run through it.

## Other scripts

- `bin/mnemographe.py` — the mnémographe pipeline, configured in `mnemographe.yml` (gallery, networks); not part of the site build. Single file with a uv script header, its dependencies locked in `bin/mnemographe.py.lock` (update with `uv lock --script bin/mnemographe.py --upgrade`). Subcommands: `ingest INBOX --mirror DIR` (checks every inbox file, then renames with exiftool after its EXIF date, moves into `content/page/2022-01-01-mnemographe`, commits, pushes, runs `publish.sh`, mirrors the gallery to DIR with `rsync --delete`, notifies through `ntfy-publish`), `watch INBOX --mirror DIR` (a Syncthing REST API listener that runs `ingest`), `tag --mirror DIR` (edits every photo's tags and alt text in git's editor), `autotag --mirror DIR` (Claude, headless, tags the photos missing tags or an alt text, with `.claude/skills/mnemographe-tag/SKILL.md` as system prompt and only the Read tool, in a directory holding the contact sheets alone; it fills only the missing fields, commits, pushes, mirrors, publishes and notifies; `ingest --autotag-unit UNIT` starts it as a systemd user unit), `post NETWORK [--dry-run]` (posts the oldest tagged photo not on NETWORK yet) and `queue NETWORK`. Tags and alt text live in per-image XMP sidecars (`<stem>.xmp`, `dc:subject`/`dc:description`); the API responses of a post are `<stem>.<network>.json`, which marks it as posted. `ingest`, `tag`, `autotag` and a real `post` refuse any uncommitted file of the gallery, then `git pull --rebase` and `git push`; after their own commit they pull (rebase) and push again. They hold a `flock` on `mnemographe.lock` in the git directory: `ingest` and `post` for their whole run, `tag` before and after its editor but not while it is open: on save, it pulls, keeps only the lines edited since it showed them, and refuses to write anything if one of their photos changed meanwhile. `queue` and `post --dry-run` run no git. `post` writes `<stem>.<network>.pending` right before the call that makes a post public and removes it once the json is written: a leftover marker stops that network until checked by hand. Secrets come from the environment only, set by `bin/secrets.sh run` (pi's timers run `post` through it), and are kept out of child processes: Mastodon's access token from `POSTER_MASTODON_API_TOKEN`, Instagram's password from `POSTER_INSTAGRAM_PASSWORD` (and the TOTP seed of two-factor authentication from `POSTER_INSTAGRAM_TOTP_SEED`, if set). Instagram posts through instagrapi, its private API: it uploads the file, with the alt text as `custom_accessibility_caption`, and keeps its login session in `instagram-session.json` at the repository root (ignored by git, mode 0600).
