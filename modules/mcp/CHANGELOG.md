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
- Register backends by URL prefix and read from them with `Connections`, through providers installed beside your code. They are in `kubed.mcp`, and no longer in `kubed.core`.
- Serve them with `app.run("serve")`. Installing `kubed-mcp` is all it takes, and an app that has none of them doesn't serve MCP. With `kubed-http` it is the path `/mcp` of the app's one server, and without that it is standard input. `TRANSPORT`, `--transport` or `transport` in the config file says another, `http` or `stdio`. No other command loads FastMCP for it.
- Answer while other commands run, from `app.run("start")` to `app.run("stop")`, on standard input too. The server there ends when its client leaves, and can't be started again in that process.
- Close `/mcp` with the same `AUTH_TOKEN` as the rest of the app, and need a `Principal` in a tool, a resource or a prompt as in an endpoint. `@requires("editor")` holds for them too. A client sends the token as a header, as in `Client(url, auth=token)`. On standard input nobody is checked.
- Sign in to `/mcp` with your issuer, as to the rest of the app. With `PUBLIC_URL` set, a client that knows the address alone is told where the page is and which scopes to ask for, as in `Client(url, auth="oauth")`.
- Stop while calls are running, over HTTP and on standard input: what has begun is answered, a stream that a client listens on ends, and what takes longer than `server.graceful_timeout`, 15 seconds unless you set it, is cut off. On standard input too, and it is 15 in an app without `kubed-http`.
- Print what you like on standard input's transport. It goes to standard error, and never into the protocol, also what your app prints after it has served.
- Register a middleware of FastMCP's with `@mcp.middleware` on its class, and the server's instructions with `@mcp.instructions` on a function. The container fills in what they need, and the app's own go before a module's.
- Put whatever else FastMCP can do in its own server before it answers, with `@hook("mcp:assembling")`, which is the same for both transports.
- Serve a plugin, a folder of skills, commands and agents, with one line at the top of a file: `mcp.plugin("plugin")` is the folder beside it. A module brings one in the same way, and `remove(McpPlugin, "acme.billing/plugin")` leaves it out. One that the config names goes in by the hook: `it.plugins.add(folder)`.
- Serve what is under a URI scheme of your own with `@mcp.library` on a class that extends `Library`. The container makes it when it is first read, an app's own goes before a module's for the same scheme, and what it raises is answered as an error of a tool is.
- Replace the plugins while the app serves: `plugins: mcp.Plugins` is a need, and the clients that can be reached are told. An app whose first plugin comes later says so with `it.plugins` in the hook.
- Set what a client is given by default with `delivery` in the config file, `DELIVERY_VIA` or `--delivery-via`, in an app on the core too. The name of the app's own headers is `it.delivery.header_prefix` in the hook.
- Give a function from `@mcp.instructions`, and it writes the instructions for each client, by what that asked for.
- Bring them with a module. They count in an app that loaded it, the app's own go before them, and `remove(McpTool, "forecast")` or `move` are as for anything else.
- Use what lives for one request, such as a connection: it is closed when the request ends, also when its client cancels it.
- Raise `NotFound`, `Denied`, `Conflict`, `Invalid` or `Unavailable`, and a client reads its message, and never its detail. Nothing is said of a bug, a wrong setup or what failed while something shared was built, and the log has each once, without what was sent.

### Changed

- The container, the extension points and the config loader come from `kubed-core` and `kubed-config`, which `kubed-mcp` now depends on.
- The store, the bus, the inbox and `Redis` come from `kubed-store`, which `kubed-mcp` now depends on.
- Logging, telemetry and the source links come from `kubed-telemetry`, which `kubed-mcp` now depends on.
- On standard input it is a `Server` of `kubed-server`, which `kubed-mcp` now depends on.
- The routes' records, the OpenAPI document and the probes come from `kubed-http`, which `kubed-mcp` now depends on.
- The code is in folders, one for each job. The public import paths are the same.
- The plugin layer is in several files, one for each job, and `kubed.mcp.plugins` gives the same names. The built-in `file` loader is registered from `kubed.mcp.plugins.loaders`.
- `import kubed.mcp` loads no pydantic: each name is imported on first use.
- `PluginError` and `LibraryError` are foreseen errors of the core too, so an app that can't serve a folder ends with a line that says so.
- `kubed.mcp.content.add_content` has any FastMCP server serve plugin folders and resource libraries, and `QuickMCP` calls it.

Versions up to 0.19 are in
[quick-mcp's changelog](https://github.com/kubed-io/quick-mcp/blob/main/CHANGELOG.md).
