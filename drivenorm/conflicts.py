"""Find a place in a Drive where a person's rules, taken together, allow nothing.

Rules for overlapping parts of a Drive can each be sensible and still leave no answer
where they meet: "Arial or Calibri", "no Arial in Finance" and "no Calibri in */2026"
have none for Finance/2026. Comparing rules two by two cannot see that. So this walks
through every path that the rules can tell apart, one character at a time, and asks at
each what the rules in force there still allow.

``*`` can stand for anything, so there are endlessly many paths. But for the rules a path
is no more than how far it is through each pattern, and of those there are few.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterable, Sequence

SLASH, STAR = "/", "*"
MOST_STEPS = 2_000_000  # about a second. Real rules need a few hundred

State = frozenset[int]


class TooTangled(Exception):
    """The patterns overlap in too many ways to look at all of them."""


class _Pattern:
    """How far a path is through one pattern, or through the folder that it names."""

    def __init__(self, pattern: str) -> None:
        self.tokens = [*pattern, SLASH, STAR]
        self.ends = {len(pattern), len(self.tokens)}
        self.start = self._settle({0})
        self._steps: dict[tuple[State, str], State] = {}

    def _settle(self, places: Iterable[int]) -> State:
        """Add the places reached by letting ``*`` stand for nothing. What is before the
        last ``*`` reached can be forgotten: that ``*`` can take up all of it."""
        todo, seen = list(places), set[int]()
        while todo:
            n = todo.pop()
            seen.add(n)
            if n < len(self.tokens) and self.tokens[n] == STAR:
                todo.append(n + 1)
        stars = [n for n in seen if n < len(self.tokens) and self.tokens[n] == STAR]
        last = max(stars, default=0)
        return frozenset(n for n in seen if n >= last)

    def step(self, state: State, char: str) -> State:
        key = (state, char)
        if key not in self._steps:
            moved = set()
            for n in state:
                if n < len(self.tokens):
                    if self.tokens[n] == STAR:
                        moved.add(n)
                    elif self.tokens[n] == char:
                        moved.add(n + 1)
            self._steps[key] = self._settle(moved)
        return self._steps[key]

    def fits(self, state: State) -> bool:
        return not state.isdisjoint(self.ends)


def find_path(patterns: Sequence[str], bad: Callable[[frozenset[int]], bool]) -> str | None:
    """The shortest path for which ``bad`` is true of the patterns (by number) that it fits."""
    walkers = [_Pattern(p) for p in patterns]
    known = {c for p in patterns for c in p} - {STAR, SLASH}
    other = next(c for c in map(chr, range(ord("a"), 0x10000)) if c not in known)
    letters = [*sorted(known), other, SLASH]
    start = (tuple(w.start for w in walkers), True)  # True: a folder name has yet to begin
    seen, queue, steps = {start}, deque([(start, "")]), 0
    asked: dict[frozenset[int], bool] = {}
    while queue:
        (states, beginning), path = queue.popleft()
        if not beginning:
            fitting = frozenset(n for n, w in enumerate(walkers) if w.fits(states[n]))
            if fitting not in asked:
                asked[fitting] = bad(fitting)
            if asked[fitting]:
                return path
        for char in letters:
            if char == SLASH and beginning:
                continue
            steps += len(walkers)
            if steps > MOST_STEPS:
                raise TooTangled
            moved = tuple(w.step(s, char) for w, s in zip(walkers, states, strict=True))
            after = (moved, char == SLASH)
            if after not in seen:
                seen.add(after)
                queue.append((after, path + char))
    return None
