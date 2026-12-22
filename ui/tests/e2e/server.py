"""Real Iaso room on a throwaway project for the Playwright suite.

Never the owner's records: everything lives in a fresh temporary directory.
"""

import os
import shutil
import tempfile
import threading
from pathlib import Path

# Like tests/conftest.py, this test process drops the agent marker the host set for its
# shell; the shell variable itself stays, and iaso ui keeps refusing under it.
os.environ.pop("IASO_AGENT_SESSION", None)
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
make_server(BrowserService(root), port=8765, assets=static, token="e2e-token").serve_forever()
