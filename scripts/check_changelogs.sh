#!/usr/bin/env bash
# Fail when a module's source changed since the given commit and its CHANGELOG.md didn't.
set -euo pipefail

base=$1
missing=0
for module in $(git diff --name-only "$base...HEAD" -- 'modules/*.py' ':!modules/*/tests/*' | cut -d/ -f2 | sort -u); do
  if git diff --quiet "$base...HEAD" -- "modules/$module/CHANGELOG.md"; then
    echo "::error::modules/$module changed: add a line under [Unreleased] in its CHANGELOG.md, or label the pull request 'no changelog'."
    missing=1
  fi
done
exit "$missing"
