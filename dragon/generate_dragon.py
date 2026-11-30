#!/usr/bin/env python3
"""Snakes-and-ladders contribution graph generator.

Fetches a GitHub user's contribution calendar and emits an animated SVG in
which a green snake slithers across the contribution grid in a
snakes-and-ladders board route, climbing ladder turns between rows;
every contribution cell the snake reaches is eaten and fades to empty. Pure SMIL animation, so it works when embedded via
<img> in a GitHub README.

Data sources (first that succeeds wins):
  1. GitHub GraphQL API (needs GITHUB_TOKEN in the environment).
  2. Public fallback: github-contributions-api.jogruber.de (no token).

Usage:
    python generate_snake.py --user LlvallVeiz --outdir dist

Outputs (in --outdir):
    github-contribution-grid-snake.svg        (light palette)
    github-contribution-grid-snake-dark.svg   (dark palette)

Standard library only.
"""

import argparse
import json
import math
import os
import sys
import urllib.request
from datetime import date, timedelta

# ---------------------------------------------------------------- geometry
CELL = 10
GAP = 3
PITCH = CELL + GAP            # 13
ROWS = 7
WEEKS = 53
GRID_W = WEEKS * PITCH - GAP  # 686
GRID_X0 = 70
GRID_X1 = GRID_X0 + GRID_W    # 756
GRID_Y = 58
PASS_XS = 36                  # flight start x (left overhang)
PASS_XE = 790                 # flight end x (right overhang)
TOP_LANE_Y = 27               # return-flight lane centre
MONTH_LABEL_Y = 50
SVG_W = 850
SVG_H = 176

SPEED = 460.0                 # target px per second along the flight path
HEAD = 33                     # snout offset from motion origin, px
BOB_AMP = 3.2                 # vertical bob amplitude on passes, px
BOB_WL = 170.0                # bob wavelength, px

FLAME_BRIGHT = "#ffd166"
FLAME_EMBER = "#f97316"
FLAME_DARK = "#7c2d12"

PALETTES = {
    "light": {
        "empty": "#ebedf0",
        "levels": ["#9be9a8", "#40c463", "#30a14e", "#216e39"],
        "label": "#57606a",
        # Lead dragon: black body, silver-white mane.
        "lead": {
            "body": "#1D2A32", "outline": "none",
            "mane": "#f4f6f8", "mane_stroke": "#9aa5b1",
            "horn": "#a8842c", "belly": "rgba(255,255,255,0.18)",
            "fin": "#5b6b78",
        },
        # Trailing dragon: white body, gold mane/horns/fins.
        "follow": {
            "body": "#f7f9fa", "outline": "#a7b0b8",
            "mane": "#c9a227", "mane_stroke": "#8a6d1f",
            "horn": "#c9a227", "belly": "rgba(29,42,50,0.07)",
            "fin": "#c9a227",
        },
    },
    "dark": {
        "empty": "#161b22",
        "levels": ["#0e4429", "#006d32", "#26a641", "#39d353"],
        "label": "#7d8590",
        "lead": {
            "body": "#232b33", "outline": "#46525e",
            "mane": "#e9eef3", "mane_stroke": "none",
            "horn": "#dfe5ea", "belly": "rgba(255,255,255,0.10)",
            "fin": "#8b95a1",
        },
        "follow": {
            "body": "#eef1f4", "outline": "#7d8590",
            "mane": "#d4af37", "mane_stroke": "#8a6d1f",
            "horn": "#d4af37", "belly": "rgba(0,0,0,0.08)",
            "fin": "#d4af37",
        },
    },
}

# GitHub's own day colours -> level (used to decode GraphQL `color`).
_COLOR_LEVEL = {
    "#9be9a8": 1, "#40c463": 2, "#30a14e": 3, "#216e39": 4,
    "#0e4429": 1, "#006d32": 2, "#26a641": 3, "#39d353": 4,
}

