"""Every SP6 owner-visible string, in one place: the R14 choke point (sp6 11.1).

No text SP6 shows the owner names a bare ``iaso <verb>`` or any other shell command: it
names a ``/iaso`` command or the plain words to say. Lanes import these constants and
format functions and never inline owner wording; ``bare_cli_verbs`` is the test every
surface's output passes. Each lane's constants sit under its own heading.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

# -- shared: a list in one text line (SR-260 EX-2)
JOIN_CAP = 10
JOIN_MORE = "+{n} more"


def capped_join(items: Iterable[str] | None, *, sep: str = ", ", more: str = JOIN_MORE) -> str:
    """A list in one text line: the first ``JOIN_CAP`` items, then how many more there are, so
    a line naming one reason per path stays short. The JSON forms keep the whole list."""
    rows = list(items or ())
    shown = sep.join(rows[:JOIN_CAP])
    if len(rows) > JOIN_CAP:
        shown += " " + more.format(n=len(rows) - JOIN_CAP)
    return shown


# -- LOGS (sp6 6)
# 6.5, 10: the warning in iaso validate and in the merge report while legacy lines remain
LEGACY_LOG = ("iaso: {n} log entries are still in the old format (say \"migrate the logs\", "
              "or /iaso migrate the logs)")

# -- IDS (sp6 4, 5, 10)
ID_UNRESERVED = ("iaso: {ids} is not reserved (no git repository); /iaso merge-fix fixes "
                 "a collision later")
ID_BUSY = ("iaso: could not reserve an ID (another session is creating records); try again "
           "in a moment")
ID_READ_ONLY = ("iaso: nothing was written yet: git cannot write here ({why}). In Codex, whose "
                "sandbox keeps .git read-only, iaso's hook reserves the IDs before your next "
                "command: run the same command again. If this line comes back there, that hook "
                "is not running: ask the owner to trust iaso's hooks in Codex (/hooks), or to "
                "approve this one command outside the sandbox. Anywhere else, fix the cause in "
                "brackets first.")
ID_TOO_MANY = ("iaso: nothing was written: git cannot write here ({why}), and iaso's Codex hook "
               "reserves at most {most} IDs at once, not {n}: write fewer new records at a time")
RENUMBERED = ("iaso: {old} \"{title}\" from the merged branch is now {new} ({references} "
              "references in {files} files; {approval}; {commits} commits' trailers mapped)")
APPROVAL_CARRIED = "the owner's approval carried"
APPROVAL_NONE = "no approval to carry"
COLLISION = ("  {id}: \"{ours}\" and \"{theirs}\" hold one ID ({where}); /iaso merge-fix "
             "fixes it")
COLLISIONS_HEADER = "ID collisions hold the merge (two records with one ID):"
NOTHING_TO_FIX = "iaso: no ID collision; nothing to fix"
WOULD_RENUMBER = "iaso: {old} \"{title}\" from the merged branch would become {new}"
FIX_REMAINS = ("iaso: {id} still has two records ({where}); say \"keep mine\" or \"keep "
               "theirs\" for it, then /iaso merge-fix")
FIX_BLOCKED = ("iaso: {id} \"{title}\" is not renumbered yet: {files} files that name it "
               "still hold merge conflicts; resolve them, then /iaso merge-fix")
PREVIEW = ("iaso: merging {ref} would bring {id} \"{theirs}\" while this branch holds {id} "
           "\"{ours}\"; /iaso merge-fix renumbers it after the merge")
# R17: an "ok" carried across a renumber is labelled wherever the confirmation is shown
CARRIED = "carried by renumber {old} -> {new}"
CARRIED_GLANCE = ("  carried by renumber {old} -> {new} \"{title}\": the owner's earlier ok of "
                  "these exact words (say \"revoke {new}\" if you did not mean it)")


def carried(old: str, new: str) -> str:
    return CARRIED.format(old=old, new=new)

# -- MERGEDRIVER: the driver's stderr, which git shows during the merge (7.4 to 7.6)
MERGED_FIELDS = "iaso: {record} \"{title}\" merged field by field ({what})"
CONFLICT_WRITTEN = ("iaso: {record} \"{title}\" was changed differently on {ours} and "
                    "{theirs}; it waits for your choice (/iaso conflicts)")
ADD_ADD = ("iaso: {record} was created on both sides as different records; /iaso merge-fix "
           "renumbers the incoming one")
UNPARSABLE = ("iaso: the record file of {record} \"{title}\" holds both versions of a text "
              "merge; say \"keep mine\" or \"keep theirs\" for it")
STILL_OPEN = ("iaso: {record} \"{title}\" still waits for your choice on an earlier conflict "
              "and was changed again on {ours} and {theirs}; git keeps both versions of it: "
              "say \"keep mine\" or \"keep theirs\" for it")
NO_DRIVER = ("iaso: the record file of {record} \"{title}\" was merged as plain text; "
             "/iaso init installs the record merge")

# -- the hooks status line of the driver (7.1)
DRIVER_STATUS = "merge driver: {state}"
DRIVER_MISSING = " (/iaso init installs it)"
DRIVER_INSTALLED = "installed"
DRIVER_NOT_INSTALLED = "not installed"
DRIVER_HALF = "attribute without driver"

# -- the merge report's unmerged section (8.5, 7.6, 10)
UNMERGED_HEADER = "record files git left unmerged hold the merge:"
MODIFY_DELETE = ("  {record} \"{title}\" was changed on {changed} and removed on {removed}; "
                 "say \"keep the changed one\" or \"keep it removed\"")

# -- the conflict card (8.3), wherever it appears
# SR-267: the agent's view keeps the IC- handle (SR-151); no record id, and the owner gets one
# question through the tool, without ids
CARD_HEAD = "▸ Conflict {ic} on \"{title}\"   (awaits the owner's choice)"
CARD_FIELD = "  {name}:"
CARD_MERGED = "  Merged on their own: {what}"
CARD_JUDGED = "  Compatible? judge: {verdict} ({probability:.2f}){reason}"
CARD_NO_JUDGMENT = "  Compatible? no judgment available"
CARD_UNAVAILABLE = "  Compatible? judging unavailable: {cause}"
CARD_SAY = ("  Ask the owner with the question tool ({ours}'s, {theirs}'s, or combined): "
            "file your plain wording of {ic} first (/iaso conflicts says how) and ask exactly "
            "what is filed; never in prose")
CARD_SAY_COMBINED = ("  Ask the owner with the question tool ({ours}'s, {theirs}'s, or the "
                     "combined one): file your plain wording of {ic} first (/iaso conflicts "
                     "says how) and ask exactly what is filed; never in prose")
# SR-703: the hold on starting or stretching the trial
TRIAL_HOLDS = ("held for the owner: this merge starts, extends or widens the trial of relaxed "
               "checks:")
TRIAL_RELEASE = "  only the owner decides this; an agent asks them and waits"
# SR-703: the trial's wording rule
COMBINE_FIRST = ("The agent first writes one version that keeps everything both ask for; iaso "
                 "applies it when the judge agrees, and the owner is asked only when it would "
                 "drop something")
COMBINED_KEEPS_BOTH = ("iaso: {record} \"{title}\" now holds the combined version: the judge finds "
                       "it keeps everything both ask for; it is listed at the landing")
CONFLICTS_HEADER = "intent conflicts wait for your choice (/iaso conflicts):"
NO_CONFLICTS = "iaso: no intent conflict waits for you"
# report-6b5d0287: never an all-clear over a pair no judge looked at (early.open_unjudged)
NO_JUDGE_NO_CLEAR = ("iaso: no intent conflict is recorded, but no judge can be opened "
                     "({cause}), so new intent is not being judged against other branches; "
                     "this is not an all-clear")
UNJUDGED_BRANCH = ('iaso: {id} "{title}" (branch {on}) was never judged against intent in '
                   'flight on branch {branch} ({who}): {branch} says "{theirs}"; {id} says '
                   '"{ours}". Whether they conflict is not known: if they differ, show the '
                   "owner both and ask which holds, or both")
UNJUDGED_LIVE = ('iaso: {id} "{title}" was never judged against {other} ({who}): {other} '
                 'says "{theirs}"; {id} says "{ours}". Whether they conflict is not known: if '
                 "they differ, supersede or reword one, or bring it to the owner")
UNJUDGED_CONTRADICTS = ('iaso: {id} "{title}" and {where} contradict each other ({why}); the '
                        'judge could not answer when it was captured: {where} says '
                        '"{theirs}"; {id} says "{ours}". Show the owner both and ask which '
                        "holds, or both")
CONFLICTS_BRIEF = "iaso: {n} intent conflict(s) await your choice (/iaso conflicts)"
CONFLICTS_CARD = "{n} conflict awaits you"
CONFLICTS_CARD_MANY = "{n} conflicts await you"

# -- choosing a side (8.4)
CHOOSE_REFUSED = ("iaso: only the owner chooses a side; say which version to keep (for "
                  "example \"keep {theirs}'s\")")
CHOSEN = "iaso: {record} \"{title}\" now holds {side} version"
CHOSEN_RECONFIRMED = " (your earlier ok of that version holds again)"
CHOSEN_PROPOSED = " (it waits for your ok, like any new wording)"
PROPOSED = ("iaso: a combined version of {record} \"{title}\" is put in the conflict's question; "
            "nothing changes until you choose")

SUGGESTED = ("iaso: your suggestion on {record} \"{title}\" is put in the conflict's question; "
             "nothing changes until the owner chooses")

# -- the merge-time check and its hook (10, R17)
MERGE_HELD = ("iaso: the merge is not recorded yet; once this is settled, say \"finish the "
              "merge\"")
FOREIGN_HOOK = ("iaso: your own pre-merge-commit hook was kept; say \"call iaso from my merge "
                "hook\" to add it")
PREMERGE_INSTALLED = ("iaso: merges are checked before git records them (a quick check, no "
                      "test run; the full test run happens when you push)")
PREPUSH_INSTALLED = ("iaso: pushes run the full test run once before git sends them (the "
                     "one full run; merges stay quick)")
FOREIGN_PREPUSH_HOOK = ("iaso: your own pre-push hook was kept; say \"call iaso from my push "
                        "hook\" to add the full test run to it")
COMMIT_HOLD_INSTALLED = ("iaso: merges finished by hand, rebases and cherry-picks get the same "
                         "quick check before git records them")
PREMERGE_REMOVED = "iaso: merges are no longer checked before git records them"
PREMERGE_UNCONFIRMED = "  \"{title}\" waits on a judge"   # no command, no id (SR-267)
# SR-260 (DEC-252): listed, never held on
PREMERGE_WAITING_HEADER = ("{n} requirement{s} this merge touches wait{v} on a judge (listed; "
                           "this does not hold the merge):")
PREMERGE_UNDECLARED_HEADER = ("files changed without a requirement that declares them (listed; "
                              "this does not hold the merge):")
# SR-260 (DEC-252, DEC-256, DEC-257): what holds a merge besides conflicts and integrity
PREMERGE_QUESTIONS_HEADER = "questions wait for you{held}:"
PREMERGE_SETS_HEADER = ("records this merge changes in a set that needs the judge's approval "
                        "({held}):")
PREMERGE_SET = "  \"{title}\" waits for the judge to approve: {waiting}"
PREMERGE_HELD = "they hold the merge"   # DEC-271: only a merge into the default branch
# SR-260 EX-36: a branch checked against the default branch is told what its landing holds on
PREMERGE_WILL_HOLD = "they will hold the landing, not this check"
PREMERGE_UNTRACED_PREVIEW_HEADER = ("source no requirement owns (it will hold the landing, not "
                                    "this check):")
PREMERGE_TESTS_PREVIEW_HEADER = "test evidence (it will hold the landing, not this check):"
PREMERGE_LANDING_HELD = "nothing holds this check; the landing will be held on what follows"
PREMERGE_QUESTION = ("  a question waits for you on \"{title}\"; the agent asks it with the "
                     "question tool in exactly these words: \"{question}\" (options: {options})")
PREMERGE_FAILING_HEADER = ("acceptance tests this merge can affect have no passing run on the "
                           "current code ({held}the agent runs them):")
PREMERGE_VERIFY_UNAVAILABLE = ("  the test evidence could not be read ({error}); it holds the "
                               "merge: green needs test evidence")
PREMERGE_FULL_PENDING = ("  the full test suite is pending ({reasons}); it holds the merge until "
                         "a full run passes or you waive it for this change (the agent asks "
                         "you once with the question tool; your answer is the waiver)")
# report-bfc940e8: the same hold read at a terminal has no agent to ask; it says why no run
# counted and names the two commands that end it, spelled so they run from there
PREMERGE_FULL_WHY = "    no full run was counted: {why}"
PREMERGE_FULL_COMMANDS = ("    at a terminal: {cli} tests run --full in the folder of {merging}, "
                          "with everything committed, records the run; or here {cli} tests "
                          "waive --merge {merging} --reason \"<why>\" waives it for this "
                          "change; then merge again")
PREMERGE_REGRESSION = "  {test} passed before and now fails (it holds the merge)"
PREMERGE_CLAIMS_UNREADABLE_HEADER = ("the claims check could not read everything (listed; this "
                                     "does not hold the merge):")
PREMERGE_FAILING = "  \"{title}\": {test} ({state})"
PREMERGE_PROOFS_HEADER = ("what this merge delivers into {into} is not proven yet (it holds the "
                          "merge):")
PREMERGE_PROOFS_PREVIEW_HEADER = ("what this branch will deliver into {into} is not proven yet "
                                  "(it will hold the landing, not this check):")
PREMERGE_PROOF_NOT_SHOWN = ("  \"{title}\": its proof is not shown working yet; the agent shows "
                            "it, then asks you whether you saw it working")
PREMERGE_PROOF_NOT_CONFIRMED = ("  \"{title}\": you have not said you saw it working; the agent "
                                "asks you with iaso's own proof question; a yes to any "
                                "other wording is not counted")
PREMERGE_PROOF_EVALUATOR = ("  \"{title}\": {why}; the agent runs the evaluator on {evaluate} "
                            "again and commits its verdict")
PREMERGE_UNDECLARED = ("  {path} changed without a requirement that declares it; ask the agent "
                       "to link it to the requirement it serves")
PREMERGE_STALE_HEADER = ("links this merge leaves stale (repin each once its tests pass; a repin "
                         "that is refused goes to the owner as the judge's question):")
PREMERGE_VALIDATE_HEADER = ("validate errors in the records (fix each record, or relink a link "
                            "that is broken, then commit):")
PREMERGE_UNTESTED_HEADER = "links this merge adds to files no test covers:"
PREMERGE_CONTRADICTIONS_HEADER = "requirements that contradict each other:"
PREMERGE_CONTRADICTIONS_NOTE = ("requirements that may contradict each other (the judge was not "
                                "sure, so this does not hold the merge):")
PREMERGE_NOT_JUDGED = "iaso: could not judge whether the new requirements contradict live ones"
PREMERGE_COLLISION = ("  {record}: two different records hold this ID; /iaso merge-fix fixes "
                      "it")
PREMERGE_OK = "iaso: merge check: nothing holds this merge"
FOREIGN_COMMIT_HOOK = ("iaso: your own prepare-commit-msg hook was kept; say \"call iaso from "
                       "my commit hook\" to add the check of merges finished by hand, rebases "
                       "and cherry-picks")
PREMERGE_UNSTAGED_HEADER = "iaso's files changed but are not part of what git will record:"
PREMERGE_UNSTAGED = "  {path} is left out; say \"{finish}\" to include it"
PREMERGE_OUTSIDE_HEADER = "uncommitted record files in main's checkout, no part of this merge:"
PREMERGE_OUTSIDE = ("  {path} holds the merge: abort it, have the work that wrote it commit it "
                    "(git add -- {path} && git commit -m \"iaso: records written\" "
                    "-- {path}), then merge again")
PREMERGE_UNREADABLE_HEADER = "records iaso cannot read, so it cannot check them:"
STEP_HELD = ("iaso: this {operation} step is not recorded yet; once this is settled, say "
             "\"continue the {operation}\"")
STEP_OK = "iaso: {operation} check: nothing holds this step"
# R17 at a fast-forward (no merge commit, so git runs no pre-merge-commit hook): the
# post-merge hook checks what came in and puts the default branch back when it holds
FF_HEADER = ("iaso: quick merge check (no test run): {merging} into {into} (git moved {into} "
             "straight to it, without a merge commit)")
FF_UNDONE = ("iaso: so {into} was put back where it was and nothing is recorded yet; say "
             "\"merge {merging}\" to bring it in as a merge that waits until this is settled")
FF_NOT_UNDONE = ("iaso: {into} could not be put back ({why}); say \"undo the merge of "
                 "{merging}\" before anything else")
MERGE_HOOKS_GONE = ("iaso: the merge check is switched off here, git no longer runs its hooks "
                    "({hooks}); say \"install the merge check again\"")
FOREIGN_POST_HOOK = ("iaso: your own post-merge hook was kept; say \"call iaso from my "
                     "post-merge hook\" so a fast-forward of the main branch is checked too")
FOREIGN_LAND_HOOK = ("iaso: your own post-commit hook was kept; say \"call iaso from my "
                     "post-commit hook\" so a merge you finish by hand starts the landing job")
LAND_HOOK_INSTALLED = "iaso: a merge you finish by hand into the main branch starts the landing job"
FOREIGN_PRE_COMMIT_HOOK = ("iaso: your own pre-commit hook was kept; say \"call iaso from my "
                           "pre-commit hook\" so each commit is checked for entries in your name "
                           "that are not yours")
PRE_COMMIT_INSTALLED = "iaso: each commit is checked for entries in your name that are not yours"
COMMIT_HELD = "iaso: this commit is held: it adds entries in the owner's name that are not theirs:"
POST_HOOK_INSTALLED = ("iaso: a fast-forward of the main branch gets the same quick check "
                       "(it is put back when the check holds)")
FF_HOLD_SET = ("iaso: merges into {branch} always record a merge commit, so the quick check "
               "sees every one")
FF_HOLD_REMOVED = "iaso: merges into {branch} may fast-forward again"

# -- the plugin (SP7 4, SR-082 to SR-084)
INIT_DONE = ("iaso now follows this repository. It will show what you asked for, keep the work "
             "tied to it and check merges and pushes.")
INIT_NO_GIT = ("iaso: this folder is not a git repository, so iaso cannot check merges, pushes "
               "or commits here; run git init, then /iaso:iaso init again")
INIT_GIT_REFUSED = ("iaso: git will not work in this folder, so nothing was set up. Git says:\n"
                    "{said}\nPut that right, then run init again")
INIT_GIT = ("iaso: it changed this repository's own git settings: its checks run at each commit, "
            "merge and push ({hooks} in the hooks folder), and its records merge by a rule of "
            "their own{no_ff}. A clone does not have them until iaso is set up there too")
INIT_GIT_NO_FF = ("; a merge into {branch} now always records a merge commit, it never "
                  "fast-forwards")
INIT_RESTART = ("iaso: restart the session once so the new hooks take effect; /iaso:iaso intent "
                "works after that")
INIT_GUARD = ("iaso: the agent does not edit the main branch's folder directly; each request is "
              "worked on its own branch in a separate folder (a git worktree). The agent says "
              "where the work is and offers to merge it into main when it is done")
INIT_JUDGE_UNSET = ("iaso: the judge is off. The judge is the outside model that reads what "
                    "iaso writes down from your requests and confirms it or asks you; it needs "
                    "an API key, and none is set. Until then your requests are not checked and "
                    "what iaso writes down waits. Say \"set up the judge\" to turn it on")
# clarify --wait, when the check of a request failed and no judge is set up: for the agent
COULDNT_NO_JUDGE = ("The judge is also not set up in this project (no API key). Tell the owner "
                    "once, in plain words, that their requests are not checked by the judge "
                    "until they say \"set up the judge\".")
COMMIT_MSG_INSTALLED =("iaso: each commit is checked for the requirement it says it serves")
FOREIGN_COMMIT_MSG_HOOK = ("iaso: your own commit-msg hook was kept; say \"call iaso from my "
                           "commit-msg hook\" to add the check of the requirement each commit "
                           "serves")
NOT_ADOPTED = "/iaso:iaso init to adopt this repository"
GETTING_READY = ("iaso is getting ready for its first run; it will follow this session from "
                 "your next message")
NEEDS_PYTHON = ("iaso needs Python 3.12 on this machine; say 'install what iaso needs' and I "
                "will set it up")
OLD_INSTALL = ("iaso is set up here the old way; say 'move iaso to the plugin' to switch")
IGNORED = ("iaso will stay out of this repository; say 'use iaso here again' to bring it back")
UNIGNORED = "iaso will offer to follow this repository again"
MIGRATE_DONE = ("iaso now runs from the plugin here: its old settings and copies are gone, and "
                "git's checks call iaso's launcher.")
MIGRATE_KEPT = "  kept, because you changed it: {what}"
MIGRATE_KEPT_SETTINGS = "  kept, because they are yours: your own Claude Code settings"
MIGRATE_NOTHING = "iaso was not set up here the old way; nothing to move."
HOOKS_FROM_PLUGIN = ("iaso: the plugin already runs iaso's hooks here, so only git's checks were "
                     "looked at; nothing was written for Claude Code. If an older setup is still "
                     "in this project, ask the agent to move it to the plugin.")


def conflicts_card(n: int) -> str:
    """The status card's part for open intent conflicts ("1 conflict awaits you")."""
    return (CONFLICTS_CARD if n == 1 else CONFLICTS_CARD_MANY).format(n=n)

