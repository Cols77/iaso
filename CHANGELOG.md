# Changelog

IASO has no tagged releases yet. The version in `pyproject.toml` is `0.1.NNNN`, where `NNNN` is a
build number that goes up with each landing on main; it is not a semantic version.

## [Unreleased]

Notable changes so far, in plain words. Nothing here is a release.

- The plugin passes Claude Code's strict validation: its scripts live in `plugin/scripts/` and it ships an icon.
- Turn-end upkeep is cheaper: a background worker starts only when something is waiting.
- Windows and macOS test failures fixed at their causes in the test helpers and the code.
- A rewritten README, a getting-started guide, a small example project and a docs index with status labels.
- Contributing guide, issue templates, a social preview image and stricter ignore rules for secrets.
- CI on Linux, Windows and macOS; measured hook latency.

## [0.2.0] - planned

Planned, not released: the owner creates the tag.

- Plugin no longer depends on the diagram mod.
- SECURITY.md, CONTRIBUTING.md and issue templates.
- Slimmer test-run records; CI on Linux, Windows and macOS; measured hook latency.
