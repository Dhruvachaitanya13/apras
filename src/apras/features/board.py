"""The whiteboard's contents and how they arrange themselves.

The model names the things on a diagram and what links them. It never gives positions, because
models are poor at that: boxes end up on top of each other. Everything is placed here instead.
"""

from __future__ import annotations

import copy
import itertools
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

KINDS = ("box", "round", "diamond", "note", "text")
LAYOUTS = ("down", "right", "columns", "mind")
COLOURS = ("plain", "amber", "rose", "mint", "ice")
MOST_ITEMS = 80
GAP_ACROSS, GAP_ALONG, LABEL_ROOM = 36.0, 46.0, 22.0
SWEEPS = 8

Measure = Callable[[str, str], tuple[float, float]]
Point = tuple[float, float]


@dataclass
class Item:
    id: str
    text: str
    kind: str = "box"
    colour: str = "plain"
    group: str = ""
    x: float = 0.0  # the centre
    y: float = 0.0
    width: float = 120.0
    height: float = 48.0


@dataclass
class Link:
    start: str
    end: str
    label: str = ""
    bends: list[Point] = field(default_factory=list)
    arrow: bool = True


@dataclass
class Stroke:
    points: list[Point]
    colour: str = "plain"


class BoardError(ValueError):
    """A drawing that makes no sense, in words the model can act on."""