# -- AWARENESS (sp6 9.4, SR-078): one line per record another worktree or branch changes
OVERLAP = 'iaso: {id} "{title}" is also being changed on branch {branch}'
OVERLAP_WORKTREE = " (worktree {worktree})"
OVERLAP_CLAIMED = ' (intent in flight there: "{summary}")'
MORE_OVERLAPS = "iaso: +{n} more also being changed elsewhere (/iaso status)"
# one line per record however many branches change it (each old self-fix branch carries it)
OVERLAP_MANY = 'iaso: {id} "{title}" is also being changed on {n} branches: {branches}'
OVERLAP_MORE_BRANCHES = " and {n} more (/iaso status)"
# the other branch changes code the record is linked to, not the record: a shared file
OVERLAP_SHARED = ('iaso: {id} "{title}" is linked to code that branch {branch} also changes '
                  "(the record itself is not changed there)")
OVERLAP_SHARED_MANY = ('iaso: {id} "{title}" is linked to code that {n} branches also change '
                       "(the record itself is not changed there): {branches}")
OVERLAP_ALSO_SHARED = "; its linked code (not the record) also changes on {branches}"
OVERLAP_ALSO_SHARED_COUNT = ("; its linked code (not the record) also changes on {n} more "
                             "(/iaso status)")
