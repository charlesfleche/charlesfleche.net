#!/bin/bash

set -euo pipefail

# Usage: publish.sh [--no-vulu] [rsync destination]
#
# Publishes to the production web root by default, then posts to Mastodon the
# VuLus not posted yet (bin/vulu.py post), unless --no-vulu is given. Another
# destination, as for tests, never posts.
usage="Usage: $0 [--no-vulu] [rsync destination]"
post_vulus=true
if [ "${1-}" = --no-vulu ]; then
    post_vulus=false
    shift
fi
if [ $# -gt 1 ]; then
    echo "$usage" >&2
    exit 1
fi
if [ $# -eq 1 ]; then
    post_vulus=false
fi
destination=${1-pi:/srv/www/charlesfleche.net/}
case "$destination" in
    "" | -*)
        echo "Not an rsync destination: '$destination'" >&2
        exit 1
        ;;
esac

# Paths below are relative to the repository root
cd "$(dirname "$0")/.."

# Publishes exactly what the repository builds
uv run bin/mkbuild.py
uv run ninja -C build

# ninja never deletes the outputs of removed build edges (renamed images,
# deleted static files...): prune what the build graph doesn't produce, so
# rsync --delete removes it from the server too. Paths are compared relative
# to build/dist: absolute ones may differ through symlinks.
# Assignments, not <(...): set -e and pipefail stop the script if ninja fails
targets=$(uv run ninja -C build -t targets all | sed -n 's|^.*/build/dist/\(.*\): [a-z_]*$|\1|p' | sort)
files=$(cd build/dist && find . -type f | sed 's|^\./||' | sort)
if [ -z "$targets" ]; then
    echo "No build target in build/dist: not pruning, not publishing" >&2
    exit 1
fi
stale=$(comm -23 <(echo "$files") <(echo "$targets"))
if [ -n "$stale" ]; then
    # A bug here would empty the site: rsync --delete would mirror that
    if [ "$(wc -l <<<"$stale")" -gt "$(( $(wc -l <<<"$files") / 2 ))" ]; then
        echo "More than half of build/dist is stale: not pruning, not publishing" >&2
        exit 1
    fi
    (cd build/dist && xargs --delimiter='\n' rm --verbose -- <<<"$stale")
fi
find build/dist -mindepth 1 -type d -empty -delete

# Forcing ipv4 for now, at the time of writing the ipv6 address
# is not propagated to all DNS yet
rsync \
    -e "ssh -4" \
    --archive \
    --progress \
    --human-readable \
    --delete \
    build/dist/ \
    "$destination"

# The VuLus are posted once the page that shows them is online. Their posts
# are committed and pushed: see bin/vulu.py. The secrets are decrypted only
# when a VuLu waits
if $post_vulus; then
    queue=$(uv run python bin/vulu.py queue)
    if [ -n "$queue" ]; then
        echo "Posting the VuLus:"
        echo "$queue"
        bin/secrets.sh run uv run python bin/vulu.py post
    fi
fi
