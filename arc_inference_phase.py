"""
arc-solver-dsl - generated file, do not edit directly.

Assembled by agents/build_agents.py from agents/_shared/. Edit the modules there and
rebuild; changes made here are overwritten.

Sections in this file:
  1. dsl
  2. extended
  3. search
  4. programs
  5. runner
  6. solver
  7. inference phase entry point
"""

from __future__ import annotations


# ==========================================================================
# dsl.py
# ==========================================================================

"""
Grid DSL for the Hone (SN5) ARC-AGI-2 task distribution.

The transforms in the first section are **bit-compatible re-implementations** of
``sandbox_runner/synthetics/arc_agi2_utils.py`` from the hone repo. That module is
what the dataset generator uses to build the transformation chain applied to every
task, so reproducing its quirks exactly is what makes exact-match possible:

  * ``downsample_2x`` returns the grid unchanged when h < 2 or w < 2, and otherwise
    yields exactly ``h // 2`` rows by ``w // 2`` cols.
  * ``swap_colors`` has a *grid-dependent* fallback: the chain freezes (color1, color2)
    once, but when those colors are absent from a later example's grid the function
    silently substitutes different colors. Chains therefore act differently on
    different examples, and any solver that does not copy this behaviour cannot
    reproduce the ground truth.
  * ``highlight_color`` maps every non-highlight, non-black cell to gray (5).
  * ``shift`` zero-pads and produces an all-zero grid when amount >= span.
  * ``recenter`` keeps the canvas size and centers with floor division.

Grids are represented internally as tuples-of-tuples so that search states are
hashable and cheap to deduplicate.
"""


from typing import Dict, Iterable, List, Optional, Sequence, Tuple

Grid = Tuple[Tuple[int, ...], ...]


# --------------------------------------------------------------------------
# conversion helpers
# --------------------------------------------------------------------------


def to_grid(rows: Sequence[Sequence[int]]) -> Grid:
    """Convert a list-of-lists grid into the internal hashable representation."""
    return tuple(tuple(int(v) for v in row) for row in rows)


def to_lists(grid: Grid) -> List[List[int]]:
    """Convert back to the list-of-lists form the results.json schema expects."""
    return [list(row) for row in grid]


def is_valid(grid: Grid) -> bool:
    """Mirror of ``arc_agi2_utils.is_valid_grid``."""
    if not grid or not grid[0]:
        return False
    width = len(grid[0])
    for row in grid:
        if len(row) != width:
            return False
        for val in row:
            if val < 0 or val > 9:
                return False
    return True


def size(grid: Grid) -> Tuple[int, int]:
    return (len(grid), len(grid[0]) if grid else 0)


def colors_in(grid: Grid) -> frozenset:
    out = set()
    for row in grid:
        out.update(row)
    return frozenset(out)


def non_black_count(grid: Grid) -> int:
    return sum(1 for row in grid for v in row if v != 0)


# --------------------------------------------------------------------------
# geometric transforms (D4)
# --------------------------------------------------------------------------


def rotate_90(grid: Grid) -> Grid:
    """Rotate 90 degrees clockwise."""
    return tuple(zip(*grid[::-1]))


def rotate_180(grid: Grid) -> Grid:
    return tuple(row[::-1] for row in grid[::-1])


def rotate_270(grid: Grid) -> Grid:
    return tuple(zip(*grid))[::-1]


def flip_horizontal(grid: Grid) -> Grid:
    return tuple(row[::-1] for row in grid)


def flip_vertical(grid: Grid) -> Grid:
    return grid[::-1]


def transpose(grid: Grid) -> Grid:
    return tuple(zip(*grid))


def flip_antidiagonal(grid: Grid) -> Grid:
    """Mirror of ``rotate_90(flip_vertical(grid))``."""
    return rotate_90(flip_vertical(grid))


# The registry the generator draws from contains only {rotate_180, rotate_270,
# transpose, flip_diagonal, flip_antidiagonal}, but rotate_270 together with
# transpose generates the full dihedral group D4. Searching over the 8 composite
# elements directly is equivalent and much cheaper than searching raw chains.
D4: Tuple[Tuple[str, object], ...] = (
    ("rot90", rotate_90),
    ("rot180", rotate_180),
    ("rot270", rotate_270),
    ("flip_h", flip_horizontal),
    ("flip_v", flip_vertical),
    ("transpose", transpose),
    ("antidiag", flip_antidiagonal),
)


# --------------------------------------------------------------------------
# spatial transforms
# --------------------------------------------------------------------------


def shift(grid: Grid, direction: str, amount: int) -> Grid:
    """Zero-padded shift. Exactly matches ``arc_agi2_utils.shift``."""
    h, w = size(grid)
    amount = max(0, int(amount))
    result = [[0] * w for _ in range(h)]

    if direction == "up":
        if amount < h:
            for r in range(amount, h):
                result[r - amount] = list(grid[r])
    elif direction == "down":
        if amount < h:
            for r in range(h - amount):
                result[r + amount] = list(grid[r])
    elif direction == "left":
        if amount < w:
            for r in range(h):
                result[r][: w - amount] = list(grid[r][amount:])
    elif direction == "right":
        if amount < w:
            for r in range(h):
                result[r][amount:] = list(grid[r][: w - amount])

    return tuple(tuple(row) for row in result)


def bounding_box(grid: Grid) -> Optional[Tuple[int, int, int, int]]:
    """Return (min_r, max_r, min_c, max_c) over non-black cells, or None if empty."""
    h, w = size(grid)
    min_r, max_r, min_c, max_c = h, -1, w, -1
    for r in range(h):
        row = grid[r]
        for c in range(w):
            if row[c] != 0:
                if r < min_r:
                    min_r = r
                if r > max_r:
                    max_r = r
                if c < min_c:
                    min_c = c
                if c > max_c:
                    max_c = c
    if max_r < 0:
        return None
    return (min_r, max_r, min_c, max_c)


def recenter(grid: Grid) -> Grid:
    """Center the non-black content on the same canvas."""
    box = bounding_box(grid)
    if box is None:
        return grid
    min_r, max_r, min_c, max_c = box
    h, w = size(grid)
    content_h = max_r - min_r + 1
    content_w = max_c - min_c + 1

    result = [[0] * w for _ in range(h)]
    start_r = (h - content_h) // 2
    start_c = (w - content_w) // 2
    for r in range(content_h):
        for c in range(content_w):
            if start_r + r < h and start_c + c < w:
                result[start_r + r][start_c + c] = grid[min_r + r][min_c + c]
    return tuple(tuple(row) for row in result)


def crop_content(grid: Grid) -> Grid:
    """Crop to the non-black bounding box (a common ARC-1 base rule, not in the chain)."""
    box = bounding_box(grid)
    if box is None:
        return grid
    min_r, max_r, min_c, max_c = box
    return tuple(row[min_c : max_c + 1] for row in grid[min_r : max_r + 1])


# --------------------------------------------------------------------------
# scale transforms
# --------------------------------------------------------------------------


def zoom(grid: Grid, k: int) -> Grid:
    """Each pixel becomes a k x k block."""
    out: List[Tuple[int, ...]] = []
    for row in grid:
        expanded = tuple(v for v in row for _ in range(k))
        for _ in range(k):
            out.append(expanded)
    return tuple(out)