@dataclass
class Board:
    title: str = ""
    items: dict[str, Item] = field(default_factory=dict)
    links: list[Link] = field(default_factory=list)
    strokes: list[Stroke] = field(default_factory=list)
    headings: list[tuple[str, float, float]] = field(default_factory=list)  # text, centre x, y
    flow: str = ""  # "down" or "right" when the items follow each other that way
    touched: bool = False  # the user has moved or added items, so do not rearrange them

    @property
    def empty(self) -> bool:
        return not (self.items or self.strokes)

    def copy(self) -> Board:
        return copy.deepcopy(self)

    def new_id(self) -> str:
        number = 1
        while f"u{number}" in self.items:
            number += 1
        return f"u{number}"

    def remove(self, ids: Iterable[str]) -> None:
        gone = set(ids)
        for name in gone:
            self.items.pop(name, None)
        self.links = [k for k in self.links if k.start not in gone and k.end not in gone]

    def bounds(self) -> tuple[float, float, float, float]:
        """Left, top, right and bottom of everything on the board."""
        xs, ys = [], []
        for item in self.items.values():
            xs += [item.x - item.width / 2, item.x + item.width / 2]
            ys += [item.y - item.height / 2, item.y + item.height / 2]
        for points in [s.points for s in self.strokes] + [k.bends for k in self.links]:
            xs += [x for x, _ in points]
            ys += [y for _, y in points]
        for text, x, y in self.headings:
            xs += [x - 4.5 * len(text), x + 4.5 * len(text)]
            ys += [y - 14, y + 14]
        return (min(xs), min(ys), max(xs), max(ys)) if xs else (0.0, 0.0, 0.0, 0.0)

    def describe(self) -> dict[str, Any]:
        """What is on the board, for the model."""
        items = []
        for item in self.items.values():
            entry = {"id": item.id, "kind": item.kind, "text": item.text}
            if item.group:
                entry["group"] = item.group
            if item.colour != "plain":
                entry["colour"] = item.colour
            items.append(entry)
        links = [
            {"from": k.start, "to": k.end, **({"label": k.label} if k.label else {})}
            for k in self.links
        ]
        return {
            "title": self.title,
            "items": items,
            "links": links,
            "freehand_strokes": len(self.strokes),
        }

    def draw(self, data: dict[str, Any], measure: Measure) -> list[str]:
        """Apply one drawing from the model. Returns the ids that are new or changed."""
        if data.get("clear"):
            self.__init__()  # type: ignore[misc]
        self.remove(str(name) for name in data.get("remove") or [])
        for entry in data.get("unlink") or []:
            ends = (str(entry["from"]), str(entry["to"]))
            self.links = [k for k in self.links if (k.start, k.end) != ends]
        if data.get("title"):
            self.title = str(data["title"])[:90]
        changed: list[str] = []
        fresh: list[str] = []
        for entry in data.get("items") or []:
            name, text = str(entry["id"])[:40], str(entry.get("text") or "")[:400].strip()
            known = self.items.get(name)
            if known is None:
                if not text:
                    continue
                known = self.items[name] = Item(name, text)
                fresh.append(name)
            known.text = text or known.text
            known.kind = entry["kind"] if entry.get("kind") in KINDS else known.kind
            known.colour = entry["colour"] if entry.get("colour") in COLOURS else known.colour
            known.group = str(entry.get("group") or known.group)[:60]
            known.width, known.height = measure(known.text, known.kind)
            changed.append(name)
        if len(self.items) > MOST_ITEMS:
            raise BoardError(f"The board holds up to {MOST_ITEMS} items. Combine some of them.")
        for entry in data.get("links") or []:
            start, end = str(entry["from"])[:40], str(entry["to"])[:40]
            if start not in self.items or end not in self.items:
                raise BoardError(
                    f"There is no item called {start if start not in self.items else end}."
                )
            label = str(entry.get("label") or "")[:60]
            twin = next((k for k in self.links if (k.start, k.end) == (start, end)), None)
            if start == end:
                continue
            if twin is None:
                self.links.append(Link(start, end, label))
            else:
                twin.label = label or twin.label
        shape = data.get("layout")
        shape = shape if shape in LAYOUTS else ("down" if self.links else "columns")
        if self.touched:
            self._beside(fresh, shape)
        else:
            pinned = [(stroke, self._under(stroke)) for stroke in self.strokes]
            places = {name: (item.x, item.y) for name, item in self.items.items()}
            arrange(self, list(self.items), shape)
            for stroke, under in pinned:  # a circle round a box goes where the box goes
                if under is not None:
                    dx, dy = under.x - places[under.id][0], under.y - places[under.id][1]
                    stroke.points = [(x + dx, y + dy) for x, y in stroke.points]
        return changed

    def _under(self, stroke: Stroke) -> Item | None:
        """The item a freehand mark is most likely about."""
        xs, ys = [x for x, _ in stroke.points], [y for _, y in stroke.points]
        best, most = None, 0.0
        for item in self.items.values():
            wide = min(max(xs), item.x + item.width / 2) - max(min(xs), item.x - item.width / 2)
            tall = min(max(ys), item.y + item.height / 2) - max(min(ys), item.y - item.height / 2)
            shared = max(0.0, wide) * max(0.0, tall) / (item.width * item.height)
            if shared > most:
                best, most = item, shared
        return best

    def _beside(self, fresh: list[str], shape: str) -> None:
        """Put new things next to what the user has already arranged by hand."""
        if not fresh:
            return
        old = Board(items={n: i for n, i in self.items.items() if n not in fresh})
        old.strokes = self.strokes
        _, top, right, _ = old.bounds()
        headings = self.headings
        arrange(self, fresh, shape)
        new = Board(items={name: self.items[name] for name in fresh}, headings=self.headings)
        left, above, *_ = new.bounds()
        dx, dy = (right + 90 - left, top - above) if not old.empty else (0.0, 0.0)
        for name in fresh:
            self.items[name].x += dx
            self.items[name].y += dy
        for link in self.links:
            if link.start in fresh and link.end in fresh:
                link.bends = [(x + dx, y + dy) for x, y in link.bends]
        self.headings = headings + [(text, x + dx, y + dy) for text, x, y in self.headings]


def arrange(board: Board, names: list[str], shape: str) -> None:
    """Give positions to `names`, centred on the origin, and bends to the links between them."""
    chosen = set(names)
    links = [k for k in board.links if k.start in chosen and k.end in chosen]
    for link in links:
        link.bends, link.arrow = [], shape != "mind"
    board.headings = []
    items = {name: board.items[name] for name in names}
    if not items:
        return
    board.flow = shape if shape in ("down", "right") else ""
    if shape == "columns":
        board.headings = _columns(list(items.values()))
    elif shape == "mind" and links:
        _mind(items, links)
    else:
        _layers(items, links, across=shape == "right")
    part = Board(items=items, links=links, headings=board.headings)
    left, top, right, bottom = part.bounds()
    dx, dy = -(left + right) / 2, -(top + bottom) / 2
    for item in items.values():
        item.x += dx
        item.y += dy
    for link in links:
        link.bends = [(x + dx, y + dy) for x, y in link.bends]
    board.headings = [(text, x + dx, y + dy) for text, x, y in board.headings]


# Columns


