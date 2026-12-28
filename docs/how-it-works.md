Status: current. How IASO records intent and checks it against the work.

# How IASO works

IASO keeps three things aligned: your **intent** (what you want), your **understanding** (what
you have confirmed it means), and the **implementation** (code and tests). It writes your intent
down as small Markdown records under `.iaso/` in your repository: your own words, the
requirements and worked examples they become, and the tests that check them. Each requirement
is pinned by content to the code and tests it concerns. When that code or a test changes, the
evidence that it still holds is marked stale, and a merge that would leave a confirmed
requirement unchecked is held and put to you as one question. You stay the one who decides what
the project means.

![Intent becomes requirements with examples, pinned to code and tests; drift is held at merge and asked to the owner](assets/iaso-flow.svg)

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
- **The idea ledger.** Ideas for later live in one list on your machine, seen by every session.
  You add one with `/iaso idea <words>`; agents add theirs, marked as such, and so do the parts
  a loop puts off. Each has a priority with its reason, and yours wins. At each landing the list
  is cleaned: built, repeated and long untouched ideas close with a reason and can come back;
  yours are only asked about. Ask what is next and the first one is proposed; a new session opens
  on it only on your yes. `/iaso overview` shows it beside the work in progress, the landings, the
  questions waiting for you and the open faults.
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

## Where to go next

Read the [getting started guide](getting-started.md) for the first run, the [host guide](hosts.md) for supported integrations, or the [security policy](../SECURITY.md) for what leaves your machine.
