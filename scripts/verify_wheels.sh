#!/usr/bin/env bash
# Install each wheel in dist/ by itself and import it. The other modules' wheels are found in
# dist/ too, so a module can depend on one that isn't released.
set -euo pipefail

for module in modules/*/; do
  name=$(basename "$module")
  wheel=$(echo dist/kubed_"$name"-*.whl)
  uv run --isolated --no-project --prerelease allow --find-links dist --with "$wheel" \
    python -c "import kubed.$name as m; print(m.__name__, m.__version__)"
done
