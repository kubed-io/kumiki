# Changelog

All notable changes to `kubed-devtools` are listed here, in the format of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

<!--
  These are the release notes: one short line per entry, saying what someone can now do.
  Only ever edit [Unreleased]. The sections below it shipped with a release and never change.
-->

## [Unreleased]

### Added

- Get pytest and Ruff with one dependency, `kubed-devtools`, which brings no module into the app that you test. Give your agent the `quickmcp` skill from its MCP server, over stdio or HTTP, with the extra `kubed-devtools[mcp]`.
- Test an app with the fixture `testing`, which pytest finds by itself: `app = testing(App("shop", file="shop.main"), {Router: FakeRouter()}, server={"port": 0})` loads its modules, puts your fakes in and sets its settings. An `async` test has `await app.get(Shop)` and `await app.run_async("check")`, and a plain one `app.get_now(Shop)` and `app.run("check")`. The env vars, the config file and the arguments of whoever runs the tests don't count, and the workers, servers and clients that a test leaves are stopped. It works with pytest-asyncio and with the plugin of anyio on asyncio.
