"""Draws the sea way between each Mexican port and the foreign ports it usually trades with -> rutas-mar.js

  python3 barcos/ops/rutas.py portwatch.json      (from the branch barcos-datos; about a minute, no internet)

It is the shortest way over water on a 0.25 degree grid made from mundo.js, keeping off the coast where it can,
with the canals and narrow straits opened by hand. It is a drawing for the globe, not the track of any ship.
Run it again when PortWatch brings new usual routes (the page leaves out a route without a drawing).
"""
import heapq
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STEP, W, H = 0.25, 1440, 720
LEAST = 0.004  # share of a port's foreign trade that earns a drawing
# Water that the outlines of mundo.js close, or that is too narrow for the grid
OPEN = {
    "Panama": [(-79.95, 9.6), (-79.9, 9.3), (-79.6, 9.05), (-79.5, 8.7)],
    "Suez": [(32.4, 31.6), (32.35, 30.6), (32.55, 29.9), (32.8, 29.2), (33.6, 28.0), (34.3, 27.3)],
    "Gibraltar": [(-6.5, 35.9), (-5.5, 35.95), (-4.5, 36.0)],
    "Dardanelles and Bosporus": [(25.6, 39.9), (26.2, 40.0), (26.7, 40.4), (27.6, 40.7), (28.9, 40.9), (29.1, 41.2), (29.3, 41.5)],
    "Kattegat and Oresund": [(10.7, 57.9), (11.3, 57.2), (12.4, 56.2), (12.7, 55.9), (12.8, 55.5), (12.8, 55.1), (13.5, 54.9)],
    "Bab el-Mandeb": [(42.6, 13.8), (43.2, 12.9), (43.5, 12.4), (44.2, 12.0)],
    "Hormuz": [(55.5, 26.0), (56.4, 26.5), (56.8, 26.2), (57.0, 25.3)],
    "Malacca and Singapore": [(98.0, 5.9), (100.3, 3.7), (101.2, 2.7), (102.3, 1.9), (103.4, 1.15), (103.9, 1.2), (104.6, 1.35), (105.2, 2.0)],
    "Dover": [(0.5, 50.5), (1.4, 51.0), (2.3, 51.5)],
    "Sunda": [(104.6, -6.6), (105.8, -5.9), (106.3, -5.2)],
    "Messina": [(15.5, 37.6), (15.62, 38.2), (15.5, 38.6)],
}

# Water too shallow for cargo ships, or islands missing from mundo.js
SHUT = {"Florida Keys": [(-80.3, 25.3), (-81.0, 24.7), (-82.0, 24.5)], "Adam's Bridge": [(79.0, 9.3), (79.5, 9.1), (80.0, 9.0)]}


def cell(lon, lat):
    return min(H - 1, max(0, int((lat + 90) / STEP))) * W + int((lon + 180) / STEP) % W


def spot(i):
    return (i % W + 0.5) * STEP - 180, (i // W + 0.5) * STEP - 90


def vec(p):
    lo, la = map(math.radians, p)
    return math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la)


def angle(a, b):
    return 2 * math.asin(min(1, math.dist(vec(a), vec(b)) / 2))


def between(a, b, step=0.1):
    """Points of the straight way over the sphere, about every `step` degrees."""
    u, v, g = vec(a), vec(b), angle(a, b)
    n = max(1, math.ceil(math.degrees(g) / step))
    for k in range(n + 1):
        s, t = (math.sin((1 - k / n) * g), math.sin(k / n * g)) if g > 1e-9 else (1, 0)
        x, y, z = (p * s + q * t for p, q in zip(u, v))
        yield math.degrees(math.atan2(y, x)), math.degrees(math.atan2(z, math.hypot(x, y)))


def world():
    text = (ROOT / "mundo.js").read_text(encoding="utf-8")
    return json.loads(text[text.index("{"):text.rindex("}") + 1])


