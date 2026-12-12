#!/usr/bin/env bash
set -euo pipefail

# Only the baselines folder is staged: anything else the test run left in the tree is never committed.
git config user.name "$AUTHOR_NAME"
git config user.email "$AUTHOR_EMAIL"
git add -- "$BASELINES"
if git diff --staged --quiet; then
  changed=false
else
  git commit -m "$COMMIT_MESSAGE"
  git push origin HEAD
  changed=true
fi
{
  echo "changed=$changed"
  echo "sha=$(git rev-parse HEAD)"
} >> "$GITHUB_OUTPUT"
