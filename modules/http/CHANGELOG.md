# Changelog

All notable changes to `kubed-http` are listed here, in the format of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

<!--
  These are the release notes: one short line per entry, saying what someone can now do.
  Only ever edit [Unreleased]. The sections below it shipped with a release and never change.
-->

## [Unreleased]

### Added

- Register an endpoint with `@get`, `@post`, `@put`, `@patch` or `@delete`, and get FastAPI's own app with all of them from `make_app(container)`. The container fills in what an endpoint needs, a class of your own that nobody registered too.
- Declare routes and build their OpenAPI 3.1 document, and answer `/health` and `/ready` from a server's parts, without MCP.
