# Changelog

All notable changes to `kubed-server` are listed here, in the format of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

<!--
  These are the release notes: one short line per entry, saying what someone can now do.
  Only ever edit [Unreleased]. The sections below it shipped with a release and never change.
-->

## [Unreleased]

### Added

- Read a server's host, port and graceful timeout from the `server` section with `ServerSettings`, and wait for uvicorn's stop with `stop_hook` and `Stop`, without MCP.
