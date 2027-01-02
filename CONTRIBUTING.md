# Contributing

Thanks for looking. IASO is an early alpha, so small, clear reports and changes help most.

## Set up

```
git clone https://github.com/Cols77/iaso
cd iaso
uv sync --group dev
```

Python 3.12 is fetched by `uv` on first use. Git is required.

## Run the checks

```
uv run pytest -n 2
uv run ruff check src tests scripts
```

Please run only as many test workers as your machine can spare; the full suite is heavy.

## The `.iaso/` folder

IASO is developed with itself. The `.iaso/` folder holds the project's own records: the owner's
intent, the requirements with examples, the decisions, and the evidence that links them to code
and tests. It is a worked example, not something you need to edit by hand. If your change alters
what a requirement means, say so in the issue or pull request and we will update the records
together (`iaso show <ID>` prints a record, `iaso explain <words>` says why something exists).

## Sending a change

- Open an issue first (defect or question template), especially for anything larger than a fix.
- Keep a change small and explain what it is for in plain words.
- Do not commit version files or the built wheel; the landing builds the plugin.
- Security problems: see [SECURITY.md](SECURITY.md); do not open a public issue.

## Running iaso's hooks from your checkout

In a checkout the plugin is loaded from (`claude --plugin-dir plugin`, or a marketplace added from
that folder), the hooks run that checkout's code, and each of its git worktrees its own. With the
plugin installed from elsewhere, name your checkout in the `config.yaml` of iaso's home folder
(`~/.iaso`, or the plugin's data folder):

```yaml
understand:
  iaso_source: ~/code/iaso
```

Without it the hooks run the plugin's packaged copy: files in a folder never make it iaso's own.
