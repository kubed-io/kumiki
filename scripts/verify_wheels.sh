#!/usr/bin/env bash
# Install each wheel in dist/ by itself and import it. The other modules come from dist/ too,
# each held to the version built here: an index may have a higher one under the same name, as
# PyPI has for kubed-mcp, and a module can depend on one that isn't released.
set -euo pipefail

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
for wheel in dist/kubed_*.whl; do
  file=$(basename "$wheel" .whl)
  name=${file%%-*}
  version=${file#*-}
  echo "${name//_/-}==${version%%-*}" >> "$work/constraints.txt"
done

for module in modules/*/; do
  name=$(basename "$module")
  wheel=$(echo dist/kubed_"$name"-*.whl)
  uv venv --quiet "$work/$name"
  uv pip install --quiet --python "$work/$name" --prerelease allow --find-links dist \
    --constraint "$work/constraints.txt" "$wheel"
  "$work/$name/bin/python" -c "import kubed.$name as m; print(m.__name__, m.__version__)"
done
