Status: current: the step-by-step first use with Claude Code.

# Getting started with IASO on Claude Code

This guide takes you from nothing to a first intent, step by step. It tells you up front what
each step needs and what it may cost. IASO is early alpha; expect rough edges.

## Before you start

- **Claude Code**, installed and logged in.
- **git**, and a repository to work in. On Windows, install Git for Windows.
- **A pytest suite** in that repository (IASO pins requirements to tests).
- **Python 3.12**: you do not install it yourself. IASO runs from a private copy it sets up on
  first use, and uv downloads Python 3.12 if needed.

No repository to spare? Try the copy-and-play project in
[examples/free-shipping](../examples/free-shipping/README.md) first.

Set a Git author name and email in the repository if you haven't already. IASO uses
this identity to commit its initial setup. Use your own name and email in these commands:

```sh
git config --local user.name "Your Name"
git config --local user.email "you@example.com"
```

### If you use Codex

Install the Codex integration with `iaso hosts install codex` and trust the IASO hooks when
Codex prompts you. See the [host guide](hosts.md)
for the hook and status details.

During capture, IASO reserves record IDs in Git. The default Codex sandbox protects Git
metadata, so the capture command can need an explicit approval. Review the proposed capture
document and approve that command only if it matches your request. If your session cannot
offer a command approval, run the reviewed `iaso capture` command from your terminal in the
same repository, then continue in Codex with its normal sandbox.

## 1. Install

In Claude Code:

```
/plugin marketplace add Cols77/iaso
/plugin install iaso@iaso
```

Restart the session once so IASO's background checks start.

## 2. First run and initialise

In your project, type `/iaso init`. If `/iaso` is not recognised, use the full name
`/iaso:iaso init`; the rest of this guide writes `/iaso`. This creates a `.iaso/` folder of plain
Markdown records in your repository. You can read, edit and review them in git.

## 3. Express an intent

Type `/iaso intent <your idea>`, for example `/iaso intent orders over EUR 100 ship free`.

## 4. Answer a clarifying question

IASO asks what it needs to understand the idea: edge cases, what "free" should mean at exactly
EUR 100, what proof you want. Answer in plain words. This is the main thing a human is asked to
do; later, a human is also asked one question when a change would leave a confirmed requirement
unchecked.

## 5. Let the agent build

The agent writes the change and its tests. IASO does not drive it through steps: it adds the
relevant records to the agent's context each turn and checks afterwards what changed.

## 6. See evidence and status

- `/iaso status` shows where things stand.
- `/iaso explain <words>` says why something exists and what it is pinned to.

From a terminal, run `iaso --help` and `iaso <command> --help`.

## What needs a credential

- **The judge**: an outside model that reads what IASO wrote down from your requests and
  confirms it or asks you. It needs an OpenRouter key: set `OPENROUTER_API_KEY` in your
  environment, then say "set up the judge" (or run `iaso judge setup`).
- **Without a key** the judge is off: IASO sends no request, and what it writes down waits for
  your confirmation. Records, hooks, status and explain all work.

## What the independent evaluator can reach

The evaluator that checks a proof works closed off: it sees the project and its own workspace, not
your home folder, and it reaches only its models, not the rest of the internet. That needs Linux
with `bubblewrap` (`apt install bubblewrap`), and Claude Code or Codex. On a Mac, on Windows and on
Hermes it cannot be closed off yet, so it does not run. The agent then writes a short check that
you run with one command, and your yes lets the merge go. On Claude Code it borrows the sign-in
you already have.

Two places block `bubblewrap` until you allow it:

- **Ubuntu 23.10 and later** may refuse it. Save this as `/etc/apparmor.d/bwrap`, then run
  `sudo apparmor_parser -r /etc/apparmor.d/bwrap`:

  ```
  abi <abi/4.0>,
  include <tunables/global>
  profile bwrap /usr/bin/bwrap flags=(unconfined) {
    userns,
  }
  ```

- **A Docker container** needs three options, and not `--privileged`. On the machine, save the
  profile above as `/etc/apparmor.d/iaso-box` with `profile iaso-box flags=(unconfined) {` as its
  third line, load it the same way, and make Docker's own filter allow what `bubblewrap` needs (this
  uses `jq`):

  ```sh
  curl -fsS https://raw.githubusercontent.com/moby/profiles/main/seccomp/default.json | jq '.syscalls += [{
    names: ["clone", "clone3", "unshare", "setns", "mount", "umount2", "pivot_root", "sethostname"],
    action: "SCMP_ACT_ALLOW"}]' > iaso-seccomp.json
  docker run --security-opt apparmor=iaso-box --security-opt seccomp=iaso-seccomp.json \
    --security-opt systempaths=unconfined ...
  ```

IASO changes none of this by itself: it needs administrator rights.

It does see every file of the project folder, also those git ignores, such as an `.env` file: a
proof may need them. Keep a secret the evaluator must not read outside the project.

## What costs money

- Your own Claude usage: the agent, and the evaluator and background fixer, which run your local
  `claude` CLI under your own login.
- OpenRouter calls made by the judge, only if you configured a key.
- IASO itself sends no telemetry. [SECURITY.md](../SECURITY.md) lists everything that leaves your
  machine.

## Remove it

Run `/plugin uninstall iaso@iaso` in Claude Code. To drop the records too, delete the `.iaso/`
folder from your repository. If you installed IASO's git hooks (the merge check), also remove the
hooks it added under `.git/hooks` (pre-push, post-merge, pre-merge-commit, commit-msg) and its lines in
`.gitattributes`.
