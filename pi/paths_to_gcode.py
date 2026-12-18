"""
paths_to_gcode.py

Converts 2D stroke paths (JSON) into bounded G-code matching
arduino/plotter_firmware/plotter_firmware.ino.

Accepted input JSON formats:
  1) {"prompt": "...", "strokes": [{"label": "...", "points": [[x, y], ...]}]}
  2) {"strokes": [[[x, y], [x, y], ...], ...]}
  3) [[[x, y], [x, y], ...], ...]

Run a built-in calibration test (literal 40 mm square + diagonal X) without
any API key or JSON file:
  python3 pi/paths_to_gcode.py --demo-square
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import config

Point = tuple[float, float]
Stroke = list[Point]


def point_dist(a: Point, b: Point) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def clean_comment(text: str) -> str:
    # Keep single-line and comfortably shorter than Arduino's 96-byte buffer.
    one_line = " ".join(text.replace(";", ",").split())
    limit = config.MAX_COMMENT_LEN - 2  # leave room for "; "
    if len(one_line) > limit:
        one_line = one_line[: limit - 3] + "..."
    return f"; {one_line}"


def clamp_to_bed(x: float, y: float) -> Point:
    # Floor bed limits to 2 decimals so formatted output never rounds above max.
    max_x = math.floor(config.BED_MAX_X_MM * 100.0) / 100.0
    max_y = math.floor(config.BED_MAX_Y_MM * 100.0) / 100.0
    cx = round(max(0.0, min(max_x, x)), 2)
    cy = round(max(0.0, min(max_y, y)), 2)
    if cx == 0.0:
        cx = 0.0
    if cy == 0.0:
        cy = 0.0
    return (cx, cy)


def parse_points(raw_pts: Any) -> tuple[Stroke, int]:
    pts: Stroke = []
    bad = 0
    if not isinstance(raw_pts, list):
        return pts, 1

    for item in raw_pts:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            bad += 1
            continue
        try:
            x = float(item[0])
            y = float(item[1])
        except (TypeError, ValueError):
            bad += 1
            continue
        if not (math.isfinite(x) and math.isfinite(y)):
            bad += 1
            continue
        pts.append((x, y))
    return pts, bad


def load_strokes(path: Path) -> tuple[list[Stroke], str]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    prompt = ""
    if isinstance(data, dict):
        prompt = str(data.get("prompt", "")).strip()
        raw_list = data.get("strokes", [])
    elif isinstance(data, list):
        raw_list = data
    else:
        raise ValueError("Input JSON must be a dict with 'strokes' or a list of strokes.")

    strokes: list[Stroke] = []
    skipped_pts = 0
    skipped_strokes = 0

    for entry in raw_list:
        raw_pts = entry.get("points", []) if isinstance(entry, dict) else entry
        pts, bad = parse_points(raw_pts)
        skipped_pts += bad
        if len(pts) < 2:
            skipped_strokes += 1
            continue
        strokes.append(pts)

    if skipped_pts > 0:
        print(f"Warning: ignored {skipped_pts} invalid point(s).")
    if skipped_strokes > 0:
        print(f"Warning: dropped {skipped_strokes} stroke(s) with fewer than 2 valid points.")
    if not strokes:
        raise ValueError("No drawable strokes found in input JSON.")

    return strokes, prompt


def fit_strokes_to_bed(strokes: list[Stroke], flip_y: bool | None = None) -> list[Stroke]:
    if flip_y is None:
        flip_y = config.FLIP_Y

    margin = config.MARGIN_MM
    usable_w = config.BED_MAX_X_MM - 2.0 * margin
    usable_h = config.BED_MAX_Y_MM - 2.0 * margin
    if usable_w <= 0.0 or usable_h <= 0.0:
        raise ValueError("MARGIN_MM is too large for the configured bed size.")

    all_x = [p[0] for s in strokes for p in s]
    all_y = [p[1] for s in strokes for p in s]
    min_x, max_x = min(all_x), max(all_x)
    min_y, max_y = min(all_y), max(all_y)

    src_w = max_x - min_x
    src_h = max_y - min_y

    if src_w <= 0.0 and src_h <= 0.0:
        scale = 1.0
    elif src_w <= 0.0:
        scale = usable_h / src_h
    elif src_h <= 0.0:
        scale = usable_w / src_w
    else:
        scale = min(usable_w / src_w, usable_h / src_h)

    offset_x = margin + (usable_w - src_w * scale) / 2.0
    offset_y = margin + (usable_h - src_h * scale) / 2.0

    fitted: list[Stroke] = []
    for stroke in strokes:
        new_stroke: Stroke = []
        for x, y in stroke:
            nx = offset_x + (x - min_x) * scale
            ny_raw = (max_y - y) if flip_y else (y - min_y)
            ny = offset_y + ny_raw * scale
            new_stroke.append(clamp_to_bed(nx, ny))
        fitted.append(new_stroke)
    return fitted


def simplify_short_segments(strokes: list[Stroke], min_seg: float) -> list[Stroke]:
    cleaned: list[Stroke] = []
    for stroke in strokes:
        if len(stroke) < 2:
            continue
        kept: Stroke = [stroke[0]]
        for pt in stroke[1:]:
            if point_dist(kept[-1], pt) >= min_seg:
                kept.append(pt)

        # Keep the final endpoint when it nudges a loop closed without adding noise.
        end_pt = stroke[-1]
        if len(kept) >= 2 and point_dist(kept[-1], end_pt) > 0.05:
            kept[-1] = end_pt
        elif len(kept) == 1 and point_dist(kept[0], end_pt) >= min_seg:
            kept.append(end_pt)

        if len(kept) >= 2:
            cleaned.append(kept)
    return cleaned


def reorder_strokes(strokes: list[Stroke], start_pos: Point = (0.0, 0.0)) -> list[Stroke]:
    remaining = list(strokes)
    ordered: list[Stroke] = []
    cur = start_pos

    while remaining:
        best_idx = 0
        best_flip = False
        best_d2 = float("inf")

        for i, s in enumerate(remaining):
            d2_start = (s[0][0] - cur[0]) ** 2 + (s[0][1] - cur[1]) ** 2
            if d2_start < best_d2:
                best_d2 = d2_start
                best_idx = i
                best_flip = False

            d2_end = (s[-1][0] - cur[0]) ** 2 + (s[-1][1] - cur[1]) ** 2
            if d2_end < best_d2:
                best_d2 = d2_end
                best_idx = i
                best_flip = True

        chosen = remaining.pop(best_idx)
        if best_flip:
            chosen = list(reversed(chosen))
        ordered.append(chosen)
        cur = chosen[-1]

    return ordered


def strokes_to_gcode(
    strokes: list[Stroke],
    prompt: str = "",
    fit: bool = True,
    reorder: bool | None = None,
    flip_y: bool | None = None,
) -> tuple[list[str], dict[str, Any]]:
    if reorder is None:
        reorder = config.REORDER_STROKES

    if fit:
        working = fit_strokes_to_bed(strokes, flip_y=flip_y)
    else:
        working = [[clamp_to_bed(x, y) for x, y in s] for s in strokes]

    working = simplify_short_segments(working, config.MIN_SEGMENT_MM)
    if not working:
        raise ValueError("All strokes vanished after MIN_SEGMENT_MM filtering.")

    if reorder:
        working = reorder_strokes(working, start_pos=(0.0, 0.0))

    lines: list[str] = [
        clean_comment("DIY Pen Plotter (scrap) G-code"),
        clean_comment(f"Bed: {config.BED_MAX_X_MM:.0f}x{config.BED_MAX_Y_MM:.0f} mm"),
    ]
    if prompt:
        lines.append(clean_comment(f"Prompt: {prompt}"))
    lines.extend([
        clean_comment("Park pen at bottom-left (0,0) before streaming"),
        "M5",
        "G92 X0 Y0",
    ])

    cur: Point = (0.0, 0.0)
    pen_down = False
    draw_mm = 0.0
    travel_mm = 0.0
    pen_lifts = 0
    pen_drops = 0
    points_out = 0
    feed_set = False

    def emit_g1(pt: Point) -> None:
        nonlocal feed_set
        if not feed_set:
            lines.append(f"G1 X{pt[0]:.2f} Y{pt[1]:.2f} F{config.DRAW_FEED_MM_MIN:.0f}")
            feed_set = True
        else:
            lines.append(f"G1 X{pt[0]:.2f} Y{pt[1]:.2f}")

    for stroke in working:
        start = stroke[0]
        gap = point_dist(cur, start)

        if pen_down and gap <= config.JOIN_TOLERANCE_MM:
            if gap > 0.02:
                emit_g1(start)
                draw_mm += gap
                cur = start
                points_out += 1
        else:
            if pen_down:
                lines.append("M5")
                pen_down = False
                pen_lifts += 1

            if gap > 0.02:
                lines.append(f"G0 X{start[0]:.2f} Y{start[1]:.2f}")
                travel_mm += gap
                cur = start

            lines.append(f"M3 S{config.PEN_DOWN_ANGLE}")
            pen_down = True
            pen_drops += 1
            points_out += 1

        for pt in stroke[1:]:
            seg = point_dist(cur, pt)
            if seg <= 0.02:
                continue
            emit_g1(pt)
            draw_mm += seg
            cur = pt
            points_out += 1

    if pen_down:
        lines.append("M5")
        pen_lifts += 1

    return_dist = point_dist(cur, (0.0, 0.0))
    if return_dist > 0.02:
        lines.append("G0 X0.00 Y0.00")
        travel_mm += return_dist

    lines.append("M18")

    # Rough linear estimate; ignores firmware start/stop ramps and backlash take-up.
    est_sec = (
        (draw_mm / config.DRAW_FEED_MM_MIN) * 60.0
        + (travel_mm / config.RAPID_FEED_MM_MIN) * 60.0
        + (pen_lifts + pen_drops) * config.PEN_SETTLE_SEC
    )

    stats = {
        "strokes": len(working),
        "points": points_out,
        "draw_mm": round(draw_mm, 1),
        "travel_mm": round(travel_mm, 1),
        "pen_lifts": pen_lifts,
        "pen_drops": pen_drops,
        "est_time_sec": round(est_sec, 1),
    }
    return lines, stats


def build_demo_square() -> list[Stroke]:
    # Literal 40x40 mm square + X diagonals offset 10 mm from the origin
    # for ruler steps/mm and rubber-belt backlash checks.
    x0, y0, side = 10.0, 10.0, 40.0
    x1, y1 = x0 + side, y0 + side
    return [
        [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)],
        [(x0, y0), (x1, y1)],
        [(x1, y0), (x0, y1)],
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert stroke JSON to plotter G-code.")
    parser.add_argument("-i", "--input", type=Path, help="Path to input stroke JSON file.")
    parser.add_argument("-o", "--output", type=Path, help="Output .gcode path.")
    parser.add_argument("--no-reorder", action="store_true", help="Keep original stroke order.")
    parser.add_argument("--no-fit", action="store_true", help="Use raw mm coordinates instead of scaling.")
    parser.add_argument("--flip-y", action="store_true", help="Flip Y axis (for top-left origin inputs).")
    parser.add_argument("--demo-square", action="store_true", help="Generate a 40 mm calibration square + X.")
    args = parser.parse_args()

    if args.demo_square:
        strokes = build_demo_square()
        prompt = "40 mm calibration square + diagonals"
        fit = False
        default_out = config.OUTPUT_DIR / "calibration_square.gcode"
    else:
        if not args.input:
            parser.error("Provide --input <file.json> or use --demo-square.")
        strokes, prompt = load_strokes(args.input)
        fit = not args.no_fit
        default_out = config.OUTPUT_DIR / f"{args.input.stem}.gcode"

    out_path = args.output or default_out
    out_path.parent.mkdir(parents=True, exist_ok=True)

    lines, stats = strokes_to_gcode(
        strokes,
        prompt=prompt,
        fit=fit,
        reorder=not args.no_reorder,
        flip_y=True if args.flip_y else None,
    )

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"Saved: {out_path}")
    print(f"Strokes: {stats['strokes']} | Points: {stats['points']} | Pen drops: {stats['pen_drops']}")
    print(f"Draw distance: {stats['draw_mm']} mm | Travel distance: {stats['travel_mm']} mm")
    print(f"Rough run time: ~{stats['est_time_sec']} s (ignores firmware ramps and backlash)")


if __name__ == "__main__":
    main()
