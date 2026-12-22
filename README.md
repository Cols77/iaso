<img width="3840" height="2160" alt="IASO-Agent-Architecture" src="https://github.com/user-attachments/assets/95d993ff-c4b0-4afe-a072-297a100d53b1" />

# IASO

IASO keeps a coding agent's work aligned with what you intend to build, and shows whether the
software stays true to it.

IASO keeps your intent in small Markdown records under `.iaso/` in your repository: your own words, the requirements
and examples they become, and the checks that hold the code to them. It works in the background,
and you can inspect everything it does.

https://github.com/user-attachments/assets/72dcdb47-4542-47cd-a6c4-7774d09fb5f6



## Install

In Claude Code, add this repository as a plugin marketplace and install IASO from it:

```
/plugin marketplace add Cols77/iaso
/plugin install iaso@iaso
```

Then, in a project:

1. Type `/iaso:iaso init` to adopt it. That is the command's full name in Claude Code; where
   the short `/iaso` answers "Unknown command", type `/iaso:iaso` in its place below.
2. Restart the session once, so IASO's background checks start. IASO runs from a private
   copy it sets up on first use (it needs uv, or Python 3.12 or later).
3. Choose about the judge. The judge (JEV) is an outside model that reads what IASO writes
   down from your requests and confirms it or asks you. It needs an API key (OpenRouter or
   TypeSafe) and is off until you say "set up the judge"; until then your requests are not
   checked and what IASO writes down waits for it.

## Use

- `/iaso intent <your idea>` opens the intent loop: IASO asks what it needs to understand your
  idea, writes it down, plans it, builds it and shows you the proof you asked for.
- `/iaso status` shows where things stand: what awaits you, what drifted, what other branches
  are changing.
- `/iaso go` (typed as the whole message) lets a build go ahead when IASO's check of your
  request could not run.

Anything else, in plain words: `/iaso explain <anything>`, `/iaso review`, `/iaso debug`.

## Reference

The command reference is the help text: `iaso --help`, and `iaso <command> --help`.