OVERLAP_CARD = "{n} also changed on {labels}"
OVERLAP_CARD_ASCII = "overlap {n} ({labels})"
# R17: a change that already landed on the default branch after this branch started from
# it (its claim cleared there, but this branch still holds the words it replaced)
OVERLAP_SINCE_FORK = ('iaso: {id} "{title}" was changed on {branch} after this branch '
                      "started from it; build on {branch}'s words, or ask the owner which "
                      "holds before changing it here")
SINCE_FORK_SUMMARY = "changed there after this branch started"
CONFLICTS_CARD_PLURAL = CONFLICTS_CARD_MANY
STATUS_OVERLAPS_HEADER = "also being changed elsewhere (ask \"is anyone else changing X?\"):"
STATUS_NO_OVERLAPS = "also being changed elsewhere: nothing"
# report-6b5d0287: work no record is linked to, and what status could not read
STATUS_UNLINKED = ("  branch {branch}{where}: {n} changed file(s) linked to no record, not "
                   "on the default branch ({names})")
STATUS_UNREAD = "  branch {branch}{where}: not read (its changes could not be listed)"
STATUS_MORE = "  +{n} more {what} not shown (/iaso status --json lists them)"

# -- intent in flight (ruling R17, SR-080, SR-081): the early intent-conflict card
EARLY_CARD_HEAD = "▸ Conflict on \"{title}\"   (awaits the owner's choice, before any work)"
EARLY_CARD_SIDE = "  {label:<10}  {text}"
EARLY_CARD_JUDGED = "  Compatible? {judgment}"
EARLY_CARD_SAME = "the same requirement is being changed on both branches"
EARLY_CARD_SAY = ("  Ask the owner with the question tool ({branch}'s, this one, or both); "
                  "never in prose")