def grid(m):
    land = bytearray(W * H)
    for line in m["globo"] + m["mexico"]:
        for r in range(H):
            y = (r + 0.5) * STEP - 90
            cuts = sorted(a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1]) for a, b in zip(line, line[1:] + line[:1]) if (a[1] > y) != (b[1] > y))
            for x0, x1 in zip(cuts[::2], cuts[1::2]):
                for c in range(max(0, math.ceil((x0 + 180) / STEP - 0.5)), min(W, math.floor((x1 + 180) / STEP - 0.5) + 1)):
                    land[r * W + c] = 1
    for r in range(H):  # no way through the Arctic nor around Antarctica
        y = (r + 0.5) * STEP - 90
        for c in range(W):
            x = (c + 0.5) * STEP - 180
            if y < -60 or y > 72 or (y > 66 and not -15 < x < 60):
                land[r * W + c] = 1
    for line in SHUT.values():
        for a, b in zip(line, line[1:]):
            for p in between(a, b, 0.05):
                land[cell(*p)] = 1
    free = set()
    for line in OPEN.values():
        for a, b in zip(line, line[1:]):
            free.update(cell(*p) for p in between(a, b, 0.05))
    for i in free:
        land[i] = 0
    coast = bytearray(W * H)
    for i in range(W, W * (H - 1)):
        if not land[i] and i not in free:
            coast[i] = any(land[(i // W + dr) * W + (i % W + dc) % W] for dr in (-1, 0, 1) for dc in (-1, 0, 1))
    return land, coast


def ways(start, land, coast):
    """Cheapest way from one cell to every other: {cell: previous cell}."""
    size = []
    for r in range(H):
        c = math.cos(math.radians((r + 0.5) * STEP - 90))
        size.append((c, 1.0, math.hypot(c, 1)))
    cost, back, queue = [math.inf] * (W * H), [-1] * (W * H), [(0.0, start)]
    cost[start] = 0.0
    while queue:
        d, i = heapq.heappop(queue)
        if d > cost[i]:
            continue
        r, c = divmod(i, W)
        side, up, slant = size[r]
        for dr, dc, l in ((0, 1, side), (0, -1, side), (1, 0, up), (-1, 0, up), (1, 1, slant), (1, -1, slant), (-1, 1, slant), (-1, -1, slant)):
            if not 0 <= r + dr < H:
                continue
            j = (r + dr) * W + (c + dc) % W
            if land[j] or (dr and dc and land[r * W + (c + dc) % W] and land[(r + dr) * W + c]):
                continue
            e = d + l * (2.5 if coast[j] else 1)
            if e < cost[j]:
                cost[j], back[j] = e, i
                heapq.heappush(queue, (e, j))
    return cost, back


def harbour(p, land, cost=None):
    """Nearest water to a port, up to 4 degrees away (river ports); with `cost`, only water that can be reached."""
    best = None
    r, c = divmod(cell(*p), W)
    for dr in range(-16, 17):
        for dc in range(-24, 25):
            j = min(H - 1, max(0, r + dr)) * W + (c + dc) % W
            if not land[j] and (cost is None or cost[j] < math.inf):
                d = angle(p, spot(j))
                if best is None or d < best[0]:
                    best = d, j
    return best and best[1]


def straight(cells, land, coast):
    """Drop the points that a straight line can replace without touching land or running closer to the coast."""
    near = [0]
    for i in cells:
        near.append(near[-1] + coast[i])
    out, k = [0], 0
    while k < len(cells) - 1:
        good, step = k + 1, 1
        while True:  # longer and longer jumps, then smaller ones
            j = min(len(cells) - 1, good + step)
            if j == good:
                break
            seen = {cell(*p) for p in between(spot(cells[k]), spot(cells[j]))}
            if not any(land[i] for i in seen) and sum(coast[i] for i in seen) <= near[j + 1] - near[k]:
                good, step = j, step * 2
            elif step == 1:
                break
            else:
                step //= 2
        out.append(good)
        k = good
    return [spot(cells[i]) for i in out]


def main(source):
    data = json.loads(Path(source).read_text(encoding="utf-8"))
    places, land, coast = data["rutas"]["lugares"], *grid(world())
    mexican = {v[1]: (v[3], v[2]) for v in data["puertos"].values() if v[1]}
    out, lost = {}, []
    for port, here in sorted(mexican.items()):
        wanted = sorted({i for f in ("exportacion", "importacion") for i, s in data["rutas"][f].get(port, {"a": []})["a"] if s >= LEAST})
        if not wanted:
            continue
        start = harbour(here, land)
        cost, back = ways(start, land, coast)
        for i in wanted:
            there = places[i][3], places[i][2]
            end = harbour(there, land, cost)
            if end is None:
                lost.append(places[i][0])
                continue
            cells = [end]
            while cells[-1] != start:
                cells.append(back[cells[-1]])
            line = [here, *straight(cells[::-1], land, coast), there]
            out.setdefault(port, {})[i] = [[round(x, 2), round(y, 2)] for x, y in line]
        print(port, len(wanted), flush=True)
    text = json.dumps(out, separators=(",", ":"))
    (ROOT / "rutas-mar.js").write_text("// Made by barcos/ops/rutas.py: sea ways drawn over mundo.js (Natural Earth, public domain). Not real ship tracks.\nconst MAR=" + text + ";\n", encoding="utf-8")
    print(sum(map(len, out.values())), "ways,", len(text) // 1024, "KB; without a way:", lost)


if __name__ == "__main__":
    main(sys.argv[1])