def _columns(items: list[Item]) -> list[tuple[str, float, float]]:
    groups: dict[str, list[Item]] = {}
    for item in items:
        groups.setdefault(item.group, []).append(item)
    headings: list[tuple[str, float, float]] = []
    if set(groups) == {""}:  # loose notes: a tidy grid
        count = max(1, min(4, round(len(items) ** 0.5 + 0.2)))
        stacks = [items[index::count] for index in range(count)]
    else:
        stacks = list(groups.values())
    left = 0.0
    for heading, stack in zip(
        groups if len(groups) == len(stacks) else [""] * len(stacks), stacks, strict=True
    ):
        width = max(150.0, *(item.width for item in stack), 9.0 * len(heading))
        down = 0.0
        if heading:
            headings.append((heading, left + width / 2, -30.0))
        for item in stack:
            item.width = width if item.kind != "text" else item.width
            item.x, item.y = left + width / 2, down + item.height / 2
            down += item.height + 16
        left += width + 34
    return headings


# Mind map


def _mind(items: dict[str, Item], links: list[Link]) -> None:
    """The first item in the middle, with its branches to the right and then the left."""
    near: dict[str, list[str]] = defaultdict(list)
    for link in links:
        near[link.start].append(link.end)
        near[link.end].append(link.start)
    pointed_at = {link.end for link in links}
    root = max((n for n in items if n not in pointed_at), key=lambda n: len(near[n]), default="")
    root = root or next(iter(items))
    children: dict[str, list[str]] = defaultdict(list)
    seen, queue = {root}, [root]
    while queue:
        name = queue.pop(0)
        for other in near[name]:
            if other not in seen:
                seen.add(other)
                children[name].append(other)
                queue.append(other)
    children[root] += [name for name in items if name not in seen]

    def tall(name: str) -> float:
        inner = sum(tall(child) for child in children[name]) + 16 * (len(children[name]) - 1)
        return max(items[name].height, inner)

    def place(name: str, edge: float, middle: float, side: int) -> None:
        item = items[name]
        item.x, item.y = edge + side * item.width / 2, middle
        far = edge + side * (item.width + 64)
        spread(children[name], far, middle, side)

    def spread(names: list[str], edge: float, middle: float, side: int) -> None:
        y = middle - (sum(tall(name) for name in names) + 16 * (len(names) - 1)) / 2
        for name in names:
            place(name, edge, y + tall(name) / 2, side)
            y += tall(name) + 16

    centre, branches = items[root], children[root]
    centre.x = centre.y = 0.0
    half = (len(branches) + 1) // 2 if len(branches) > 3 else len(branches)
    spread(branches[:half], centre.width / 2 + 80, 0.0, 1)
    spread(branches[half:], -centre.width / 2 - 80, 0.0, -1)


# Flow charts: ranks, then order, then exact places


@dataclass(eq=False)
class _Node:
    name: str  # empty for a bend in a long link
    wide: float  # across the flow
    deep: float  # along the flow
    rank: int = 0
    at: float = 0.0


def _layers(items: dict[str, Item], links: list[Link], across: bool) -> None:
    """Rows of boxes with every link pointing the same way and as few crossings as possible."""
    nodes = {
        name: _Node(name, *((i.height, i.width) if across else (i.width, i.height)))
        for name, i in items.items()
    }
    forward = _acyclic(list(items), links)
    for name, rank in _ranks(list(items), forward).items():
        nodes[name].rank = rank
    rows: dict[int, list[_Node]] = defaultdict(list)
    for name in _reading_order(list(items), forward):
        rows[nodes[name].rank].append(nodes[name])

    # A link that skips rows gets a bend in each one, which keeps it from running through boxes.
    above: dict[int, list[_Node]] = defaultdict(list)
    below: dict[int, list[_Node]] = defaultdict(list)
    routes: list[tuple[Link, bool, list[_Node]]] = []
    for link, start, end in forward:
        chain = [nodes[start]]
        for rank in range(nodes[start].rank + 1, nodes[end].rank):
            bend = _Node("", 14.0, 0.0, rank)
            rows[rank].append(bend)
            chain.append(bend)
        chain.append(nodes[end])
        for upper, lower in itertools.pairwise(chain):
            below[id(upper)].append(lower)
            above[id(lower)].append(upper)
        routes.append((link, start != link.start, chain[1:-1]))

    ordered = _order([rows[rank] for rank in sorted(rows)], above, below)
    _places(ordered, above, below)

    labelled = {id(nodes[a]) for k, a, b in forward if k.label} | {
        id(nodes[b]) for k, a, b in forward if k.label
    }
    along = 0.0
    depth: dict[int, float] = {}
    for row in ordered:
        deep = max(node.deep for node in row)
        depth[row[0].rank] = along + deep / 2
        roomy = any(id(node) in labelled for node in row)
        along += deep + GAP_ALONG + (LABEL_ROOM * (2.6 if across else 1) if roomy else 0)
    for name, node in nodes.items():
        spot = (depth[node.rank], node.at) if across else (node.at, depth[node.rank])
        items[name].x, items[name].y = spot
    for link, reversed_, bends in routes:
        points = [(depth[b.rank], b.at) if across else (b.at, depth[b.rank]) for b in bends]
        link.bends = points[::-1] if reversed_ else points


