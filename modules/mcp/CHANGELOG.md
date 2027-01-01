# Changelog

All notable changes to `kubed-mcp` are listed here, in the format of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

<!--
  These are the release notes: one short line per entry, saying what someone can now do.
  Only ever edit [Unreleased]. The sections below it shipped with a release and never change.
-->

## [Unreleased]

### Changed

- The container, the extension points and the config loader come from `kubed-core` and `kubed-config`, which `kubed-mcp` now depends on.
- The store, the bus, the inbox and `Redis` come from `kubed-store`, which `kubed-mcp` now depends on.
- Logging, telemetry and the source links come from `kubed-telemetry`, which `kubed-mcp` now depends on.
- The `server` section and the record of a stop come from `kubed-server`, which `kubed-mcp` now depends on.
- The routes' records, the OpenAPI document and the probes come from `kubed-http`, which `kubed-mcp` now depends on.
- The code is in folders, one for each job. The public import paths are the same.
- The plugin layer is in several files, one for each job, and `kubed.mcp.plugins` gives the same names. The built-in `file` loader is registered from `kubed.mcp.plugins.loaders`.
- `import kubed.mcp` loads no pydantic: each name is imported on first use.
- `kubed.mcp.content.add_content` has any FastMCP server serve plugin folders and resource libraries, and `QuickMCP` calls it.

Versions up to 0.19 are in
[quick-mcp's changelog](https://github.com/kubed-io/quick-mcp/blob/main/CHANGELOG.md).
