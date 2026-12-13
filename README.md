# IASO

[![CI](https://github.com/Cols77/iaso/actions/workflows/ci.yml/badge.svg)](https://github.com/Cols77/iaso/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

IASO keeps a coding agent's work tied to what you meant to build, and tells you when the code
and your intent drift apart.

https://github.com/user-attachments/assets/72dcdb47-4542-47cd-a6c4-7774d09fb5f6

*A short demo of IASO working with Claude Code.*

## The problem

A coding agent can change a lot of code in one session. What you asked for lives in a chat that
scrolls away, the tests may only check what the agent chose to check, and a later change can
quietly undo an earlier decision. The more autonomously agents work, the less of that you can
review line by line, and the more you need a record of what you meant and a way to see whether
the code still matches it.

## The approach

IASO keeps three things aligned: your **intent** (what you want), your **understanding** (what
you have confirmed it means), and the **implementation** (code and tests). It writes your intent
down as small Markdown records under `.iaso/` in your repository: your own words, the
requirements and worked examples they become, and the tests that check them. Each requirement
is pinned by content to the code and tests it concerns. When that code or a test changes, the
evidence that it still holds is marked stale, and a merge that would leave a confirmed
requirement unchecked is held and put to you as one question. You stay the one who decides what
the project means.

![Intent becomes requirements with examples, pinned to code and tests; drift is held at merge and asked to the owner](docs/assets/iaso-flow.svg)

### How it differs from other tools

Spec-driven tools start from a specification you write up front and hand to the agent.
Orchestration frameworks drive an agent through planned phases. IASO does neither: it does not
run your agent through steps. It grounds the agent you already use, adding the records to its
context each turn and checking afterwards what changed against them. The records are plain
files you can read, edit and review in git.

## What it does

- **Records pinned to code and tests.** Requirements, examples and decisions are linked to the
  files they concern; a link goes stale when that content changes, and a merge that touches
  confirmed requirements with stale evidence is held.
- **Per-turn hooks.** At the start and end of each agent turn IASO adds relevant records to the
  context and notes what changed.
- **The intent loop.** `/iaso intent <idea>` asks you what it needs to understand the idea,
  writes it down, plans it, and shows the proof you asked for.
- **The judge.** An outside model reads what IASO wrote down from your requests and confirms it
  or asks you.
- **Explain, impact, status.** `iaso explain`, `iaso impact` and `iaso status` answer why
  something exists, what a change touches, and where things stand.

## An example

You record the requirement "orders over EUR 100 ship free", with the examples "EUR 100.01 ships
free" and "EUR 100.00 pays shipping", and a test for each. Weeks later an agent refactors the
price code and moves the threshold to EUR 90. The code the requirement is pinned to has changed,
the evidence is stale, and IASO holds the merge and asks you one question: is the new threshold
intended? If yes, the requirement and tests change first; if not, the change is fixed.

## Quick start

You need [Claude Code](https://claude.com/claude-code), git, a repository with a pytest suite,
and uv or Python 3.12 or later (IASO runs from a private copy it sets up on first use, and uv
downloads Python 3.12 if needed). On Windows, install Git for Windows.

1. In Claude Code:

   ```
   /plugin marketplace add Cols77/iaso
   /plugin install iaso@iaso
   ```

2. In your project, type `/iaso:iaso init`. `/iaso:iaso` is the command's full name; where the
   short `/iaso` is not recognised, use the full name. The rest of this page writes `/iaso`.
3. Restart the session once so IASO's background checks start.
4. Optional, for the judge: set `OPENROUTER_API_KEY` in your environment, then say "set up the
   judge" (or run `iaso judge setup`). Without a key the judge is off: IASO sends no request,
   and what it writes down waits for confirmation.
5. Try `/iaso intent <your idea>`, then `/iaso status` and `/iaso explain <anything>`. When IASO holds an edit for a question
   you have not answered and you want the work to go on anyway, type `/iaso go` on its own.

From a terminal, run `iaso --help` and `iaso <command> --help`. The step-by-step guide is
[docs/getting-started.md](docs/getting-started.md).

## Supported hosts

| Host | Maturity |
| --- | --- |
| Claude Code | Primary host; the plugin is built and tested for it. |
| Codex | Supported through its hooks. |
| Hermes | Experimental; whether it activates at runtime is unverified. |

Details are in [docs/hosts.md](docs/hosts.md).

## Status

IASO is early alpha and is developed with itself: this repository's own `.iaso/` folder holds
its records. Comparative benchmarks against working without IASO are under way and not yet
published, so this page makes no claim about their results. Expect rough edges and changes.

## Data and cost

IASO sends no telemetry. Judge requests go to OpenRouter only if you configure a key; the
evaluator and the background fixer run your local `claude` CLI under your own login, so they use
your Claude usage. [SECURITY.md](SECURITY.md) lists everything that leaves your machine.

## Learn more and give feedback

Documentation is indexed in [docs/README.md](docs/README.md). Questions, defects and ideas are
welcome as [GitHub issues](https://github.com/Cols77/iaso/issues).