# the same card shown on a branch that is neither side (the default branch after one side
# merged): both versions are labelled by branch, and only a branch's name answers it
EARLY_CARD_SAY_NAMED = ("  Ask the owner with the question tool ({a}'s, {b}'s, or both); "
                        "never in prose")
EARLY_QUESTION = 'Branch {branch} says "{theirs}"; this request says "{ours}": which one, or both?'
EARLY_NOTHING = "nothing there"              # a side with no words the other one lacks
EARLY_THEIRS = "{branch}'s version"          # every option names its branch: the answer
# words that name "this side" only from the raising branch's point of view: shown on another
# branch, they become "<raising branch>'s version"
EARLY_RELATIVE = ("this request's version", "this request", "this work's version", "this work",
                  "this one", "keep this one", "this version", "ours", "mine")
EARLY_BOTH = "both, combined"
EARLY_KNOWN = ('iaso: {id} "{title}": the owner is asked on branch {branch} whether this work '
               "or that branch's holds; build on the answer")
EARLY_SETTLED = ('iaso: {id} "{title}": the owner settled it on branch {branch}: "{chosen}"; '
                 "build on that")
EARLY_COMPATIBLE = ('iaso: {id} "{title}" shares its feature with intent in flight on branch '
                    '{branch} ("{summary}"); judged compatible, nothing to ask')
