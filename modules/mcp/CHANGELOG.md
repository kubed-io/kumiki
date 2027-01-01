# Changelog

All notable changes to `kubed-mcp` are listed here, in the format of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

<!--
  These are the release notes: one short line per entry, saying what someone can now do.
  Only ever edit [Unreleased]. The sections below it shipped with a release and never change.
-->

## [Unreleased]

### Added

- Register a tool, a resource or a prompt with `@mcp.tool`, `@mcp.resource("forecast://{region}")` or `@mcp.prompt`, by `from kubed import mcp`, and put them in any FastMCP server with `mcp.put_in(container, server)`. The container of `kubed-core` fills in what one needs, which is no part of its schema, and one function can be an endpoint of `kubed-http` too.
- Put `@mcp.tool`, `@mcp.resource` or `@mcp.prompt` on a method of a class that is in the container, as with `@service`. It can have `@command` and `@api.get` too, and `self` is no part of the schema.
- Bring them with a plugin. They count in an app that loaded it, the app's own go before them, and `remove(McpTool, "forecast")` or `move` are as for anything else.
- Use what lives for one request, such as a connection: it is closed when the request ends, also when its client cancels it.
- Raise `NotFound`, `Denied`, `Conflict`, `Invalid` or `Unavailable`, and a client reads its message, and never its detail. Nothing is said of a bug, a wrong setup or what failed while something shared was built, and the log has each once, without what was sent.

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
