#!/usr/bin/env bash
# The installer is pinned by the commit of the v1.7.12 tag: a tag can be moved, a SHA cannot.
set -euo pipefail

bash <(curl -fsSL https://raw.githubusercontent.com/rhysd/actionlint/914e7df21a07ef503a81201c76d2b11c789d3fca/scripts/download-actionlint.bash) "$ACTIONLINT_VERSION"
./actionlint -color