Edge = tuple[Link, str, str]


def _acyclic(names: list[str], links: list[Link]) -> list[Edge]:
    """Every link as (link, from, to), turning round the ones that would close a loop."""
    out: dict[str, list[Link]] = defaultdict(list)
    for link in links:
        out[link.start].append(link)
    state: dict[str, int] = {}
    result: list[Edge] = []
    pointed_at = {link.end for link in links}
    for first in [n for n in names if n not in pointed_at] + names:
        if first in state:
            continue
        state[first] = 1
        stack = [(first, iter(out[first]))]
        while stack:
            name, rest = stack[-1]
            onward = next(rest, None)
            if onward is None:
                state[name] = 2
                stack.pop()
                continue
            link = onward
            if state.get(link.end) == 1:
                result.append((link, link.end, link.start))
            else:
                result.append((link, link.start, link.end))
                if link.end not in state:
                    state[link.end] = 1
                    stack.append((link.end, iter(out[link.end])))
    return result


def _ranks(names: list[str], edges: list[Edge]) -> dict[str, int]:
    """The longest way from a start. Items that only lead somewhere sit just above it."""
    into: dict[str, list[str]] = defaultdict(list)
    out: dict[str, list[str]] = defaultdict(list)
    for _, start, end in edges:
        into[end].append(start)
        out[start].append(end)
    waiting = {name: len(into[name]) for name in names}
    ready = [name for name in names if not waiting[name]]
    rank = dict.fromkeys(names, 0)
    while ready:
        name = ready.pop(0)
        for other in out[name]:
            rank[other] = max(rank[other], rank[name] + 1)
            waiting[other] -= 1
            if not waiting[other]:
                ready.append(other)
    for name in names:
        if not into[name] and out[name]:
            rank[name] = min(rank[other] for other in out[name]) - 1
    return rank


def _reading_order(names: list[str], edges: list[Edge]) -> list[str]:
    """Depth first, so that branches start out beside each other."""
    out: dict[str, list[str]] = defaultdict(list)
    for _, start, end in edges:
        out[start].append(end)
    pointed_at = {end for _, _, end in edges}
    order: list[str] = []
    seen: set[str] = set()
    stack = [n for n in names if n not in pointed_at][::-1]
    while stack:
        name = stack.pop()
        if name not in seen:
            seen.add(name)
            order.append(name)
            stack += out[name][::-1]
    return order + [name for name in names if name not in seen]


def _crossings(rows: list[list[_Node]], below: dict[int, list[_Node]]) -> int:
    total = 0
    for row, following in itertools.pairwise(rows):
        place = {id(node): index for index, node in enumerate(following)}
        ends = [
            (index, place[id(other)])
            for index, node in enumerate(row)
            for other in below[id(node)]
            if id(other) in place
        ]
        total += sum(
            (a - c) * (b - d) < 0 for i, (a, b) in enumerate(ends) for c, d in ends[i + 1 :]
        )
    return total


