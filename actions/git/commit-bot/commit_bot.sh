#!/usr/bin/env bash
set -euo pipefail

git config user.name "$AUTHOR_NAME"
git config user.email "$AUTHOR_EMAIL"
git add -A
git diff --staged --quiet || git commit -m "${COMMIT_MESSAGE:-chore: automated changes [skip ci]}"
git push -u origin HEAD