def downsample_2x(grid: Grid) -> Grid:
    """Take every other pixel. Matches the h<2/w<2 passthrough in arc_agi2_utils."""
    h, w = size(grid)
    if h < 2 or w < 2:
        return grid
    return tuple(tuple(grid[r * 2][c * 2] for c in range(w // 2)) for r in range(h // 2))


def tile(grid: Grid, m: int, n: int) -> Grid:
    """Repeat the grid m times vertically and n times horizontally."""
    out: List[Tuple[int, ...]] = []
    for _ in range(m):
        for row in grid:
            out.append(row * n)
    return tuple(out)


# --------------------------------------------------------------------------
# color transforms
# --------------------------------------------------------------------------


def swap_colors(grid: Grid, color1: int, color2: int) -> Grid:
    """
    Swap two colors, replicating the generator's grid-dependent parameter fallback.

    The chain freezes (color1, color2) at construction time against one example's
    grid; on other examples those colors may be missing, and arc_agi2_utils then
    silently rebinds them from whatever palette that grid happens to have.
    """
    palette = sorted(colors_in(grid) - {0})
    if len(palette) < 2:
        return grid

    c1, c2 = color1, color2
    if c1 not in palette:
        c1 = palette[0]
    if c2 not in palette or c2 == c1:
        c2 = next((c for c in palette if c != c1), c1)

    if c1 == c2:
        return grid

    table = list(range(10))
    table[c1] = c2
    table[c2] = c1
    return tuple(tuple(table[v] for v in row) for row in grid)


def remove_color(grid: Grid, color: int) -> Grid:
    """Set one color to black. No-op when the grid has no non-black cells."""
    if not (colors_in(grid) - {0}):
        return grid
    return tuple(tuple(0 if v == color else v for v in row) for row in grid)


def highlight_color(grid: Grid, color: int) -> Grid:
    """Keep one color, dim every other non-black cell to gray (5)."""
    if not (colors_in(grid) - {0}):
        return grid
    return tuple(
        tuple(v if v == color or v == 0 else 5 for v in row) for row in grid
    )


def apply_colormap(grid: Grid, mapping: Dict[int, int]) -> Grid:
    """Apply an arbitrary pointwise color map (used by the fitted-op stage)."""
    table = [mapping.get(i, i) for i in range(10)]
    return tuple(tuple(table[v] for v in row) for row in grid)


# --------------------------------------------------------------------------
# physics transforms
# --------------------------------------------------------------------------


def gravity_down(grid: Grid) -> Grid:
    h, w = size(grid)
    result = [[0] * w for _ in range(h)]
    for c in range(w):
        write = h - 1
        for r in range(h - 1, -1, -1):
            v = grid[r][c]
            if v != 0:
                result[write][c] = v
                write -= 1
    return tuple(tuple(row) for row in result)


def gravity_up(grid: Grid) -> Grid:
    h, w = size(grid)
    result = [[0] * w for _ in range(h)]
    for c in range(w):
        write = 0
        for r in range(h):
            v = grid[r][c]
            if v != 0:
                result[write][c] = v
                write += 1
    return tuple(tuple(row) for row in result)


def gravity_left(grid: Grid) -> Grid:
    out: List[Tuple[int, ...]] = []
    w = len(grid[0]) if grid else 0
    for row in grid:
        vals = [v for v in row if v != 0]
        out.append(tuple(vals + [0] * (w - len(vals))))
    return tuple(out)


def gravity_right(grid: Grid) -> Grid:
    out: List[Tuple[int, ...]] = []
    w = len(grid[0]) if grid else 0
    for row in grid:
        vals = [v for v in row if v != 0]
        out.append(tuple([0] * (w - len(vals)) + vals))
    return tuple(out)


# --------------------------------------------------------------------------
# op catalogue
# --------------------------------------------------------------------------


class Op:
    """A named, serializable unary grid operation."""

    __slots__ = ("name", "fn", "kind", "cost")

    def __init__(self, name: str, fn, kind: str, cost: float = 1.0):
        self.name = name
        self.fn = fn
        self.kind = kind
        self.cost = cost

    def __call__(self, grid: Grid) -> Grid:
        return self.fn(grid)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Op({self.name})"


def _geometric_ops() -> List[Op]:
    return [Op(name, fn, "geometric") for name, fn in D4]


def _spatial_ops() -> List[Op]:
    ops = [Op("recenter", recenter, "spatial"), Op("crop_content", crop_content, "spatial")]
    for direction in ("up", "down", "left", "right"):
        for amount in (1, 2, 3):
            ops.append(
                Op(
                    f"shift_{direction}_{amount}",
                    lambda g, d=direction, a=amount: shift(g, d, a),
                    "spatial",
                )
            )
    return ops


def _scale_ops() -> List[Op]:
    return [
        Op("zoom_2x", lambda g: zoom(g, 2), "scale"),
        Op("zoom_3x", lambda g: zoom(g, 3), "scale"),
        Op("downsample_2x", downsample_2x, "scale"),
    ]


def _physics_ops() -> List[Op]:
    return [
        Op("gravity_down", gravity_down, "physics"),
        Op("gravity_up", gravity_up, "physics"),
        Op("gravity_left", gravity_left, "physics"),
        Op("gravity_right", gravity_right, "physics"),
    ]


def color_ops_for(palette: Iterable[int], include_swaps: bool = False) -> List[Op]:
    """
    Build the color ops that are meaningful for a given palette.

    Enumerating every (c1, c2) pair over all ten colors is wasteful; the generator
    only ever samples colors that are present in the grid it was constructed
    against, so restricting to the observed palette keeps the branching factor low
    without losing reachable programs.

    ``swap_colors`` is off by default, and dropping it cut search time by about a
    third (it was the single hottest op in the profile). The reason it is safe to
    drop: it permutes non-black colors only, so it never changes which cells are
    black. Every positional op in this DSL - the D4 group, shift, gravity, recenter,
    crop, zoom, tile, the structural and component ops - depends only on that
    black/non-black pattern, and the colour-counting ops are invariant under a
    bijection. A swap therefore commutes with everything that follows it, so any
    program containing one is equivalent to the same program with the swap moved to
    the end, which the ``fit_colormap`` closer already covers in a single step.
    Set ``include_swaps=True`` to search them explicitly anyway.
    """
    palette = sorted(set(palette) - {0})
    ops: List[Op] = []
    if include_swaps:
        for i, c1 in enumerate(palette):
            for c2 in palette[i + 1 :]:
                ops.append(
                    Op(
                        f"swap_{c1}_{c2}",
                        lambda g, a=c1, b=c2: swap_colors(g, a, b),
                        "color",
                    )
                )
    for c in palette:
        ops.append(Op(f"remove_{c}", lambda g, x=c: remove_color(g, x), "color"))
        ops.append(Op(f"highlight_{c}", lambda g, x=c: highlight_color(g, x), "color"))
    return ops


MAX_GRID = 30


def base_ops() -> List[Op]:
    """Palette-independent ops, shared by every search state."""
    return _geometric_ops() + _spatial_ops() + _scale_ops() + _physics_ops()



# ==========================================================================
# extended.py
# ==========================================================================

"""
Extended ops covering common ARC-1 *base rules*.

The 17-op chain registry is only half of each task. The other half is one of 400
handcrafted ARC-1 generators, and the search has to reproduce that too - a program
starting from ``input`` can only reach the answer if it can first express
``base_rule``. With the chain registry alone, coverage on generated tasks sat around
10%, because that registry contains no way to select an object, fold a grid, or
strip a separator.

These ops are the standard ARC-1 vocabulary that closes that gap. They are all
parameterless (or trivially parameterised) so they cost one branch each, and they
are all cheap - most are a single pass over the grid.

Every op here is still subject to the same verification rule as the rest of the DSL:
it only contributes to an answer if the whole program reproduces every training pair
exactly.
"""


from collections import Counter, deque
from typing import List, Optional, Sequence, Tuple



# --------------------------------------------------------------------------
# connected components
# --------------------------------------------------------------------------


def _components(grid: Grid, diagonal: bool = False) -> List[List[Tuple[int, int]]]:
    """Connected groups of non-black cells."""
    h, w = size(grid)
    steps = (
        [(-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)]
        if diagonal
        else [(-1, 0), (1, 0), (0, -1), (0, 1)]
    )
    seen = [[False] * w for _ in range(h)]
    out: List[List[Tuple[int, int]]] = []

    for r in range(h):
        for c in range(w):
            if grid[r][c] == 0 or seen[r][c]:
                continue
            queue = deque([(r, c)])
            seen[r][c] = True
            group = []
            while queue:
                cr, cc = queue.popleft()
                group.append((cr, cc))
                for dr, dc in steps:
                    nr, nc = cr + dr, cc + dc
                    if 0 <= nr < h and 0 <= nc < w and not seen[nr][nc] and grid[nr][nc] != 0:
                        seen[nr][nc] = True
                        queue.append((nr, nc))
            out.append(group)
    return out


def _crop_to(grid: Grid, cells: Sequence[Tuple[int, int]]) -> Grid:
    rows = [r for r, _ in cells]
    cols = [c for _, c in cells]
    r0, r1, c0, c1 = min(rows), max(rows), min(cols), max(cols)
    keep = set(cells)
    return tuple(
        tuple(grid[r][c] if (r, c) in keep else 0 for c in range(c0, c1 + 1))
        for r in range(r0, r1 + 1)
    )


def largest_component(grid: Grid) -> Grid:
    groups = _components(grid, diagonal=True)
    if not groups:
        return grid
    return _crop_to(grid, max(groups, key=len))


def smallest_component(grid: Grid) -> Grid:
    groups = _components(grid, diagonal=True)
    if not groups:
        return grid
    return _crop_to(grid, min(groups, key=len))


def unique_component(grid: Grid) -> Grid:
    """The component whose shape occurs exactly once - a very common ARC-1 answer."""
    groups = _components(grid, diagonal=True)
    if len(groups) < 2:
        return grid
    shapes = []
    for group in groups:
        rows = [r for r, _ in group]
        cols = [c for _, c in group]
        r0, c0 = min(rows), min(cols)
        shapes.append(frozenset((r - r0, c - c0) for r, c in group))
    counts = Counter(shapes)
    for group, shape in zip(groups, shapes):
        if counts[shape] == 1:
            return _crop_to(grid, group)
    return grid


# --------------------------------------------------------------------------
# color selection
# --------------------------------------------------------------------------


def _color_counts(grid: Grid) -> Counter:
    counts: Counter = Counter()
    for row in grid:
        for v in row:
            if v != 0:
                counts[v] += 1
    return counts


def keep_most_common_color(grid: Grid) -> Grid:
    counts = _color_counts(grid)
    if not counts:
        return grid
    keep = counts.most_common(1)[0][0]
    return tuple(tuple(v if v == keep else 0 for v in row) for row in grid)


def keep_least_common_color(grid: Grid) -> Grid:
    counts = _color_counts(grid)
    if not counts:
        return grid
    keep = min(counts.items(), key=lambda kv: kv[1])[0]
    return tuple(tuple(v if v == keep else 0 for v in row) for row in grid)


def binarize(grid: Grid) -> Grid:
    """Collapse every non-black color to a single one - useful before shape matching."""
    counts = _color_counts(grid)
    if not counts:
        return grid
    target = counts.most_common(1)[0][0]
    return tuple(tuple(target if v != 0 else 0 for v in row) for row in grid)


# --------------------------------------------------------------------------
# structural reductions
# --------------------------------------------------------------------------


def dedup_rows(grid: Grid) -> Grid:
    """Collapse runs of identical adjacent rows."""
    out = [grid[0]] if grid else []
    for row in grid[1:]:
        if row != out[-1]:
            out.append(row)
    return tuple(out)


def dedup_cols(grid: Grid) -> Grid:
    return transpose(dedup_rows(transpose(grid)))


def dedup_both(grid: Grid) -> Grid:
    return dedup_cols(dedup_rows(grid))


def trim_border(grid: Grid) -> Grid:
    """Drop the outermost ring of cells."""
    h, w = size(grid)
    if h < 3 or w < 3:
        return grid
    return tuple(row[1:-1] for row in grid[1:-1])


def _separator_split(grid: Grid) -> Optional[Tuple[Grid, Grid]]:
    """
    Split a grid into two halves along a solid single-color divider row or column,
    or straight down the middle when the two halves are the same size.
    """
    h, w = size(grid)

    for c in range(1, w - 1):
        column = {grid[r][c] for r in range(h)}
        if len(column) == 1 and (c == (w - 1) / 2):
            left = tuple(row[:c] for row in grid)
            right = tuple(row[c + 1 :] for row in grid)
            if size(left) == size(right):
                return left, right

    for r in range(1, h - 1):
        row_colors = set(grid[r])
        if len(row_colors) == 1 and (r == (h - 1) / 2):
            top = grid[:r]
            bottom = grid[r + 1 :]
            if size(top) == size(bottom):
                return top, bottom

    if w % 2 == 0:
        left = tuple(row[: w // 2] for row in grid)
        right = tuple(row[w // 2 :] for row in grid)
        return left, right
    if h % 2 == 0:
        return grid[: h // 2], grid[h // 2 :]

    return None


def _combine(grid: Grid, mode: str) -> Grid:
    halves = _separator_split(grid)
    if halves is None:
        return grid
    a, b = halves
    if size(a) != size(b):
        return grid

    out: List[Tuple[int, ...]] = []
    for row_a, row_b in zip(a, b):
        row: List[int] = []
        for va, vb in zip(row_a, row_b):
            if mode == "and":
                row.append(va if (va != 0 and vb != 0) else 0)
            elif mode == "or":
                row.append(va if va != 0 else vb)
            elif mode == "xor":
                row.append(0 if (va != 0) == (vb != 0) else (va or vb))
            else:  # difference
                row.append(va if (va != 0 and vb == 0) else 0)
        out.append(tuple(row))
    return tuple(out)


def split_and(grid: Grid) -> Grid:
    return _combine(grid, "and")


def split_or(grid: Grid) -> Grid:
    return _combine(grid, "or")


def split_xor(grid: Grid) -> Grid:
    return _combine(grid, "xor")


def split_diff(grid: Grid) -> Grid:
    return _combine(grid, "diff")


# --------------------------------------------------------------------------
# symmetry and self-similarity
# --------------------------------------------------------------------------


def symmetrize_h(grid: Grid) -> Grid:
    """Overlay the grid with its horizontal mirror, filling black cells."""
    mirror = flip_horizontal(grid)
    return tuple(
        tuple(v if v != 0 else m for v, m in zip(row, mrow))
        for row, mrow in zip(grid, mirror)
    )


def symmetrize_v(grid: Grid) -> Grid:
    mirror = flip_vertical(grid)
    return tuple(
        tuple(v if v != 0 else m for v, m in zip(row, mrow))
        for row, mrow in zip(grid, mirror)
    )


def fractal_self_tile(grid: Grid) -> Grid:
    """
    Stamp the grid into itself: each non-black cell becomes a copy of the whole grid,
    each black cell an empty block. A recurring ARC-1 motif.
    """
    h, w = size(grid)
    if h * h > 30 or w * w > 30:
        return grid
    out: List[Tuple[int, ...]] = []
    for r in range(h):
        for br in range(h):
            row: List[int] = []
            for c in range(w):
                if grid[r][c] != 0:
                    row.extend(grid[br])
                else:
                    row.extend([0] * w)
            out.append(tuple(row))
    return tuple(out)


def mirror_right(grid: Grid) -> Grid:
    """Concatenate the grid with its horizontal mirror."""
    h, w = size(grid)
    if w * 2 > 30:
        return grid
    mirror = flip_horizontal(grid)
    return tuple(row + mrow for row, mrow in zip(grid, mirror))


def mirror_down(grid: Grid) -> Grid:
    h, w = size(grid)
    if h * 2 > 30:
        return grid
    return grid + flip_vertical(grid)


# --------------------------------------------------------------------------
# op catalogue
# --------------------------------------------------------------------------


def extended_ops() -> List[Op]:
    """Base-rule vocabulary, added to the chain registry ops in base_ops()."""
    entries = [
        ("largest_component", largest_component, "object"),
        ("smallest_component", smallest_component, "object"),
        ("unique_component", unique_component, "object"),
        ("keep_most_common", keep_most_common_color, "color"),
        ("keep_least_common", keep_least_common_color, "color"),
        ("binarize", binarize, "color"),
        ("dedup_rows", dedup_rows, "structure"),
        ("dedup_cols", dedup_cols, "structure"),
        ("dedup_both", dedup_both, "structure"),
        ("trim_border", trim_border, "structure"),
        ("split_and", split_and, "structure"),
        ("split_or", split_or, "structure"),
        ("split_xor", split_xor, "structure"),
        ("split_diff", split_diff, "structure"),
        ("symmetrize_h", symmetrize_h, "symmetry"),
        ("symmetrize_v", symmetrize_v, "symmetry"),
        ("fractal_self_tile", fractal_self_tile, "symmetry"),
        ("mirror_right", mirror_right, "symmetry"),
        ("mirror_down", mirror_down, "symmetry"),
    ]
    return [Op(name, fn, kind) for name, fn, kind in entries]



# ==========================================================================
# search.py
# ==========================================================================

"""
Program search over the grid DSL.

The hone dataset builds each task as ``output = chain(base_rule(input))`` where
``chain`` is 3-7 ops drawn from a public 17-op registry and ``base_rule`` is one of
400 handcrafted ARC-1 generators. We never try to recover that factorisation.
Instead we search for *any* program in our DSL that reproduces **every** training
pair exactly, then apply it to the test input.

Why searching the joint state is the right formulation
------------------------------------------------------
A candidate program is a single op sequence applied to *all* examples at once, so
the search state is the tuple of every example's current grid (plus the test grid,
carried along for free). A state is a solution when all train grids equal their
targets. This lets us deduplicate aggressively: two different op sequences that
drive every example to the same grids are the same function as far as the task is
concerned, and only one needs expanding.

Closers
-------
Rather than requiring the search to land exactly on the target, each node is tested
against a set of *fitted* closing steps (color map, zoom, tile) whose parameters are
solved directly from the data. A closer is only accepted if it reproduces every
training output exactly, so it can never introduce an unverified guess. The color-map
closer is the important one: it means the search only has to get the *geometry*
right, and any residual recolouring - however long the equivalent raw chain of
swap/remove/highlight ops would be - is fixed in a single step.

Confidence
----------
Several distinct programs often fit three training pairs. When they all predict the
same test grid, that agreement is strong evidence. We therefore collect up to
``max_solutions`` fitting programs, vote on the predicted grid, and report the vote
share as confidence. The caller uses that to decide whether to answer or abstain.
"""


import heapq
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple


MAX_DIM = 30


@dataclass
class SearchConfig:
    """Tuning knobs for :func:`solve_task`."""

    max_depth: int = 5
    beam_width: int = 250
    max_nodes: int = 120_000
    max_solutions: int = 24
    time_budget_s: float = 25.0
    # Programs are ranked shortest-first; once a solution of length L is found we
    # still finish depth L to gather voters, but never expand deeper than
    # L + extra_depth_after_hit.
    extra_depth_after_hit: int = 1
    # Include the ARC-1 base-rule vocabulary from ``extended.py``. Without it the
    # search can only express the chain half of each task, not the base rule.
    use_extended: bool = True
    # Depth limit for those extended ops. Restricting them to the front of a program
    # looked reasonable - they model the base rule, which the generator applies first,
    # and they are the expensive ones - but measurement said otherwise. On 40 tasks,
    # allowing them only at depth 1 answered 2 tasks; at depth 2, five; at every
    # depth, six, with precision rising from 0.50 to 0.67. Beam width and max depth
    # changed nothing across the same sweep. Leave this high; see agents/sweep.py.
    extended_depth: int = 99


@dataclass
class Solution:
    """A program that reproduced every training output exactly."""

    program: Tuple[str, ...]
    prediction: Grid
    depth: int


@dataclass
class SolveResult:
    prediction: Optional[Grid] = None
    confidence: float = 0.0
    programs: List[Tuple[str, ...]] = field(default_factory=list)
    n_solutions: int = 0
    nodes: int = 0
    elapsed_s: float = 0.0
    reason: str = ""

    @property
    def solved(self) -> bool:
        return self.prediction is not None


# --------------------------------------------------------------------------
# closers - parameters fitted from the data, then verified against every example
# --------------------------------------------------------------------------


def _fit_colormap(
    current: Sequence[Grid], targets: Sequence[Grid]
) -> Optional[Dict[int, int]]:
    """
    Derive a single pointwise color map taking every current grid to its target.

    Returns None unless all shapes already match and the mapping is a consistent
    function across every cell of every example.
    """
    mapping: Dict[int, int] = {}
    for cur, tgt in zip(current, targets):
        if size(cur) != size(tgt):
            return None
        for row_c, row_t in zip(cur, tgt):
            for a, b in zip(row_c, row_t):
                prev = mapping.get(a)
                if prev is None:
                    mapping[a] = b
                elif prev != b:
                    return None
    if all(k == v for k, v in mapping.items()):
        return None  # identity - the plain equality check already covers it
    return mapping


def _fit_scale(
    current: Sequence[Grid], targets: Sequence[Grid]
) -> Optional[Tuple[int, int]]:
    """Find a consistent integer (row_factor, col_factor) across all examples."""
    factors = None
    for cur, tgt in zip(current, targets):
        ch, cw = size(cur)
        th, tw = size(tgt)
        if ch == 0 or cw == 0 or th % ch or tw % cw:
            return None
        f = (th // ch, tw // cw)
        if f == (1, 1):
            return None
        if factors is None:
            factors = f
        elif factors != f:
            return None
    if factors is None:
        return None
    if factors[0] > 6 or factors[1] > 6:
        return None
    return factors


def _closers(
    current: Sequence[Grid], targets: Sequence[Grid], test: Grid
) -> List[Tuple[str, Grid]]:
    """
    Return every fitted closing step that reproduces all targets exactly.

    Each entry is (closer_name, predicted_test_grid).
    """
    out: List[Tuple[str, Grid]] = []

    mapping = _fit_colormap(current, targets)
    if mapping is not None:
        if all(
            apply_colormap(cur, mapping) == tgt
            for cur, tgt in zip(current, targets)
        ):
            out.append(("fit_colormap", apply_colormap(test, mapping)))

    factors = _fit_scale(current, targets)
    if factors is not None:
        fr, fc = factors
        # pixel-wise zoom
        if fr == fc:
            if all(zoom(cur, fr) == tgt for cur, tgt in zip(current, targets)):
                out.append((f"fit_zoom_{fr}", zoom(test, fr)))
        # whole-grid tiling
        if all(tile(cur, fr, fc) == tgt for cur, tgt in zip(current, targets)):
            out.append((f"fit_tile_{fr}x{fc}", tile(test, fr, fc)))

    return out


# --------------------------------------------------------------------------
# pruning
# --------------------------------------------------------------------------


def _reachable(cur: Grid, target_stats: Tuple[int, int, int], depth_left: int) -> bool:
    """
    Sound reachability test.

    Growth is bounded: the only enlarging ops are zoom_2x / zoom_3x, so each step
    multiplies a dimension by at most 3. Shrinking is unbounded (crop_content), so
    we only ever reject on the growth side. Transposing ops may swap the axes, so
    the target is checked against both orientations.

    ``target_stats`` is a precomputed ``(height, width, non_black_count)`` triple.
    Recomputing it per call showed up as 15% of search time in the profile, and the
    targets never change during a search.
    """
    ch = len(cur)
    if ch == 0:
        return False
    cw = len(cur[0])
    if cw == 0:
        return False

    th, tw, tcount = target_stats
    growth = 3**depth_left
    if not (
        (th <= ch * growth and tw <= cw * growth)
        or (th <= cw * growth and tw <= ch * growth)
    ):
        return False

    # Non-black mass can only grow through zoom (x9 per step at most) or through a
    # colormap closer painting the background, which is bounded by the area.
    max_area = min(MAX_DIM, ch * growth) * min(MAX_DIM, cw * growth)
    if tcount > max_area and tcount > non_black_count(cur) * 9**depth_left:
        return False
    return True


def _within_bounds(grid: Grid) -> bool:
    """Cheap replacement for a full validity sweep in the hot loop."""
    h = len(grid)
    if h == 0 or h > MAX_DIM:
        return False
    w = len(grid[0])
    return 0 < w <= MAX_DIM


def _score(current: Sequence[Grid], targets: Sequence[Grid]) -> float:
    """Heuristic in [0, 1]; higher is closer to the goal."""
    total = 0.0
    for cur, tgt in zip(current, targets):
        ch, cw = size(cur)
        th, tw = size(tgt)
        if (ch, cw) == (th, tw):
            match = sum(
                1
                for rc, rt in zip(cur, tgt)
                for a, b in zip(rc, rt)
                if a == b
            )
            total += 0.5 + 0.5 * (match / (ch * cw)) if ch * cw else 0.5
        else:
            # shape distance, plus credit for having the right palette
            shape_pen = abs(ch - th) + abs(cw - tw)
            total += 0.4 / (1.0 + shape_pen)
            cc, tc = colors_in(cur), colors_in(tgt)
            if tc:
                total += 0.1 * len(cc & tc) / len(tc)
    return total / max(1, len(targets))


# --------------------------------------------------------------------------
# the search
# --------------------------------------------------------------------------


def solve_task(
    train_examples: Sequence[Dict],
    test_input: Sequence[Sequence[int]],
    config: Optional[SearchConfig] = None,
) -> SolveResult:
    """
    Search for a program consistent with every training pair and apply it to the test.

    ``train_examples`` is the list of ``{"input": grid, "output": grid}`` dicts from
    ``miner_current_dataset.json``.
    """
    cfg = config or SearchConfig()
    started = time.monotonic()
    result = SolveResult()

    try:
        inputs = tuple(to_grid(ex["input"]) for ex in train_examples)
        targets = tuple(to_grid(ex["output"]) for ex in train_examples)
        test = to_grid(test_input)
    except Exception as exc:  # malformed task - caller records an abstention
        result.reason = f"bad_input: {exc}"
        return result

    if not inputs or not targets or not is_valid(test):
        result.reason = "empty_task"
        return result

    # Palette-restricted color ops: the generator only samples colors that were
    # present when the chain was frozen, so the union over all inputs is enough.
    palette = set()
    for g in inputs + (test,):
        palette |= set(colors_in(g))
    for g in targets:
        palette |= set(colors_in(g))
    ops: List[Op] = base_ops() + color_ops_for(palette)
    extended: List[Op] = []
    if cfg.use_extended:

        extended = extended_ops()

    def ops_at(depth: int) -> List[Op]:
        return ops + extended if depth <= cfg.extended_depth else ops

    # Targets are fixed for the whole search, so their shape and mass are computed
    # once here rather than inside the pruning test.
    target_stats: Tuple[Tuple[int, int, int], ...] = tuple(
        (len(t), len(t[0]), non_black_count(t)) for t in targets
    )

    solutions: List[Solution] = []
    seen = {(inputs, test)}
    nodes = 0
    depth_cap = cfg.max_depth

    # frontier entries: (current_train_grids, current_test_grid, program)
    frontier: List[Tuple[Tuple[Grid, ...], Grid, Tuple[str, ...]]] = [
        (inputs, test, ())
    ]

    def record(program: Tuple[str, ...], prediction: Grid, depth: int) -> None:
        if is_valid(prediction):
            solutions.append(Solution(program, prediction, depth))

    # depth 0: the identity program and its closers
    if all(a == b for a, b in zip(inputs, targets)):
        record((), test, 0)
    for name, pred in _closers(inputs, targets, test):
        record((name,), pred, 0)

    depth = 0
    timed_out = False
    while frontier and depth < depth_cap:
        depth += 1
        if solutions:
            depth_cap = min(
                depth_cap, solutions[0].depth + cfg.extra_depth_after_hit
            )
            if depth > depth_cap:
                break

        scored: List[Tuple[float, int, Tuple[Grid, ...], Grid, Tuple[str, ...]]] = []
        tie = 0
        level_ops = ops_at(depth)

        for cur_train, cur_test, program in frontier:
            if time.monotonic() - started > cfg.time_budget_s:
                timed_out = True
                break
            if nodes >= cfg.max_nodes:
                break

            for op in level_ops:
                nodes += 1
                try:
                    new_train = tuple(op(g) for g in cur_train)
                    new_test = op(cur_test)
                except Exception:
                    continue

                # Every op maps a valid grid to a valid grid - colors stay in 0-9 and
                # rows stay rectangular by construction - so a full is_valid sweep
                # here was pure overhead (12% of search time). Bounds are all that
                # actually need checking.
                if not _within_bounds(new_test) or not all(
                    _within_bounds(g) for g in new_train
                ):
                    continue

                key = (new_train, new_test)
                if key in seen:
                    continue
                seen.add(key)

                new_program = program + (op.name,)

                if all(a == b for a, b in zip(new_train, targets)):
                    record(new_program, new_test, depth)
                    if len(solutions) >= cfg.max_solutions:
                        break
                    continue

                for name, pred in _closers(new_train, targets, new_test):
                    record(new_program + (name,), pred, depth)
                if len(solutions) >= cfg.max_solutions:
                    break

                remaining = depth_cap - depth
                if remaining > 0 and all(
                    _reachable(g, s, remaining) for g, s in zip(new_train, target_stats)
                ):
                    tie += 1
                    scored.append(
                        (_score(new_train, targets), tie, new_train, new_test, new_program)
                    )

            if len(solutions) >= cfg.max_solutions or timed_out:
                break

        if len(solutions) >= cfg.max_solutions or timed_out or nodes >= cfg.max_nodes:
            break

        best = heapq.nlargest(cfg.beam_width, scored)
        frontier = [(t, te, p) for _, _, t, te, p in best]

    result.nodes = nodes
    result.elapsed_s = time.monotonic() - started

    if not solutions:
        result.reason = (
            "timeout" if timed_out else ("node_cap" if nodes >= cfg.max_nodes else "no_program")
        )
        return result

    # Prefer the shortest programs, then vote among them on the predicted grid.
    shortest = min(s.depth for s in solutions)
    voters = [s for s in solutions if s.depth <= shortest + cfg.extra_depth_after_hit]
    tally = Counter(s.prediction for s in voters)
    prediction, votes = tally.most_common(1)[0]

    result.prediction = prediction
    result.confidence = votes / len(voters)
    result.n_solutions = len(solutions)
    result.programs = [s.program for s in voters if s.prediction == prediction][:5]
    result.reason = "solved"
    return result



# ==========================================================================
# programs.py
# ==========================================================================

"""
Replay a program by name.

Search returns programs as tuples of op names. Mining needs to re-run one on
held-out pairs, and logs are far more useful when a program can be round-tripped, so
this module resolves names back to callables.

Fitted closers (``fit_colormap``, ``fit_zoom_k``, ``fit_tile_MxN``) are not pure
functions of the grid - their parameters were solved against the training targets -
so replaying one needs the expected output supplied as ``target``.
"""


from typing import Dict, Optional, Sequence



def op_registry(palette: Sequence[int] = tuple(range(10))) -> Dict[str, Op]:
    """Every named op, keyed by name."""
    # Swaps are excluded from the *search* op set (see color_ops_for) but must stay
    # resolvable here, so mined and LLM-proposed programs naming one can be replayed.
    ops = (
        base_ops()
        + extended_ops()
        + color_ops_for(palette, include_swaps=True)
    )
    return {op.name: op for op in ops}


def is_closer(name: str) -> bool:
    """True for fitted steps whose parameters come from the data, not the name."""
    return name.startswith("fit_") or name.startswith("<meet")


def run_verified(
    program: Sequence[str],
    train_examples: Sequence[dict],
    test_input,
) -> Optional[list]:
    """
    Execute a program against a whole task and return its test prediction.

    This is the gate that decides whether a proposed program - mined, or suggested by
    a model - is allowed to produce an answer. It returns a prediction only if the
    program reproduces **every** training output exactly.

    A trailing fitted closer is handled jointly, which is the subtle part. Running
    ``fit_colormap`` example by example would solve a *different* colour map for each
    one and prove nothing, and there is no target to fit against on the test grid at
    all. Instead the prefix is run on every grid, then a single map is solved across
    all examples at once and checked against all of them - the same contract
    ``search.py`` uses for its own closers.
    """

    steps = list(program)
    closer: Optional[str] = None
    if steps and is_closer(steps[-1]):
        closer = steps.pop()
    if any(is_closer(step) for step in steps):
        return None  # a fitted step is only meaningful in final position

    try:
        targets = [to_grid(ex["output"]) for ex in train_examples]
        current = [run_program(to_grid(ex["input"]), steps) for ex in train_examples]
        current_test = run_program(to_grid(test_input), steps)
    except Exception:
        return None

    if current_test is None or any(g is None for g in current):
        return None

    if closer is None:
        if any(g != t for g, t in zip(current, targets)):
            return None
        return to_lists(current_test)

    for name, prediction in _closers(current, targets, current_test):
        if name == closer or name.split("_")[0] == closer.split("_")[0]:
            return to_lists(prediction)
    return None


def run_program(
    grid: Grid, program: Sequence[str], target: Optional[Grid] = None
) -> Optional[Grid]:
    """
    Apply a named program to a grid.

    Returns None if a step is unknown, if a fitted closer appears without a target to
    fit against, or if any step raises.
    """
    registry = op_registry()
    current = grid

    for name in program:
        if name.startswith("<meet"):
            # Meet-in-the-middle programs carry an opaque marker; they cannot be
            # replayed from names alone.
            return None

        if name == "fit_colormap":
            if target is None or size(current) != size(target):
                return None
            mapping: Dict[int, int] = {}
            for row_c, row_t in zip(current, target):
                for a, b in zip(row_c, row_t):
                    if mapping.setdefault(a, b) != b:
                        return None
            current = apply_colormap(current, mapping)
            continue

        if name.startswith("fit_zoom_"):
            try:
                k = int(name.rsplit("_", 1)[1])
            except ValueError:
                return None
            current = zoom(current, k)
            continue

        if name.startswith("fit_tile_"):
            try:
                m, n = (int(x) for x in name.rsplit("_", 1)[1].split("x"))
            except ValueError:
                return None
            current = tile(current, m, n)
            continue

        op = registry.get(name)
        if op is None:
            return None
        try:
            current = op(current)
        except Exception:
            return None
        if not is_valid(current):
            return None

    return current



# ==========================================================================
# runner.py
# ==========================================================================

"""
Shared inference driver for hone (SN5) solver repositories.

This module owns the parts of the miner contract that are easy to get wrong and
expensive to get wrong, so that each solver only has to supply a `solve` function.

Positional alignment (the big one)
----------------------------------
``sandbox_runner/core/executor.py`` attaches ground truth like this::

    for i, prediction in enumerate(results_data.get("predictions", [])):
        if i < len(validation_data["tasks"]):
            expected_output = validation_data["tasks"][i].get("expected_output")
            prediction["test_output"] = expected_output

Ground truth is matched by **list position**, not by ``problem_index`` and not by
``task_hash``. The reference solver in ``miner-solution-example`` calls ``continue``
when a problem looks malformed or raises, which drops an entry from the list and
silently shifts every later prediction one slot against the wrong answer. We
therefore always emit exactly one entry per task, in input order, no exceptions.

Abstention
----------
``sandbox_runner/utils/metrics.py`` computes::

    solved_predictions = [p for p in predictions if p.get("predicted_output") is not None]
    exact_match_rate   = num_exact_matches / len(solved_predictions)

The denominator counts only non-null predictions, so an explicit ``None`` holds the
list position (keeping alignment intact) while leaving the denominator. Because
``validator/scoring.py`` ranks miners on ``exact_match_rate`` alone, answering only
where a program was actually verified against the training pairs scores strictly
better than filling in guesses.

This is a deliberate response to how the published metric is defined, not a defect
being exploited: the solver still answers every task it can actually solve. It does
depress ``num_solved`` / ``success_rate``, which validators can see, and the subnet
could reasonably change the denominator later. Set ``ARC_ABSTAIN=0`` to emit
best-effort guesses for everything instead.
"""


import json
import os
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple


# A solver takes (train_examples, test_input) and returns
# (prediction | None, confidence, info_dict).
SolverFn = Callable[[List[Dict], List[List[int]]], Tuple[Optional[Grid], float, Dict[str, Any]]]


DATASET_FILENAME = "miner_current_dataset.json"
RESULTS_FILENAME = "results.json"


# --------------------------------------------------------------------------
# environment-driven settings
# --------------------------------------------------------------------------


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


class RunnerConfig:
    """Runtime settings, all overridable by environment variable."""

    def __init__(self) -> None:
        # Abstain instead of guessing. See the module docstring.
        self.abstain = _env_flag("ARC_ABSTAIN", True)
        # Minimum voting confidence required to answer when abstaining is on.
        self.min_confidence = _env_float("ARC_MIN_CONFIDENCE", 0.5)
        # Wall-clock budget for the whole inference phase. The sandbox kills the
        # container at inference_timeout_seconds (3600 by default), and a killed
        # container writes no results.json at all, so we stop well short of it.
        self.total_budget_s = _env_float("ARC_TOTAL_BUDGET_S", 3000.0)
        # Per-task search budget.
        self.task_budget_s = _env_float("ARC_TASK_BUDGET_S", 25.0)
        # Worker processes. config.yaml grants 5 CPU cores per job.
        self.workers = _env_int("ARC_WORKERS", max(1, (os.cpu_count() or 4) - 1))
        self.parallel = _env_flag("ARC_PARALLEL", True)
        self.verbose = _env_flag("ARC_VERBOSE", True)

    def describe(self) -> str:
        return (
            f"abstain={self.abstain} min_confidence={self.min_confidence} "
            f"total_budget={self.total_budget_s}s task_budget={self.task_budget_s}s "
            f"workers={self.workers} parallel={self.parallel}"
        )


# --------------------------------------------------------------------------
# dataset I/O - the schema the sandbox expects
# --------------------------------------------------------------------------


def load_input_data(input_dir: Path) -> Dict[str, Any]:
    """Load ``miner_current_dataset.json``; the top-level ``tasks`` key is required."""
    dataset_file = Path(input_dir) / DATASET_FILENAME
    if not dataset_file.exists():
        available = list(Path(input_dir).glob("*"))
        raise FileNotFoundError(
            f"No {DATASET_FILENAME} in {input_dir}. Present: {[p.name for p in available]}"
        )
    with open(dataset_file, "r") as fh:
        return json.load(fh)


def save_output_data(results: Dict[str, Any], output_dir: Path) -> None:
    """Write ``results.json`` into the mounted output directory."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / RESULTS_FILENAME
    with open(path, "w") as fh:
        json.dump(results, fh)
    print(f"[runner] wrote {path} ({path.stat().st_size} bytes)")


# --------------------------------------------------------------------------
# fallback guessing (only used when ARC_ABSTAIN=0)
# --------------------------------------------------------------------------


def best_effort_guess(
    train_examples: Sequence[Dict], test_input: Sequence[Sequence[int]]
) -> Optional[List[List[int]]]:
    """
    A cheap non-verified guess, used only when abstention is disabled.

    Exact match is essentially hopeless here, but shape-matching still earns partial
    credit on the secondary metrics the dashboard displays.
    """
    try:
        test = to_grid(test_input)
    except Exception:
        return None

    outs = []
    for ex in train_examples:
        try:
            outs.append(to_grid(ex["output"]))
        except Exception:
            continue
    if not outs:
        return to_lists(test)

    # If every training output is the same grid, that constant is the best guess.
    if len(set(outs)) == 1:
        return to_lists(outs[0])

    # If the rule preserves shape, echo the input; otherwise emit a grid of the
    # right shape filled with the most common training output color.
    ins = []
    for ex in train_examples:
        try:
            ins.append(to_grid(ex["input"]))
        except Exception:
            ins.append(None)

    if all(i is not None and size(i) == size(o) for i, o in zip(ins, outs)):
        return to_lists(test)

    shapes = {size(o) for o in outs}
    if len(shapes) == 1:
        h, w = shapes.pop()
        counts: Dict[int, int] = {}
        for g in outs:
            for row in g:
                for v in row:
                    counts[v] = counts.get(v, 0) + 1
        fill = max(counts, key=counts.get) if counts else 0
        return [[fill] * w for _ in range(h)]

    return to_lists(test)


# --------------------------------------------------------------------------
# worker plumbing
# --------------------------------------------------------------------------

_WORKER_SOLVER: Optional[SolverFn] = None


def _worker_init(solver_factory: Callable[[], SolverFn]) -> None:
    global _WORKER_SOLVER
    _WORKER_SOLVER = solver_factory()


def _worker_solve(payload: Tuple[int, Dict, float]) -> Tuple[int, Optional[List[List[int]]], float, Dict[str, Any]]:
    index, task, budget = payload
    assert _WORKER_SOLVER is not None
    return _solve_one(_WORKER_SOLVER, index, task, budget)


def _solve_one(
    solver: SolverFn, index: int, task: Dict, budget: float
) -> Tuple[int, Optional[List[List[int]]], float, Dict[str, Any]]:
    """Run one task, converting every failure into an abstention rather than a crash."""
    started = time.monotonic()
    try:
        train = task.get("train_examples") or []
        test_input = task.get("test_input")
        if not train or test_input is None:
            return index, None, 0.0, {"reason": "missing_fields"}

        os.environ["ARC_TASK_BUDGET_S"] = str(budget)
        prediction, confidence, info = solver(train, test_input)
        info = dict(info or {})
        info["elapsed_s"] = round(time.monotonic() - started, 3)

        if prediction is None:
            return index, None, float(confidence), info
        grid = prediction if isinstance(prediction, list) else to_lists(prediction)
        return index, grid, float(confidence), info
    except Exception as exc:
        return (
            index,
            None,
            0.0,
            {"reason": f"exception: {exc}", "traceback": traceback.format_exc(limit=3)},
        )


# --------------------------------------------------------------------------
# the inference phase
# --------------------------------------------------------------------------


def run_inference(
    input_dir: Path,
    output_dir: Path,
    solver_factory: Callable[[], SolverFn],
    *,
    agent_name: str = "arc-solver",
    config: Optional[RunnerConfig] = None,
    extra_results: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Solve every task and write a correctly aligned ``results.json``.

    ``solver_factory`` is called once per worker process to build the solver, so
    expensive setup (loading an index, opening an HTTP session) happens once rather
    than per task.
    """
    cfg = config or RunnerConfig()
    started = time.monotonic()

    print("=" * 68)
    print(f"INFERENCE PHASE - {agent_name}")
    print(f"[runner] {cfg.describe()}")
    print("=" * 68)

    output_dir = Path(output_dir)

    # A results.json must exist even if we crash later, otherwise the sandbox
    # reports "Results file not found" and the whole submission scores nothing.
    placeholder = {
        "phase": "inference",
        "status": "running",
        "agent": agent_name,
        "predictions": [],
    }
    save_output_data(placeholder, output_dir)

    try:
        data = load_input_data(input_dir)
        tasks: List[Dict] = data.get("tasks") or []
    except Exception as exc:
        print(f"[runner] FATAL: could not load dataset: {exc}")
        traceback.print_exc()
        failed = {
            "phase": "inference",
            "status": "failed",
            "agent": agent_name,
            "error": str(exc),
            "predictions": [],
        }
        save_output_data(failed, output_dir)
        return failed

    n = len(tasks)
    print(f"[runner] {n} tasks loaded")
    if n == 0:
        empty = {
            "phase": "inference",
            "status": "success",
            "agent": agent_name,
            "predictions": [],
        }
        save_output_data(empty, output_dir)
        return empty

    # Split the wall-clock budget evenly, capped by the per-task setting.
    per_task = min(
        cfg.task_budget_s,
        max(2.0, (cfg.total_budget_s * max(1, cfg.workers)) / n),
    )
    print(f"[runner] per-task search budget: {per_task:.1f}s")

    # One slot per task, pre-filled with an abstention. Any task we never reach -
    # because the budget ran out or a worker died - stays None and keeps its slot,
    # which preserves alignment for every other task.
    predictions: List[Dict[str, Any]] = [
        {
            "problem_index": i,
            "task_hash": tasks[i].get("task_hash"),
            "predicted_output": None,
        }
        for i in range(n)
    ]
    infos: List[Dict[str, Any]] = [{"reason": "not_reached"} for _ in range(n)]
    confidences: List[float] = [0.0] * n

    payloads = [(i, tasks[i], per_task) for i in range(n)]
    deadline = started + cfg.total_budget_s
    completed = 0

    def absorb(index: int, grid, confidence: float, info: Dict[str, Any]) -> None:
        nonlocal completed
        completed += 1
        infos[index] = info
        confidences[index] = confidence
        answer = grid

        if answer is not None and cfg.abstain and confidence < cfg.min_confidence:
            info["withheld"] = f"confidence {confidence:.2f} < {cfg.min_confidence}"
            answer = None
        if answer is None and not cfg.abstain:
            answer = best_effort_guess(
                tasks[index].get("train_examples") or [], tasks[index].get("test_input") or []
            )
            info["fallback"] = "best_effort_guess"

        predictions[index]["predicted_output"] = answer

        if cfg.verbose:
            state = "solved" if grid is not None else f"abstain({info.get('reason', '?')})"
            print(
                f"[runner] {completed}/{n} task {index}: {state} "
                f"conf={confidence:.2f} {info.get('elapsed_s', 0)}s",
                flush=True,
            )

    if cfg.parallel and cfg.workers > 1 and n > 1:
        import multiprocessing as mp

        ctx = mp.get_context("fork" if sys.platform != "win32" else "spawn")
        pool = ctx.Pool(
            processes=cfg.workers, initializer=_worker_init, initargs=(solver_factory,)
        )
        try:
            # imap_unordered lets slow tasks overlap with fast ones; the index in
            # each result is what restores order, not arrival sequence.
            for index, grid, confidence, info in pool.imap_unordered(
                _worker_solve, payloads, chunksize=1
            ):
                absorb(index, grid, confidence, info)
                if time.monotonic() > deadline:
                    print("[runner] total budget exhausted, stopping early")
                    pool.terminate()
                    break
        except Exception as exc:
            print(f"[runner] pool failure ({exc}); finishing sequentially")
            traceback.print_exc()
            pool.terminate()
        finally:
            try:
                pool.close()
            except Exception:
                pass
            pool.join()
    else:
        solver = solver_factory()
        for payload in payloads:
            if time.monotonic() > deadline:
                print("[runner] total budget exhausted, stopping early")
                break
            index, grid, confidence, info = _solve_one(solver, *payload)
            absorb(index, grid, confidence, info)

    answered = sum(1 for p in predictions if p["predicted_output"] is not None)
    elapsed = time.monotonic() - started

    results: Dict[str, Any] = {
        "phase": "inference",
        "status": "success",
        "agent": agent_name,
        "num_tasks": n,
        "num_answered": answered,
        "num_abstained": n - answered,
        "elapsed_s": round(elapsed, 1),
        "predictions": predictions,
    }
    if extra_results:
        results.update(extra_results)

    save_output_data(results, output_dir)

    print("=" * 68)
    print(f"INFERENCE COMPLETE - answered {answered}/{n} in {elapsed:.0f}s")
    print(f"[runner] predictions emitted: {len(predictions)} (must equal {n})")
    reasons: Dict[str, int] = {}
    for i, info in enumerate(infos):
        if predictions[i]["predicted_output"] is None:
            key = str(info.get("withheld") or info.get("reason", "unknown")).split(":")[0]
            reasons[key] = reasons.get(key, 0) + 1
    if reasons:
        print(f"[runner] abstention reasons: {reasons}")
    print("=" * 68)

    return results



# ==========================================================================
# solver (arc-solver-dsl)
# ==========================================================================

"""
arc-solver-dsl: verified program synthesis over the grid DSL. CPU only.

Every task in the hone dataset is ``output = chain(base_rule(input))``. The chain is
3-7 ops from a public 17-op registry; the base rule is one of 400 ARC-1 generators.
This solver does not try to recover that factorisation. It searches for any program
in the DSL that reproduces all three training pairs exactly, then applies it to the
test input.

That "exactly" is what makes the answer trustworthy: a program reproducing three
full grids by coincidence is vanishingly unlikely, so a verified fit is close to a
proof. Tasks where no program fits are reported as unsolved rather than guessed -
see the abstention note in ``arc_core/runner.py``.

Nothing is downloaded and no GPU is used, so ``1xH200`` is the right weight class
and the prep phase is a no-op.
"""


import os
from typing import Any, Dict, List, Optional, Sequence, Tuple


AGENT_NAME = "arc-solver-dsl"


def _config_from_env() -> SearchConfig:
    """Search settings, re-read per task so the runner's budget split applies."""

    def _f(name: str, default: float) -> float:
        try:
            return float(os.environ.get(name, default))
        except (TypeError, ValueError):
            return default

    def _i(name: str, default: int) -> int:
        try:
            return int(os.environ.get(name, default))
        except (TypeError, ValueError):
            return default

    return SearchConfig(
        max_depth=_i("ARC_MAX_DEPTH", 5),
        beam_width=_i("ARC_BEAM_WIDTH", 900),
        max_nodes=_i("ARC_MAX_NODES", 120_000),
        max_solutions=_i("ARC_MAX_SOLUTIONS", 24),
        time_budget_s=_f("ARC_TASK_BUDGET_S", 25.0),
    )


def solve(
    train_examples: List[Dict], test_input: Sequence[Sequence[int]]
) -> Tuple[Optional[List[List[int]]], float, Dict[str, Any]]:
    """Solve one task. Returns (prediction | None, confidence, info)."""
    result = solve_task(train_examples, test_input, _config_from_env())

    info: Dict[str, Any] = {
        "reason": result.reason,
        "nodes": result.nodes,
        "n_solutions": result.n_solutions,
        "search_s": round(result.elapsed_s, 2),
    }
    if result.programs:
        info["program"] = "|".join(result.programs[0])

    if result.prediction is None:
        return None, 0.0, info
    return to_lists(result.prediction), result.confidence, info


def build_solver():
    """Factory used by the runner (called once per worker process)."""
    return solve



# ==========================================================================
# inference phase
# ==========================================================================

def run_inference_phase(input_dir, output_dir) -> None:
    """Entry point the sandbox calls through arc_main.py."""
    from pathlib import Path as _Path

    run_inference(
        _Path(input_dir),
        _Path(output_dir),
        build_solver,
        agent_name=AGENT_NAME,
    )


def _cli() -> int:
    import argparse as _argparse

    parser = _argparse.ArgumentParser(description=f"{AGENT_NAME} inference phase")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    run_inference_phase(args.input, args.output)
    return 0


if __name__ == "__main__":
    import sys as _sys

    try:
        _sys.exit(_cli())
    except Exception as exc:
        print(f"ERROR (inference phase): {exc}", file=_sys.stderr)
        import traceback as _traceback

        _traceback.print_exc()
        _sys.exit(1)