GRAPHQL_QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        weeks {
          contributionDays { date contributionCount color weekday }
        }
      }
    }
  }
}
"""


def row_cy(r):
    return GRID_Y + r * PITCH + CELL / 2


# ---------------------------------------------------------------- fetching
def _http_json(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    req.add_header("User-Agent", "snake-contribution-graph/1.0")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _level_from_count(count):
    if count <= 0:
        return 0
    if count <= 2:
        return 1
    if count <= 5:
        return 2
    if count <= 9:
        return 3
    return 4


def fetch_graphql(user, token):
    """Return list of weeks; each week is a list of 7 (date, count, level)."""
    payload = json.dumps(
        {"query": GRAPHQL_QUERY, "variables": {"login": user}}).encode()
    data = _http_json(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": "bearer " + token,
            "Content-Type": "application/json",
        },
    )
    calendar = (data["data"]["user"]["contributionsCollection"]
                ["contributionCalendar"])
    weeks = []
    for week in calendar["weeks"]:
        days = [(None, 0, 0)] * ROWS
        days = list(days)
        for idx, day in enumerate(week["contributionDays"]):
            row = int(day.get("weekday", idx))
            row = max(0, min(ROWS - 1, row))
            count = int(day["contributionCount"])
            if count == 0:
                level = 0
            else:
                level = _COLOR_LEVEL.get(str(day.get("color", "")).lower())
                if level is None:
                    level = _level_from_count(count)
            days[row] = (day["date"], count, level)
        weeks.append(days)
    return weeks[-WEEKS:]


def fetch_fallback(user):
    """Public API (jogruber): flat day list -> Sunday-start week columns."""
    url = "https://github-contributions-api.jogruber.de/v4/" + user + "?y=last"
    data = _http_json(url)
    by_date = {}
    for item in data.get("contributions", []):
        d = date.fromisoformat(item["date"])
        by_date[d] = (int(item.get("count", 0)), int(item.get("level", 0)))
    if not by_date:
        raise ValueError("fallback API returned no contributions")
    today = date.today()
    last = min(max(by_date), today)
    first = min(by_date)
    # Sunday of the week containing `first` (Python: Mon=0 .. Sun=6).
    start = first - timedelta(days=(first.weekday() + 1) % 7)
    ncols = (last - start).days // 7 + 1
    weeks = []
    for c in range(ncols):
        col = []
        for r in range(ROWS):
            d = start + timedelta(days=c * 7 + r)
            count, level = by_date.get(d, (0, 0))
            if count == 0:
                level = 0
            col.append((d.isoformat(), count, level))
        weeks.append(col)
    return weeks


def normalize_weeks(weeks):
    """Force exactly WEEKS columns of ROWS cells, padding on the left."""
    weeks = [list(w) for w in weeks][-WEEKS:]
    blank = [(None, 0, 0)] * ROWS
    while len(weeks) < WEEKS:
        weeks.insert(0, list(blank))
    return weeks


def fetch_calendar(user):
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        try:
            return normalize_weeks(fetch_graphql(user, token)), "graphql"
        except Exception as exc:  # fall through to the public API
            print("[snake] GraphQL fetch failed (" + str(exc) + "); "
                  "falling back to public API", file=sys.stderr)
    return normalize_weeks(fetch_fallback(user)), "public-api"


# ---------------------------------------------------------- precise route
START_X = GRID_X0 - 22
RETURN_X = GRID_X0 - 22
SPEED = 360.0


def cell_cx(c):
    return GRID_X0 + c * PITCH + CELL / 2


def build_precise_route():
    """Return (path_d, total_len, eat_times, flip_values, flip_key_times).

    The snake visits every cell centre in boustrophedon order, like a
    snakes-and-ladders board: row 0 left-to-right, row 1 right-to-left,
    and so on. Eat times are computed from exact arc length to each
    centre, so the head reaches a contribution cell at the same moment
    that cell flashes and empties.
    """
    points = [(START_X, row_cy(0))]
    eat_len = {}
    length = 0.0
    prev = points[0]
    flip_marks = [(0.0, 1)]

    def add_point(x, y):
        nonlocal length, prev
        length += ((x - prev[0]) ** 2 + (y - prev[1]) ** 2) ** 0.5
        points.append((x, y))
        prev = (x, y)
        return length

    for r in range(ROWS):
        cols = range(WEEKS) if r % 2 == 0 else range(WEEKS - 1, -1, -1)
        if r > 0:
            flip_marks.append((length, 1 if r % 2 == 0 else -1))
        for c in cols:
            eat_len[(c, r)] = add_point(cell_cx(c), row_cy(r))
        if r < ROWS - 1:
            end_c = WEEKS - 1 if r % 2 == 0 else 0
            add_point(cell_cx(end_c), row_cy(r + 1))
    # Return up the left side, outside the grid, back to the start.
    flip_marks.append((length, -1))
    add_point(RETURN_X, row_cy(ROWS - 1))
    add_point(RETURN_X, row_cy(0))
    add_point(START_X, row_cy(0))

    total = length
    duration = min(max(total / SPEED, 14.0), 22.0)
    eat_times = {k: v / total * duration for k, v in eat_len.items()}

    # Rounded path through the exact points.
    path = [f"M {points[0][0]:.1f} {points[0][1]:.1f}"]
    for (x, y) in points[1:]:
        path.append(f"L {x:.1f} {y:.1f}")
    path_d = " ".join(path)

    flip_values = []
    flip_key_times = []
    current = None
    for at_len, facing in flip_marks:
        if facing != current:
            flip_values.append("1 1" if facing == 1 else "-1 1")
            flip_key_times.append(at_len / total)
            current = facing
    flip_values.append(flip_values[0])
    flip_key_times.append(1.0)
    return path_d, total, duration, eat_times, flip_values, flip_key_times


# ------------------------------------------------------------------- snake
SNAKE_BODY = ["#15803d", "#16a34a", "#22c55e", "#4ade80", "#86efac"]
SNAKE_DARK = "#052e16"
SNAKE_BELLY = "#dcfce7"
LADDER_RAIL = "#b45309"
LADDER_RUNG = "#fbbf24"

BODY_STATIONS = [  # (px behind head origin, radius)
    (6.0, 5.0), (12.0, 5.3), (18.0, 5.4), (24.0, 5.3), (30.0, 5.1),
    (36.0, 4.8), (42.0, 4.5), (48.0, 4.1), (54.0, 3.7), (60.0, 3.2),
    (66.0, 2.7), (72.0, 2.2), (78.0, 1.7),
]
TAIL_DIST = 84.0


def _station_wrap(duration, total_len, path_d, flip_values, flip_key_times,
                  dist, inner):
    off = dist * duration / total_len
    begin = f"{-off:.3f}s"
    kt = ";".join(f"{v:.4f}" for v in flip_key_times)
    vals = ";".join(flip_values)
    return f"""
  <g transform="translate({START_X},{row_cy(0):.0f})">
    <animateMotion begin="{begin}" dur="{duration:.2f}s" repeatCount="indefinite" path="{path_d}"/>
    <g>
      <animateTransform attributeName="transform" type="scale" calcMode="discrete" values="{vals}" keyTimes="{kt}" begin="{begin}" dur="{duration:.2f}s" repeatCount="indefinite"/>
{inner}
    </g>
  </g>"""


def _body_station_inner(dist, r):
    color = SNAKE_BODY[int(dist // 16) % len(SNAKE_BODY)]
    return (f'      <circle cx="0" cy="0" r="{r}" fill="{color}" '
            f'stroke="{SNAKE_DARK}" stroke-width="0.8"/>'
            f'<circle cx="-{r * 0.25:.2f}" cy="{r * 0.34:.2f}" '
            f'r="{r * 0.38:.2f}" fill="{SNAKE_BELLY}" opacity="0.5"/>')


def _tail_inner():
    return ('      <path d="M 3 0 L -11 -2.6 L -8.5 0 L -11 2.6 Z" '
            f'fill="{SNAKE_BODY[-1]}" stroke="{SNAKE_DARK}" stroke-width="0.7"/>')


def _head_inner():
    return f"""
      <g>
        <ellipse cx="0" cy="0" rx="11" ry="6.4" fill="{SNAKE_BODY[2]}" stroke="{SNAKE_DARK}" stroke-width="0.9"/>
        <ellipse cx="3" cy="2.2" rx="6.4" ry="2.5" fill="{SNAKE_BELLY}" opacity="0.65"/>
        <circle cx="5" cy="-2.6" r="1.55" fill="#052e16"/>
        <circle cx="5.5" cy="-3.1" r="0.5" fill="#ffffff"/>
        <path d="M 10.5 0.8 L 17 0.8 M 17 0.8 L 20 -1.6 M 17 0.8 L 20 3.2" fill="none" stroke="#ef4444" stroke-width="1.2" stroke-linecap="round">
          <animate attributeName="opacity" values="0;1;0;1;0" dur="1.5s" repeatCount="indefinite"/>
        </path>
      </g>"""


def snake_chain(duration, total_len, path_d, flip_values, flip_key_times):
    parts = [_station_wrap(duration, total_len, path_d, flip_values,
                           flip_key_times, TAIL_DIST, _tail_inner())]
    for dist, r in reversed(BODY_STATIONS):
        parts.append(_station_wrap(duration, total_len, path_d,
                                   flip_values, flip_key_times, dist,
                                   _body_station_inner(dist, r)))
    parts.append(_station_wrap(duration, total_len, path_d, flip_values,
                               flip_key_times, 0.0, _head_inner()))
    return "\n".join(parts)


def ladder_art():
    """Ladders aligned to grid columns and row centres."""
    ladders = [  # (column, bottom row, top row)
        (7, 6, 3), (19, 5, 2), (31, 6, 4), (43, 4, 1), (48, 6, 2),
    ]
    parts = []
    for col, r_bottom, r_top in ladders:
        x = cell_cx(col)
        y1 = row_cy(r_bottom)
        y2 = row_cy(r_top)
        parts.append(
            f'<g opacity="0.95" stroke-linecap="round">'
            f'<path d="M {x - 5:.1f} {y1:.1f} L {x - 5:.1f} {y2:.1f}" stroke="{LADDER_RAIL}" stroke-width="2.4"/>'
            f'<path d="M {x + 5:.1f} {y1:.1f} L {x + 5:.1f} {y2:.1f}" stroke="{LADDER_RAIL}" stroke-width="2.4"/>')
        steps = int(abs(y1 - y2) // PITCH)
        for i in range(1, steps + 1):
            y = y1 + (y2 - y1) * i / (steps + 1)
            parts.append(
                f'<path d="M {x - 5:.1f} {y:.1f} L {x + 5:.1f} {y:.1f}" '
                f'stroke="{LADDER_RUNG}" stroke-width="1.8"/>')
        parts.append('</g>')
    return "\n".join(parts)


# -------------------------------------------------------------------- svg
def _eat_animate(level_color, empty_color, t_eat, duration):
    marks = [
        (0.0, level_color),
        (t_eat - 0.04, level_color),
        (t_eat + 0.08, "#d3f8db"),
        (t_eat + 0.35, "#39d353"),
        (t_eat + 0.85, empty_color),
        (duration, empty_color),
    ]
    fixed = []
    last_t = -1.0
    for t, v in marks:
        t = min(max(t, 0.0), duration)
        if t <= last_t:
            if v == level_color and fixed:
                continue
            t = last_t + 0.002
            if t > duration:
                continue
        fixed.append((t, v))
        last_t = t
    if fixed[-1][0] < duration:
        fixed.append((duration, empty_color))
    values = ";".join(v for _t, v in fixed)
    key_times = ";".join(f"{t / duration:.4f}" for t, _v in fixed)
    return ('<animate attributeName="fill" dur="' + f"{duration:.2f}s"
            + '" repeatCount="indefinite" values="' + values
            + '" keyTimes="' + key_times + '"/>')


def build_svg(weeks, pal, duration, total_len, path_d, flip_values,
              flip_key_times, eat_times):
    parts = []
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {SVG_W} {SVG_H}" '
        f'width="{SVG_W}" height="{SVG_H}" role="img">')
    parts.append("<title>Contribution graph with a snakes-and-ladders snake</title>")
    frame_w = WEEKS * PITCH + 6
    frame_h = ROWS * PITCH + 6
    parts.append(
        f'<rect x="{GRID_X0 - 8}" y="{GRID_Y - 8}" width="{frame_w}" '
        f'height="{frame_h}" rx="6" fill="none" stroke="{pal["label"]}" '
        f'stroke-width="1" opacity="0.15"/>')
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
              "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    prev_month = None
    last_label_x = -100
    for c, week in enumerate(weeks):
        first_date = next((d for d in week if d[0]), None)
        if not first_date:
            continue
        m = int(first_date[0][5:7])
        if m != prev_month:
            prev_month = m
            x = GRID_X0 + c * PITCH
            if x - last_label_x < 30:
                continue
            last_label_x = x
            parts.append(
                f'<text x="{x}" y="{MONTH_LABEL_Y}" font-size="9" '
                f'fill="{pal["label"]}" font-family="Helvetica, Arial, '
                f'sans-serif">{months[m - 1]}</text>')
    for c, week in enumerate(weeks):
        for r in range(ROWS):
            dstr, count, level = week[r]
            x = GRID_X0 + c * PITCH
            y = GRID_Y + r * PITCH
            color = pal["empty"] if level == 0 else pal["levels"][level - 1]
            title = ""
            if dstr:
                plural = "s" if count != 1 else ""
                title = f"<title>{dstr}: {count} contribution{plural}</title>"
            anim = ""
            if count > 0 and (c, r) in eat_times:
                anim = _eat_animate(color, pal["empty"], eat_times[(c, r)],
                                    duration)
            parts.append(
                f'<rect x="{x}" y="{y}" width="{CELL}" height="{CELL}" '
                f'rx="2" fill="{color}">{title}{anim}</rect>')
    parts.append(ladder_art())
    parts.append(snake_chain(duration, total_len, path_d,
                             flip_values, flip_key_times))
    parts.append("</svg>")
    return "\n".join(parts)


# -------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--user", default="LlvallVeiz")
    ap.add_argument("--outdir", default="dist")
    args = ap.parse_args()

    weeks, source = fetch_calendar(args.user)
    total_contrib = sum(cell[1] for week in weeks for cell in week)
    print(f"[snake] user={args.user} source={source} "
          f"contributions(last ~53 weeks)={total_contrib}")

    path_d, total_len, duration, eat_times, flip_values, flip_key_times = \
        build_precise_route()
    print(f"[snake] path={total_len:.0f}px duration={duration:.1f}s "
          f"cells={len(eat_times)}")

    os.makedirs(args.outdir, exist_ok=True)
    outputs = {
        "github-contribution-grid-snake.svg": PALETTES["light"],
        "github-contribution-grid-snake-dark.svg": PALETTES["dark"],
    }
    for name, pal in outputs.items():
        svg = build_svg(weeks, pal, duration, total_len, path_d,
                        flip_values, flip_key_times, eat_times)
        path = os.path.join(args.outdir, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(svg)
        print(f"[snake] wrote {path} ({len(svg)} bytes)")


if __name__ == "__main__":
    main()
