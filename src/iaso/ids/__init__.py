"""Collision-free record IDs (sp6 4, 5, 12; SR-070 to SR-072).

- ``reserve``, ``peek``, ``observe``, ``state``, ``sync``: the one allocation function and
  its companions over the shared ref ``refs/iaso/ids`` (compare-and-swap, every worktree);
- ``collisions``: two records with one ID, for the merge report and ``iaso merge-fix``;
- ``merge_fix``: renumber the incoming record of a clone collision and rewrite every
  reference the incoming side introduced, never history;
- ``approval_aliases``, ``trailer_aliases``, ``carried``: what a ``renumber`` entry maps.

Import-light: the submodules load only when called.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from iaso.ids.ref import REF

if TYPE_CHECKING:
    from iaso.contracts import Collision, IdState, MergeFixResult
    from iaso.paths import IasoPaths

__all__ = ["REF", "IdBusy", "approval_aliases", "carried", "collisions", "format_id",
           "local_next", "merge_fix", "observe", "peek", "renumber_problems", "reserve",
           "reserve_all", "serve", "state", "sync", "trailer_aliases"]


def __getattr__(name: str) -> Any:
    if name == "IdBusy":
        from iaso.ids.reservation import IdBusy

        return IdBusy
    raise AttributeError(name)


def reserve(paths: IasoPaths, kind: str, count: int = 1, *,
            local: Iterable[str] | None = None) -> list[str]:
    from iaso.ids.reservation import reserve as _reserve

    return _reserve(paths, kind, count, local=local)


def reserve_all(paths: IasoPaths, counts: Mapping[str, int], *,
                local: Iterable[str] | None = None) -> dict[str, list[str]]:
    from iaso.ids.reservation import reserve_all as _reserve_all

    return _reserve_all(paths, counts, local=local)


def serve(root: Path) -> None:
    from iaso.ids.reservation import serve as _serve

    _serve(root)


def format_id(kind: str, number: int) -> str:
    """``kind``'s ID for ``number`` (``IC-007``, ``NC-0003``): the one formatter."""
    from iaso.ids.reservation import fmt, prefix_of

    return fmt(prefix_of(kind), number)


def local_next(kind: str, local: Iterable[str]) -> str:
    """The ID after the highest of ``local``, reserving nothing: the fallback of a caller
    that must not fail (git's merge driver) when the shared ref cannot be updated."""
    from iaso.ids.reservation import fmt, highest, prefix_of

    prefix = prefix_of(kind)
    return fmt(prefix, highest(local).get(prefix, 0) + 1)


def peek(paths: IasoPaths, kind: str, *, local: Iterable[str] | None = None) -> str:
    from iaso.ids.reservation import peek as _peek

    return _peek(paths, kind, local=local)


def observe(paths: IasoPaths, ids: Iterable[str]) -> None:
    from iaso.ids.reservation import observe as _observe

    _observe(paths, ids)


def state(paths: IasoPaths) -> IdState:
    from iaso.ids.reservation import state as _state

    return _state(paths)


def sync(paths: IasoPaths) -> IdState:
    from iaso.ids.reservation import sync as _sync

    return _sync(paths)


def collisions(core: Any, base: str | None = None) -> tuple[Collision, ...]:
    from iaso.ids.collision import collisions as _collisions

    return _collisions(core, base)


def approval_aliases(core: Any) -> Mapping[tuple[str, str], tuple[str, str]]:
    from iaso.ids.aliases import approval_aliases as _aliases

    return _aliases(core)


def trailer_aliases(core: Any) -> Mapping[tuple[str, str], str]:
    from iaso.ids.aliases import trailer_aliases as _aliases

    return _aliases(core)


def carried(core: Any) -> Mapping[str, tuple[str, str]]:
    from iaso.ids.aliases import carried as _carried

    return _carried(core)


def renumber_problems(core: Any) -> list[str]:
    from iaso.ids.aliases import renumber_problems as _problems

    return _problems(core)


def merge_fix(core: Any, *, dry_run: bool = False,
              from_ref: str | None = None) -> MergeFixResult:
    from iaso.ids.mergefix import merge_fix as _merge_fix

    return _merge_fix(core, dry_run=dry_run, from_ref=from_ref)
