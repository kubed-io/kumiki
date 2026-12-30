# Changelog

All notable changes to `kubed-telemetry` are listed here, in the format of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

<!--
  These are the release notes: one short line per entry, saying what someone can now do.
  Only ever edit [Unreleased]. The sections below it shipped with a release and never change.
-->

## [Unreleased]

### Added

- Set up one log format and level for a process from the `logging` section, and send profiles to Pyroscope or traces and metrics over OpenTelemetry from the `telemetry` section, without MCP.
