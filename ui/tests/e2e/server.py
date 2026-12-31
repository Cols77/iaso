"""Real Iaso room on a throwaway project for the Playwright suite.

Never the owner's records: everything lives in a fresh temporary directory.
"""

import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

# Like tests/conftest.py, this test process drops the agent marker the host set for its
# shell; the shell variable itself stays, and iaso ui keeps refusing under it.
os.environ.pop("IASO_AGENT_SESSION", None)
# SR-715: the owner's recipes and this machine's levels, in a home of the suite's own
os.environ["HOME"] = os.environ["USERPROFILE"] = tempfile.mkdtemp(prefix="iaso-e2e-home-")
from iaso import concepts, study  # noqa: E402
from iaso.browser.server import make_server  # noqa: E402
from iaso.browser.service import BrowserService  # noqa: E402
from iaso.commands import init_repo  # noqa: E402

root = Path(tempfile.mkdtemp(prefix="iaso-e2e-")) / "room"
init_repo(root)
# SR-293: studies drawn as Markdown with a mermaid diagram, and one whose diagram is broken
FENCE = "`" * 3


def accepted(title, why, step):
    """An idea the owner accepted with diagrams: only such a study is written (SR-293 EX-7)."""
    slug = study.propose(root, title=title, why=why, depth="diagrams", loop="e2e", step=step)
    study.choose(root, slug, "diagrams")
    return slug


study.add(root, accepted("How iaso's background jobs run", "the plan adds a job", "plan"),
          body=f"""## The dispatcher

A **dispatcher** hands each job to a worker.

| | iaso | cron |
|---|---|---|
| runs | 6 | 5 |

{FENCE}mermaid
flowchart LR
  D[dispatcher] --> W[worker]
  style W fill:#777
{FENCE}
""")
study.add(root, accepted("A broken diagram", "a typo in the diagram", "build"), body=f"""Some words.

{FENCE}mermaid
flowchart LR
  D[dispatcher -->
{FENCE}
""")
# SR-638: three notes that lead to one another, read without opening a design
for name, title, meaning, to in (("sketch", "The sketch", "The first picture of a design.", "loop"),
                                 ("loop", "The loop", "One idea, from questions to proof.", "gate"),
                                 ("gate", "The gate", "The check a stage waits for.", "sketch")):
    concepts.write_note(root, name, title, meaning, f"{FENCE}mermaid\nflowchart LR\n"
                        f"  {name} --> {to}\n{FENCE}\n\nIt leads to [the {to}](concept:{to}).\n",
                        names=["first picture"] if name == "sketch" else None,
                        relations={"is part of": ["loop"]} if name == "sketch" else None)
static = Path(__file__).resolve().parents[3] / "src/iaso/browser/static"
# SR-342: a room on its own copy of the bundle, which a test rebuilds under an open tab.
swap = Path(os.environ["IASO_E2E_SWAP"])
shutil.rmtree(swap, ignore_errors=True)
shutil.copytree(static, swap)
threading.Thread(target=make_server(BrowserService(root), port=8767, assets=swap,
                                    token="e2e-token").serve_forever, daemon=True).start()


# SR-665: the overview of a busy project (8768) and of an empty one (8769).
def project(path):
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    init_repo(path)
    for args in (["init", "-q", "-b", "main"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"]):
        subprocess.run(["git", *args], cwd=path, check=True)
    return path


def busy(path):
    from iaso import debug, ideas, landing, questions
    from iaso.understand import cmd_intent

    digest = "sha256:" + "a" * 64
    loop = cmd_intent.open_loop(path, "s1", digest)
    held = cmd_intent.files.read_json(loop)
    held["stages"]["clarify"] = {"state": "passed"}
    cmd_intent.save(loop, held)
    subprocess.run(["git", "branch", "feat-cost"], cwd=path, check=True)
    landing._save(path, [{"branch": "feat-cost", "session": "s", "state": "waiting",
                          "waits": "", "at": "2026-12-01"}])
    debug.open_case(path, id="f-1", kind="hook-error", target="stop", detail="the stop hook fails")
    questions.raise_(path, "s1", "Which colour for the totals?", [])
    ideas.add(path, "sign the packages", why="a user asked")
    ideas.add(path, "<img src=x onerror=\"window.ran=1\"><script>window.ran=1</script>", why="w")
    with ideas.change(path) as rows:
        rows[0]["touched"] = "2026-01-01T00:00:00Z"
        ideas.rank(rows[1], "later", "<b>bold</b>")
        rows[0].update(priority="next", reason="two people wait for it", rated_by="agent")
    return path


def looping(path):
    """SR-716: a loop at its build on hints only; two checks happened, and tests/e2e/loop.spec.ts
    makes another one happen by writing the file ``now``."""
    import time

    from iaso import levels
    from iaso.understand import cmd_intent

    levels.machine_file().parent.mkdir(parents=True)
    levels.machine_file().write_text("preset: trial\n", encoding="utf-8")
    loop = cmd_intent.open_loop(path, "s1", "sha256:" + "b" * 64)
    held = cmd_intent.files.read_json(loop)
    held["stages"].update(clarify={"state": "passed"}, plan={"state": "passed"})
    held.update(levels={"preset": "trial"}, profile={
        "asked": 'How strictly should iaso check this work: "add multiply next to add"?'})
    cmd_intent.save(loop, held)
    levels.SESSION = "s1"
    levels.stop("gate.sketch", "a design sketch is due before this step, and none was drawn", path)
    levels.stop("guard.trailer", "the commit names no requirement", path)

    def happen():
        while True:
            if (path / "now").exists():
                (path / "now").unlink()
                levels.stop("turn.tests", "the tests of src/calc.py were not run", path)
            time.sleep(0.2)

    threading.Thread(target=happen, daemon=True).start()
    return path


for port, held in ((8770, looping(project(root.parent / "looping"))),
                   (8768, busy(project(Path(os.environ["IASO_E2E_OVERVIEW"])))),
                   (8769, project(root.parent / "empty"))):
    threading.Thread(target=make_server(BrowserService(held), port=port, assets=static,
                                        token="e2e-token").serve_forever, daemon=True).start()
make_server(BrowserService(root), port=8765, assets=static, token="e2e-token").serve_forever()