# R12/R17: only a confident judge verdict may say "compatible"; a word check or an unsure
# verdict names both versions and leaves the call to the agent's reading
EARLY_UNJUDGED = ('iaso: {id} "{title}" shares its feature with intent in flight on branch '
                  '{branch}; whether they agree could not be judged ({who}): {branch} says '
                  '"{theirs}"; this says "{ours}". If they differ, show the owner both and ask '
                  "which holds, or both")
# the owner's answer to an early conflict card, once recorded (answer.record_answer)
EARLY_ANSWERED = ('iaso: {id} "{title}": your answer is recorded: {chosen}; every branch '
                  "working on it builds on that")
# a merge-time conflict the owner already answered before work began (answer.apply_settled)
# R17, the losing lane: this checkout's record still holds the version the owner turned down
EARLY_SUPERSEDED = ('iaso: {id} "{title}" here still says "{ours}", but the owner chose '
                    '{chosen}: "{theirs}"; change it to match that answer before building on it')
EARLY_APPLIED = ('iaso: {id} "{title}" now holds {chosen}, as you answered before work '
                 'began; nothing to ask again (say "finish the merge" to record it)')
CARD_SETTLED = ("  Already answered by you before work began: {chosen} ({side}'s side); "
                "nothing to choose again")
# the state of an early-conflict decision's card (a DEC that asks which version holds)
EARLY_DEC_STATE = "awaits your choice — {say}"
EARLY_DRY_RUN = "iaso: nothing recorded (a preview)"
INFLIGHT_BUSY = ("iaso: could not record this work's intent for the other branches (another "
                 "session is recording at the same moment, or git cannot write in this shell); "
                 "it is retried at the end of the turn")
