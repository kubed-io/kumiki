# Changelog

All notable changes to `kubed-core` are listed here, in the format of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

<!--
  These are the release notes: one short line per entry, saying what someone can now do.
  Only ever edit [Unreleased]. The sections below it shipped with a release and never change.
-->

## [Unreleased]

### Added

- Build what you ask for, and what it needs, with `Container` (singleton, session and transient lifetimes), and load installed plugins with `Group`.
- Register backends by URL prefix and read from them with `Connections`, through providers installed beside your code.
