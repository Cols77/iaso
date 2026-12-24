# IASO

[![CI](https://github.com/Cols77/iaso/actions/workflows/ci.yml/badge.svg)](https://github.com/Cols77/iaso/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

IASO keeps a coding agent’s work tied to what you meant to build and shows when code and intent drift apart.

![Intent becomes requirements and tests, and IASO holds merges when the evidence drifts](docs/assets/iaso-flow.svg)

https://github.com/user-attachments/assets/72dcdb47-4542-47cd-a6c4-7774d09fb5f6

## The problem

Requests get buried in chat. Tests can pass while missing what you meant, and later edits can undo an earlier decision.

## The approach

IASO keeps your **intent**, your **understanding** of it, and the **implementation** tied together. It saves your words as requirements and examples, links them to code and tests, and holds a merge when the evidence for affected requirements is missing or stale.

<img width="3840" height="2160" alt="IASO-Agent-Architecture" src="https://github.com/user-attachments/assets/95d993ff-c4b0-4afe-a072-297a100d53b1" />

| Records | What they keep |
| --- | --- |
| Intent and requirement (INT, SR) | Your request, the expected behaviour and its examples |
| Decision, feature and non-conformance (DEC, FEAT, NC) | Choices, related requirements and drift findings |

| Workflow | What it does |
| --- | --- |
| Intent loop and background checks | Clarify what to build, record it and check it against the work |
| Debug | Investigate a failed check and preserve the evidence |
| Land and merge check | Check the affected records and evidence before recording a merge |

## An example

You record that orders strictly above EUR 100 ship free, with tests for EUR 100 and EUR 100.01. If a later edit changes the cutoff, IASO flags the drift for review before landing.

## Quick start

You need Claude Code, git, a repository with pytest tests, and uv or Python 3.12. On Windows, install Git for Windows.

```
/plugin marketplace add Cols77/iaso
/plugin install iaso@iaso
```

In your project, run `/iaso:iaso init`. Restart the session. The optional judge uses an OpenRouter key and stays off until you ask to set up the judge. Then type `/iaso intent <your idea>` to start, `/iaso status` to see where things stand and `/iaso go` to release a held check; `iaso --help` lists the rest. The [getting started guide](docs/getting-started.md) walks through the first intent.

## Supported hosts

Claude Code is the primary host. Codex is supported through hooks. Hermes is experimental, and runtime activation remains unverified. See the [host guide](docs/hosts.md).

## Status

IASO is early alpha. Comparative benchmark results are not yet available.

[How it works](docs/how-it-works.md) · [Documentation](docs/README.md) · [Security and data](SECURITY.md) · [Give feedback](https://github.com/Cols77/iaso/issues)