INFLIGHT_NONE = "intent in flight on other branches: none"
INFLIGHT_HEADER = "intent in flight on other branches:"
INFLIGHT_LINE = '  {branch}: "{summary}" ({records})'


# --------------------------------------------------------------------------- SP8 UNDERSTAND
# First wordings (JUDGE finishes them): the stale card, the steps of the worker and the
# gate's two choices.
STEP_READING = "reading your answer"
STEP_CHECKING = "checking your request"
STEP_JUDGING = "judging {n} records"
# SR-614: the owner's words became too long for the judge: a shorter version they confirm
SHORT_HEADER = "Too long"
SHORT_QUESTION = ("What you said before is now too long to check in one go ({size:,} characters "
                  "with what goes with it; {limit:,} fit). Here it is in short:\n\n{short}\n\n"
                  "Is this short version right? If not, type your own version in the text box, or "
                  "an edited copy of this one: that settles it.")
SHORT_YES = "Yes, the short version is right"
SHORT_YES_MEANS = "It is read in place of the long text from now on; the long text is kept."
SHORT_NO = "No, it is wrong or incomplete"
SHORT_NO_MEANS = "With nothing typed, you are asked once more, for your own words."
# after a refused version: their own words, never another version
SHORT_OWN_QUESTION = ("This short version of what you said was wrong:\n\n"
                      "{short}\n\nWhat did you say, in your own words? Type it in the text box.")
SHORT_TYPE = "I will type it"
SHORT_TYPE_MEANS = "Type it in the text box: it is read in place of the long text, as you wrote it."
SHORT_LEAVE = "Leave it for now"
SHORT_OWN = "My own version, or a correction"     # never shown: what a typed reply is read as
SHORT_LEAVE_MEANS = "What rests on these words stays unchecked, and you are not asked again."
STEP_JUDGING_BACKLOG = "judging the backlog"
# SR-336: a question a study proposed ahead of it serves
STUDY_FIRST = "Study it first"
STUDY_FIRST_NOTE = ("The band's study line opens the study in the room; the question waits "
                    "until you have read it.")
GATE_CLOSED = "Waiting for your answer before building: {reason}"
NOT_AVAILABLE = "not available in this build"
# SR-468 (DEC-645): a reply that asks back or asks for a change answers nothing; told to the agent
NOT_AN_ANSWER = ('The owner replied to the question "{question}" in their own words: "{said}". '
                 "That is not an answer: nothing was closed and the question stays open. Answer "
                 "what they asked, or make the change they asked for, then ask the same "
                 "question again through the question tool, with that change made.")
CONFIRM_HEADER = "Your answer"
CONFIRM_QUESTION = ('You answered "{said}" to the question "{question}" iaso is not sure it '
                    "understood. It reads your answer as: {reading}\n\nIs that what you meant?")
CONFIRM_YES = "Yes, that is what I meant"
CONFIRM_YES_MEANS = "Your answer counts, read that way, with the words you typed."
CONFIRM_NO = "No, ask me again"
CONFIRM_NO_MEANS = "Nothing is taken from it, and the first question comes back."
CONFIRM_ASK = ('The owner replied to the question "{question}" in their own words: "{said}". '
               "iaso's reader is not sure what that answers, so nothing was closed yet. Do not "
               "ask the same question again: ask this one now with the question tool, exactly "
               "as given here, nothing added or left out:\n{ask}")
CONFIRM_LATE = ('The owner has answered the question "{question}" since iaso asked how to read '
                "their earlier reply: that later answer stands, and this one changes nothing.")
NOTE_ADDED = ('The owner picked "{answer}" for the question "{question}" and wrote beside it: '
              '"{note}". The pick counts and the note is kept with it. Follow the note too; if '
              "the two pull apart, ask them which they mean.")
REPLY_NOT_READ = ('The owner replied to the question "{question}" in their own words: "{said}". '
                  "The reply could not be read yet, so the question stays open. Ask the same "
                  "question again through the question tool.")
REPLY_NOT_READ_AGAIN = ('The owner replied to the question "{question}" in their own words: '
                        '"{said}". iaso cannot read typed replies right now and this is not the '
                        "first one. Say plainly to the owner that iaso cannot read typed replies "
                        "right now, then ask the same question again through the question tool "
                        "offering only the options to pick.")
