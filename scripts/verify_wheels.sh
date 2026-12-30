#!/usr/bin/env bash
# Install each wheel in dist/ by itself and import it. The other modules come from dist/ too,
# each held to the version built here: an index may have a higher one under the same name, as
# PyPI has for kubed-mcp, and a module can depend on one that isn't released.
set -euo pipefail

constraints=$(mktemp)
trap 'rm -f "$constraints"' EXIT
for wheel in dist/kubed_*.whl; do
  file=$(basename "$wheel" .whl)
  name=${file%%-*}
  version=${file#*-}
  echo "${name//_/-}==${version%%-*}" >> "$constraints"
done

for module in modules/*/; do
  name=$(basename "$module")
  wheel=$(echo dist/kubed_"$name"-*.whl)
  uv run --isolated --no-project --prerelease allow --find-links dist \
    --constraints "$constraints" --with "$wheel" \
    python -c "import kubed.$name as m; print(m.__name__, m.__version__)"
done
