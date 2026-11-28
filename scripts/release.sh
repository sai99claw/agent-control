#!/bin/sh
# agent-control's own release (board/config.json devloop.release; D-079: green lands and releases).
# When this runs, main already points at DEVLOOP_RELEASE_SHA and was pushed; projects take A by
# pulling main. The release is recorded by devloop on the landing commit as the trailers
# `Release:` / `Tickets:` (D-104); this script prints that name and makes no tag.
# List releases: git log --grep '^Release:'   or   git log --format='%(trailers:key=Release)'
# Exit 0 released (prints `released <name>`) · 86 the environment (the commit carries no Release:
# trailer). It runs no product check, so it never exits 1. No retry, no rollback.
set -eu
: "${DEVLOOP_RELEASE_SHA:?DEVLOOP_RELEASE_SHA is not set - run by ticket_controller only}"
name=$(git log -1 --format='%(trailers:key=Release,valueonly)' "$DEVLOOP_RELEASE_SHA" | head -n 1)
if [ -z "$name" ]; then
  echo "release: $DEVLOOP_RELEASE_SHA carries no Release: trailer" >&2
  exit 86
fi
echo "released $name"