STEPS_SKIPPED = ("iaso ran out of time answering the owner's reply and did not run: {steps}. "
                 "What they said is logged; what it closes may stay open and be asked again.")
ANSWER_KEPT = ("iaso: the owner's answer is kept, but not processed yet: iaso could not finish "
               "now. It does so by itself at the owner's next message or answer; do not ask the "
               "question again.")
KEPT_LOGGED = ("iaso: the owner's earlier answer, kept when iaso could not finish, is logged "
               "now: "
               "{answers}. Do not ask it again unless a line below says so.")
CONFIRM_YOU_SAID = "you said: {evidence}"
JUDGE_APPROVED = "approved on your behalf by the judge"   # SR-251: "N approved on ..."
AWAITS_QUESTIONS = ("awaits you: {n} question{s} about what you asked ({said}); the agent asks "
                    "them with the question tool")
AWAITS_JUDGE = "waiting on a judge: {n} record{s}"
AWAITS_NOTHING = "awaits you: nothing"
TYPED_CONFIRMED = "Confirmed: {titles}"
TYPED_SETTLE_GONE = ("That switch no longer exists; nothing changed. Records are confirmed by you, "
                     "or by the judge reading your words when automatic confirmation is on.")
UNKNOWN_SPELLING = ("iaso does not know {word}, so it did nothing with it. iaso reads "
                    "/iaso <words> (or /iaso:iaso) and its skills as /iaso:<skill>, $<skill> "
                    "or $iaso:<skill>: "
                    "iaso-intent, iaso-clarify, iaso-debug, iaso-records, iaso-study-video.")
AUTO_APPROVE_SWITCHED = "Automatic confirmation is now {state}."
EVALUATOR_SWITCHED = {
    "always": ("The independent evaluator now checks every proof; "
               "you are no longer asked to pick it."),
    "ask": "The evaluator is offered at each proof question again."}
AUTO_APPROVE_NOT_YET = "Automatic confirmation is switched on, but not in effect yet: {reason}."
BACKLOG_DONE = "{judged} records judged, {questions} questions waiting for you"

# -- JUDGE: the cards, the trial and the summary
BEYOND_KEEP = "Keep it: this is what I meant"
BEYOND_DROP = "Drop it"
BEYOND_REWORD = "Reword it (say how)"
BACKLOG_STARTED = ("Judging the backlog: {records} records are queued in {jobs} groups; the status "
                   "line shows how far it is.")
BACKLOG_NOTHING = "Nothing in the backlog is left to judge."
EXAMPLE_N = "example {n}"


_IASO_VERB = re.compile(r"(?<![\w/.:-])iaso[ \t]+([a-z][a-z-]*)(?![\w-]*:)")


def bare_cli_verbs(text: str) -> list[str]:
    """Every ``iaso <verb>`` in ``text`` whose verb is a CLI route, not preceded by ``/``
    and not directly followed by ``:`` (so ``/iaso merge-fix`` and the label "iaso log:
    not available" pass, while ``iaso merge-fix`` and ``uv run iaso log migrate`` do
    not)."""
    from iaso.cli import ROUTES

    out: list[str] = []
    for match in _IASO_VERB.finditer(text):
        verb = match.group(1)
        if verb in ROUTES or verb in _SP6_VERBS:
            out.append(f"iaso {verb}")
    return out


# the SP6 verbs, recognised even before their routes exist in this build
_SP6_VERBS = frozenset({"merge-fix", "ids", "log", "merge-driver", "conflict", "conflicts",
                        "inflight"})


# --------------------------------------------------------------------------- SP8 STALE
# The stale-link card (SR-111): what the owner reads when what they confirmed may have changed
# and the agent could not settle it alone. Titles, never record IDs; no commands.
STALE_ISSUE_CODE = ('{path} changed after you confirmed "{title}", and I could not settle '
                    "whether it still does what you asked")
STALE_ISSUE_RECORD = ('"{title}" rests on "{other}", which was reworded since, and I could '
                      "not settle whether the two still agree")
STALE_ISSUE_LOST_TEST = ('The test that proved example {example} of "{title}" is gone and nothing '
                         "replaces it, so nothing shows it still holds")
STALE_OPTION_KEEP = "Keep the wording as it is"
STALE_OPTION_REWORD = "Reword it to match the change"
STALE_OPTION_UNDO = "Undo the change"
# SR-116: what each default option does and leaves undone, and why the first is recommended
STALE_CONSEQUENCE_KEEP = ("Keeps the requirement as it reads and the change as made; leaves "
                          "unchecked whether the change still does what the requirement says")
STALE_CONSEQUENCE_REWORD = ("Rewrites the requirement to say what the code now does; keeps the "
                            "change and drops what the old wording promised")
STALE_CONSEQUENCE_UNDO = ("Puts the code back as it was when you confirmed the requirement; "
                          "keeps the wording and drops whatever the change was for")
STALE_WHY_KEEP = ("I could not tell whether the change matters to what you asked; keeping both "
                  "as they are changes nothing while you read the change shown with this question")
# to the agent (SR-198 EX-11): the link's question waits in the internal store (DEC-384)
STALE_HOLD_ENDED = ('iaso held the turn open {n} times for "{title}" and then let it go; its '
                    "question is filed: ask the owner with the question tool.")