def _order(
    rows: list[list[_Node]], above: dict[int, list[_Node]], below: dict[int, list[_Node]]
) -> list[list[_Node]]:
    """Sort each row by the middle of its neighbours, down and up again, and keep the best."""
    best, fewest = [list(row) for row in rows], _crossings(rows, below)
    for sweep in range(SWEEPS):
        if not fewest:
            break
        down = sweep % 2 == 0
        near = above if down else below
        for index in range(1, len(rows)) if down else range(len(rows) - 2, -1, -1):
            other = rows[index - 1 if down else index + 1]
            place = {id(node): at for at, node in enumerate(other)}
            now = {id(node): at for at, node in enumerate(rows[index])}

            def middle(node: _Node, near: Any = near, place: Any = place, now: Any = now) -> float:
                spots = sorted(place[id(n)] for n in near[id(node)] if id(n) in place)
                if not spots:
                    return float(now[id(node)])
                half = len(spots) // 2
                return float(spots[half] if len(spots) % 2 else sum(spots[half - 1 : half + 1]) / 2)

            rows[index].sort(key=middle)
        count = _crossings(rows, below)
        if count < fewest:
            best, fewest = [list(row) for row in rows], count
    return best


def _places(
    rows: list[list[_Node]], above: dict[int, list[_Node]], below: dict[int, list[_Node]]
) -> None:
    """Pull every node towards its neighbours without letting two in a row touch."""
    for row in rows:
        _settle(row, [0.0] * len(row))
    for sweep in range(24):
        near = above if sweep % 2 == 0 else below
        both = sweep >= 16
        for row in rows if sweep % 2 == 0 else rows[::-1]:
            wanted = []
            for node in row:
                others = near[id(node)] + ((below if near is above else above)[id(node)] * both)
                wanted.append(sum(n.at for n in others) / len(others) if others else node.at)
            _settle(row, wanted)
    _straighten(rows, above, below)


def _main(near: list[_Node]) -> _Node:
    """The neighbour to line up with: the first one named, or the middle of three or more."""
    if len(near) < 3:
        return near[0]
    return sorted(near, key=lambda node: node.at)[len(near) // 2]


def _straighten(
    rows: list[list[_Node]], above: dict[int, list[_Node]], below: dict[int, list[_Node]]
) -> None:
    """Line up each run of first links, so that the main path through a chart is one line."""
    row_of = {id(node): row for row in rows for node in row}
    runs: list[list[_Node]] = []
    used: set[int] = set()
    for row in rows:
        for first in row:
            run = [first]
            while below[id(run[-1])]:
                following = _main(below[id(run[-1])])
                if _main(above[id(following)]) is not run[-1] or id(following) in used:
                    break
                run.append(following)
            if id(first) not in used and len(run) > 1:
                runs.append(run)
                used |= {id(n) for n in run}
    for run in sorted(runs, key=len, reverse=True):
        part: list[_Node] = []
        low, high = float("-inf"), float("inf")
        ends: list[_Node | None] = [*run, None]
        for node in ends:
            least, most = _room(node, row_of[id(node)]) if node else (float("inf"), 0.0)
            if max(low, least) > min(high, most) + 0.01:  # this one cannot join the line
                middle = sorted(n.at for n in part)[len(part) // 2] if part else 0.0
                for member in part:
                    member.at = min(high, max(low, middle))
                part, low, high = [], float("-inf"), float("inf")
            if node:
                part.append(node)
                low, high = max(low, least), min(high, most)


def _room(node: _Node, row: list[_Node]) -> tuple[float, float]:
    """How far a node can move before it gets too close to its neighbours."""
    place, low, high = row.index(node), float("-inf"), float("inf")
    if place:
        other = row[place - 1]
        low = other.at + (other.wide + node.wide) / 2 + GAP_ACROSS
    if place + 1 < len(row):
        other = row[place + 1]
        high = other.at - (other.wide + node.wide) / 2 - GAP_ACROSS
    return low, high


def _settle(row: list[_Node], wanted: list[float]) -> None:
    """The closest places to `wanted` that keep the order and the gaps (isotonic regression)."""
    offsets, run = [], 0.0
    for index, node in enumerate(row):
        if index:
            run += (row[index - 1].wide + node.wide) / 2 + GAP_ACROSS
        offsets.append(run)
    blocks: list[tuple[float, float]] = []  # value, weight
    for node, want, offset in zip(row, wanted, offsets, strict=True):
        value, weight = want - offset, 1.0 if node.name else 2.0
        while blocks and blocks[-1][0] > value:
            other, heavy = blocks.pop()
            value = (value * weight + other * heavy) / (weight + heavy)
            weight += heavy
        blocks.append((value, weight))
    index, used = 0, 0.0
    for node, offset in zip(row, offsets, strict=True):
        node.at = blocks[index][0] + offset
        used += 1.0 if node.name else 2.0
        if used >= blocks[index][1] - 1e-6:
            index, used = index + 1, 0.0
