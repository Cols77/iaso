"""The study room's operations (SR-380: no card is drawn or pressed here any more)."""

import re
import threading
from pathlib import Path

from iaso import study
from iaso.api import open_core
from iaso.cli import commit_records
from iaso.mod.session import refuse_under_marker
from iaso.study import comments, living, preview, video


class BrowserService:
    def __init__(self, root: Path):
        refuse_under_marker("browser startup")
        self.root = Path(root).resolve()
        self.lock = threading.RLock()

    def workspace(self):
        return {"project": {"name": self.root.name, "root": str(self.root)}}

    def overview(self):
        """Where the project stands now (SR-664, SR-665): read again at each request."""
        from iaso import overview

        return overview.read(self.root)

    def loop_map(self):
        """The loop's steps, checks and recipes (SR-715)."""
        from iaso import looppage

        return looppage.read(self.root)

    def loop(self, which):
        from iaso import looppage

        return looppage.loop(self.root, which)

    def save_recipe(self, payload):
        from iaso import looppage

        with self.lock:
            return looppage.save(self.root, payload)

    def change_loop(self, which, payload):
        from iaso import looppage

        with self.lock:
            return looppage.change(self.root, which, payload)

    # Studies and the understanding picture (DEC-151): the room's one section. Its
    # buttons correct the picture only; nothing reaches a session as an answer (DEC-152).
    def studies(self):
        with self.lock:
            return {
                "studies": [
                    self._video({**{k: v for k, v in s.items() if k != "body"},
                                 **self._comments(s)})
                    for s in study.studies(self.root)
                    if s["status"] in study.WRITTEN    # an idea has no page (DEC-207)
                ],
                "understanding": self._understanding(),
            }

    def _understanding(self):
        return {"text": study.picture_text(self.root), **study.picture(self.root)}

    def open_study(self, slug):
        """The owner reads a study: it is opened, and the band's study line goes (SR-294)."""
        with self.lock:
            opened = study.mark(self.root, living.now(self.root, slug), "opened")
            commit_records()
            return self._written(opened)

    def _comments(self, s):
        """What the owner may comment on, and whether the agent read each comment (SR-633)."""
        return {"parts": living.parts(s["body"]),
                "comments": comments.of(self.root, s["loop"])} if s.get("stage") else {}

    def comment_study(self, slug, payload):
        refuse_under_marker("comment")
        with self.lock:
            comments.add(self.root, living.now(self.root, slug), payload.get("part"),
                         payload.get("text"))
            return self._comments(study.get(self.root, living.now(self.root, slug)))

    def concepts(self):
        """Every concept in one line, with the names that find it (SR-638 EX-1)."""
        from iaso import concepts
        stale = set(concepts.stale(self.root))
        notes = [concepts.read(self.root, s) for s in concepts.slugs(self.root)]
        return {"concepts": [{"slug": n["slug"], "title": str(n["title"]),
                              "summary": str(n["summary"]), "names": n["names"],
                              "stale": n["slug"] in stale} for n in notes],
                "problems": concepts.check(self.root)}

    def correct_concept(self, slug, payload):
        from iaso import concepts
        with self.lock:
            self.concept(slug)
            concepts.correct(self.root, slug, payload.get("summary"), payload.get("body"))
            commit_records()
            return self.concept(slug)

    def concept(self, slug):
        """A concept note for the room (SR-603), its names and its relations (SR-636)."""
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", slug):
            raise LookupError("No such concept note")
        from iaso import concepts
        try:
            note = concepts.read(self.root, slug)
        except OSError:
            raise LookupError("No such concept note") from None
        titles = {s: str(concepts.read(self.root, s)["title"]) for s in concepts.slugs(self.root)}
        return {"slug": slug, "title": str(note["title"]), "summary": str(note["summary"]),
                "names": note["names"], "body": note["body"],
                "linked_from": concepts.linked_from(self.root, slug),
                "relations": [{"how": how, "slug": to, "title": titles[to]}
                              for how, targets in note["relations"].items()
                              for to in targets if to in titles]}

    def _written(self, found):
        found = {**found, **self._comments(found)}
        if found.get("presentation"):
            found = {**found, "body": preview.view(open_core(self.root), found)}
        elif found.get("preview_of"):
            body = found["body"]
            if not preview.current(self.root, found):
                body = "This walkthrough belongs to a previous plan revision.\n\n" + body
            if any(clip.get("state") == "checking" for clip in (found.get("clips") or {}).values()):
                body += "\n\nThe walkthrough is awaiting independent media review."
            transcript = video.transcript(self.root, found)
            if transcript:
                body += "\n\n" + transcript
            found = {**found, "body": body}
        return self._video(found)

    @staticmethod
    def _video(s):
        """Every study carries its clips' states (SR-319, SR-370): {} when it has none."""
        clips = s.get("clips")
        return {**s, "clips": clips if isinstance(clips, dict) else {}}

    def study_media(self, slug, clip, kind):
        """The bytes and type of a ready clip's mp4 or vtt (SR-319, SR-365); the path is built
        from the validated slug and clip name alone, never from a field of the study."""
        with self.lock:
            found = self._video(study.get(self.root, slug))
            held = found["clips"].get(clip)
            if (not isinstance(held, dict) or held.get("state") != "ready"
                    or found.get("preview_of") and not video.is_reviewed(self.root, slug, clip)):
                raise LookupError("No video for this study")
            name, mime = (f"{slug}.{clip}.mp4", "video/mp4") if kind == "video" else (
                f"{slug}.{clip}.vtt", "text/vtt; charset=utf-8")
            path = study.folder(self.root) / name
            if not path.is_file():
                raise LookupError("No video for this study")
            return path.read_bytes(), mime

    def mark_study(self, slug, payload):
        how = payload.get("mark")
        if how not in ("known", "deeper"):
            raise ValueError("mark must be known or deeper")
        with self.lock:
            marked = study.mark(self.root, slug, how)
            commit_records()
            return {"study": self._written(marked), "understanding": self._understanding()}

    def save_understanding(self, payload):
        with self.lock:
            study.save_picture(self.root, payload.get("text"))
            commit_records()
            return self._understanding()