# --------------------------------------------------------------------------- SP7 slice 3
# Cards only at the end of a turn (sp7-realign-sp8 C1, C7, C8; SR-012, SR-116): the kinds the
# stop hook drew its own way, and what every card shows so the owner can choose without asking
# back. Titles, never record IDs; no commands.

REGRESSION_ISSUE = "a test that passed before now fails: {what}"
REGRESSION_FIX = "Fix the code so it passes again"
REGRESSION_CHANGE = "The test is wrong now: change it (say how)"
REGRESSION_WAIT = "Leave it failing for now"
REGRESSION_EVIDENCE = "{test} passed in an earlier run and fails now{note}"
REGRESSION_TEST_CHANGED = " (the test itself was changed since it passed)"
REGRESSION_LAST_RUN = " (last run {run})"
REGRESSION_HIDDEN = ("{test} passed, then failed, and passes now only because the test itself "
                     "was changed")

# SR-030: a confirmed requirement whose acceptance test changed since the owner confirmed it
TEST_CHANGED_ISSUE = ("the test that checks it was changed since you confirmed it: {tests}; is "
                      "the new test right?")
TEST_CHANGED_SAYS = "What you confirmed: {text}"
TEST_CHANGED_EXAMPLES = "Cases the test checks: {text}"
TEST_CHANGED_RESTORE = "Put the test back as you confirmed it"
TEST_CHANGED_KEEP = "The new test is right: confirm it"
TEST_CHANGED_LATER = "Leave it for now"


CONFLICT_ISSUE = "{ours} and {theirs} changed it in different ways"
CONFLICT_SIDE = "{side} says: {text}"
CONFLICT_SUGGESTED = "Suggested: {said}. {why}"
EARLY_TYPED_CHOOSE = ('To answer, type: /iaso conflict choose "{title}" --take '
                      "<{branch} | {ours} | both>")
EARLY_ISSUE = '{branch} says "{theirs}"; {label} says "{ours}"'

# SR-216: why iaso withdrew a stale-link question; logged only, never an owner line (SR-373)
WITHDRAWN_LINK_CURRENT = "its link is current again"
WITHDRAWN_LINK_GONE = "its link no longer exists"
# SR-162: the tidy job's reasons, its step and the line when it could not run
STEP_TIDYING = "checking your open questions"
STEP_PUSHBACK = "checking a question the agent sent back"   # SR-362
STEP_QUESTIONS = "reading the agent's questions to you"   # SR-167
CARDS_SETTLED = "Settled from your decision: {items}"


def settled_counts(counts: Mapping[str, int]) -> str:
    """How many cards a decision withdrew, repinned or reworded, and how many it could not
    settle (they stay)."""
    said = [f"{counts[a]} {word}" for a, word in (("withdraw", "withdrawn"),
            ("repin", "repinned"), ("reword", "reworded")) if counts.get(a)]
    if counts.get("stays"):
        said.append(f"{counts['stays']} could not be settled and stay open")
    return ", ".join(said)
# --------------------------------------------------------------------------- SP7 PRESS
# What a button press on a card answers (sp7-realign-sp8 C3, C6; DEC-032, DEC-034). Titles,
# never record IDs; no commands.
BUTTON_ASK_CHANGE = "Ask for a change"
BUTTON_LEAVE_OPEN = "Leave open"
PRESS_PREFILL = "Change to '{topic}': "
PRESS_CONFIRMED = 'You pressed {label}: now confirmed: {titles}.'
PRESS_REJECTED = 'You pressed {label}: dropped: {titles}.'
# a trial No (a misreading, SR-124): iaso's reading is marked wrong; the record is not dropped
PRESS_MISREAD = ("You pressed {label}: iaso's reading of {titles} is marked wrong; the record "
                 "stays as it is.")
PRESS_LEFT_OPEN = ('Left open: "{topic}". It stops coming back at the end of each turn until '
                   "it changes; it stays listed under what awaits you.")
PRESS_CHANGE = 'Say what to change about "{topic}"; your next message is read against it.'
PRESS_ANSWERED = 'You pressed {label} on "{topic}".'
PRESS_CHANGED_SINCE = '"{title}" changed since it was shown; nothing was confirmed.'
PRESS_ALREADY = '"{topic}" was already answered; nothing changed.'
PRESS_MODEL_CONFIRMED = ("The owner pressed {label}; now confirmed: {records}. Do not ask "
                         "again.")
PRESS_MODEL_REJECTED = "The owner pressed {label}; dropped: {records}."
PRESS_MODEL_MISREAD = ("The owner pressed {label}; iaso's reading of {records} is marked wrong. "
                       "The record stays: do not remove or rewrite it.")
PRESS_MODEL_LEFT_OPEN = ('The owner pressed Leave open on "{topic}". Do not ask about it '
                         "again until it changes.")
PRESS_MODEL_CHANGE = ('The owner pressed Ask for a change on "{topic}"; their next message '
                      "says what to change.")
PRESS_MODEL_ANSWERED = 'The owner pressed {label} on "{topic}".'
PRESS_MODEL_CHANGED = ("The owner pressed {label}, but {records} changed since it was shown; "
                       "nothing was confirmed and the new version is asked again "
                       "as a fresh question.")

# --------------------------------------------------------------------------- SP7 MOD
# What iaso's panel adds (SP7 5.1, 5.8; sp7-realign-sp8 C6, C7).
