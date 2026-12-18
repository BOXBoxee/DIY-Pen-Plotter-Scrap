"""
prompt_to_paths.py

Turns a plain-English prompt into plotter-ready stroke JSON, G-code,
and a PNG preview rendered straight from the emitted G-code.

Usage (requires GEMINI_API_KEY in your environment or repo-root .env):
  python3 pi/prompt_to_paths.py "two airplanes dogfighting"

Offline sample (no API key needed):
  python3 pi/prompt_to_paths.py --demo-dogfight
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
from pathlib import Path
from typing import Any

import config
from paths_to_gcode import Stroke, strokes_to_gcode

CANVAS_SIZE = 100.0

SYSTEM_INSTRUCTION = """You convert short drawing prompts into simple line art for a 2-axis DIY pen plotter.

Rules:
- Return only drawable polyline strokes (no filled areas, shading, gradients, or text labels inside the art).
- Use a square Cartesian canvas where X and Y both range from 0 to 100, with (0, 0) at the bottom-left and (100, 100) at the top-right.
- Keep the composition clear and recognizable with bold silhouettes, leaving roughly 5 units of breathing room from the edges.
- Target roughly 10 to 35 clean strokes and keep point counts modest (around 3 to 20 points per stroke) so a rubber-belt plotter draws smoothly without shaking.
- Order each stroke's points sequentially so lines connect properly; close outlines by repeating the starting point at the end."""

# Kept flat and constraint-free so the structured output schema stays reliable.
STROKE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "strokes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "label": {"type": "string"},
                    "points": {
                        "type": "array",
                        "items": {
                            "type": "array",
                            "items": {"type": "number"},
                        },
                    },
                },
                "required": ["label", "points"],
            },
        },
    },
    "required": ["title", "strokes"],
}

TOKEN_RE = re.compile(r"([GMXY])(-?\d+(?:\.\d+)?)")


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return slug[:40] or "plot"


def load_api_key() -> str:
    try:
        from dotenv import load_dotenv

        load_dotenv(config.REPO_ROOT / ".env")
    except ImportError:
        pass

    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "GEMINI_API_KEY is not set. Export it in your shell or add it to a "
            "repo-root .env file (which is gitignored)."
        )
    return key


def fetch_strokes_from_gemini(prompt: str, model: str) -> tuple[list[dict[str, Any]], str]:
    from google import genai

    api_key = load_api_key()
    client = genai.Client(api_key=api_key)

    user_input = (
        f"Draw this scene as clean pen-plotter line art on a 0..{int(CANVAS_SIZE)} "
        f"square canvas (origin bottom-left): {prompt}"
    )

    # Thinking tokens count toward max_output_tokens, so leave max_output_tokens
    # unset to avoid cutting the JSON array off mid-stroke.
    interaction = client.interactions.create(
        model=model,
        system_instruction=SYSTEM_INSTRUCTION,
        input=user_input,
        store=False,
        generation_config={
            "temperature": 0.4,
            "thinking_level": "medium",
        },
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": STROKE_SCHEMA,
        },
    )

    raw_text = (interaction.output_text or "").strip()
    if not raw_text:
        raise RuntimeError("Gemini returned an empty response.")

    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        preview = raw_text[:240].replace("\n", " ")
        raise RuntimeError(f"Could not parse Gemini JSON output ({exc}): {preview}") from exc

    raw_strokes = payload.get("strokes", [])
    if not isinstance(raw_strokes, list) or not raw_strokes:
        raise RuntimeError("Gemini response did not contain any strokes.")

    title = str(payload.get("title", prompt)).strip() or prompt
    return raw_strokes, title


def validate_strokes(raw_strokes: list[dict[str, Any]]) -> tuple[list[Stroke], list[dict[str, Any]]]:
    clean_strokes: list[Stroke] = []
    json_strokes: list[dict[str, Any]] = []

    for entry in raw_strokes:
        label = str(entry.get("label", "stroke")).strip() or "stroke"
        raw_pts = entry.get("points", [])
        if not isinstance(raw_pts, list):
            continue

        pts: Stroke = []
        for pt in raw_pts:
            if not isinstance(pt, (list, tuple)) or len(pt) < 2:
                continue
            try:
                x = float(pt[0])
                y = float(pt[1])
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(x) and math.isfinite(y)):
                continue
            pts.append((round(x, 2), round(y, 2)))

        if len(pts) >= 2:
            clean_strokes.append(pts)
            json_strokes.append(
                {"label": label, "points": [[x, y] for x, y in pts]}
            )

    if not clean_strokes:
        raise ValueError("No valid strokes left after filtering.")
    return clean_strokes, json_strokes


def _transform_points(
    local_pts: list[tuple[float, float]],
    cx: float,
    cy: float,
    scale: float,
    angle_deg: float,
) -> list[list[float]]:
    rad = math.radians(angle_deg)
    c, s = math.cos(rad), math.sin(rad)
    out: list[list[float]] = []
    for lx, ly in local_pts:
        wx = cx + scale * (lx * c - ly * s)
        wy = cy + scale * (lx * s + ly * c)
        out.append([round(wx, 2), round(wy, 2)])
    return out


def _plane_strokes(
    prefix: str,
    cx: float,
    cy: float,
    scale: float,
    angle_deg: float,
) -> list[dict[str, Any]]:
    # Top-down fighter silhouette facing +X in local coordinates.
    parts = {
        "fuselage": [
            (-10.0, -0.7), (-3.0, -1.3), (5.0, -1.0), (10.0, 0.0),
            (5.0, 1.0), (-3.0, 1.3), (-10.0, 0.7), (-10.0, -0.7),
        ],
        "wing_r": [(3.0, 1.1), (-2.0, 8.8), (-4.4, 8.8), (-3.2, 1.2)],
        "wing_l": [(3.0, -1.1), (-2.0, -8.8), (-4.4, -8.8), (-3.2, -1.2)],
        "tail_r": [(-6.5, 0.9), (-9.2, 4.3), (-10.4, 4.3), (-9.6, 0.7)],
        "tail_l": [(-6.5, -0.9), (-9.2, -4.3), (-10.4, -4.3), (-9.6, -0.7)],
        "canopy": [(1.5, -0.5), (4.8, -0.35), (5.8, 0.0), (4.8, 0.35), (1.5, 0.5), (1.5, -0.5)],
    }
    return [
        {
            "label": f"{prefix}_{name}",
            "points": _transform_points(pts, cx, cy, scale, angle_deg),
        }
        for name, pts in parts.items()
    ]


def build_demo_dogfight() -> tuple[list[dict[str, Any]], str]:
    strokes: list[dict[str, Any]] = []

    p1 = (30.0, 34.0, 1.05, 38.0)
    p2 = (70.0, 68.0, 1.05, 20.0)
    strokes.extend(_plane_strokes("chaser", *p1))
    strokes.extend(_plane_strokes("lead", *p2))

    # Sweeping contrails starting behind each plane's tail.
    trail_1 = _transform_points(
        [(-11.8, 0.0), (-16.0, -1.2), (-20.0, -4.0), (-23.0, -8.5), (-25.0, -14.0)],
        *p1,
    )
    trail_2 = _transform_points(
        [(-11.8, 0.0), (-16.5, 1.5), (-21.0, 4.8), (-25.0, 9.5)],
        *p2,
    )
    strokes.append({"label": "chaser_trail", "points": trail_1})
    strokes.append({"label": "lead_trail", "points": trail_2})

    # Dashed tracer line from chaser nose toward lead aircraft.
    nose_1 = _transform_points([(11.5, 0.0)], *p1)[0]
    tail_2 = _transform_points([(-11.0, 0.0)], *p2)[0]
    for t0, t1 in ((0.14, 0.28), (0.40, 0.54), (0.66, 0.80)):
        ax = round(nose_1[0] + (tail_2[0] - nose_1[0]) * t0, 2)
        ay = round(nose_1[1] + (tail_2[1] - nose_1[1]) * t0, 2)
        bx = round(nose_1[0] + (tail_2[0] - nose_1[0]) * t1, 2)
        by = round(nose_1[1] + (tail_2[1] - nose_1[1]) * t1, 2)
        strokes.append({"label": "tracer", "points": [[ax, ay], [bx, by]]})

    # Simple cloud puffs for background depth.
    cloud = [
        [14.0, 76.0], [18.0, 79.0], [23.0, 78.5], [27.0, 81.5],
        [33.0, 79.0], [36.0, 76.0], [14.0, 76.0],
    ]
    strokes.append({"label": "cloud", "points": cloud})
    return strokes, "Two airplanes dogfighting (offline sample)"


def render_gcode_preview(gcode_lines: list[str], out_png: Path, title: str) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import LineCollection
    from matplotlib.patches import Rectangle

    cur_x, cur_y = 0.0, 0.0
    pen_down = False
    draw_segs: list[tuple[tuple[float, float], tuple[float, float]]] = []
    travel_segs: list[tuple[tuple[float, float], tuple[float, float]]] = []

    for raw_line in gcode_lines:
        line = raw_line.split(";", 1)[0].strip().upper()
        if not line:
            continue

        tokens = TOKEN_RE.findall(line)
        if not tokens:
            continue

        cmd_type, cmd_num = tokens[0][0], int(float(tokens[0][1]))
        params = {k: float(v) for k, v in tokens[1:]}

        if cmd_type == "M":
            if cmd_num == 3:
                pen_down = True
            elif cmd_num in (5, 112):
                pen_down = False
            continue

        if cmd_type == "G":
            if cmd_num == 92:
                cur_x = params.get("X", 0.0)
                cur_y = params.get("Y", 0.0)
                continue
            if cmd_num in (0, 1):
                nxt_x = params.get("X", cur_x)
                nxt_y = params.get("Y", cur_y)
                if (nxt_x, nxt_y) != (cur_x, cur_y):
                    seg = ((cur_x, cur_y), (nxt_x, nxt_y))
                    if cmd_num == 1 and pen_down:
                        draw_segs.append(seg)
                    else:
                        travel_segs.append(seg)
                    cur_x, cur_y = nxt_x, nxt_y

    fig, ax = plt.subplots(figsize=(6.4, 6.4), dpi=160)
    fig.patch.set_facecolor("white")

    # Bed outline and usable margin box
    ax.add_patch(
        Rectangle(
            (0.0, 0.0),
            config.BED_MAX_X_MM,
            config.BED_MAX_Y_MM,
            fill=False,
            edgecolor="#333333",
            linewidth=1.4,
            label="Bed bounds",
        )
    )
    m = config.MARGIN_MM
    ax.add_patch(
        Rectangle(
            (m, m),
            config.BED_MAX_X_MM - 2.0 * m,
            config.BED_MAX_Y_MM - 2.0 * m,
            fill=False,
            edgecolor="#999999",
            linestyle="--",
            linewidth=0.9,
            label="Margin",
        )
    )

    if travel_segs:
        ax.add_collection(
            LineCollection(
                travel_segs,
                colors="#BDBDBD",
                linewidths=0.7,
                linestyles="dotted",
                label="Pen-up travel",
            )
        )
    if draw_segs:
        ax.add_collection(
            LineCollection(
                draw_segs,
                colors="#1565C0",
                linewidths=1.4,
                label="Pen-down draw",
            )
        )

    ax.scatter([0.0], [0.0], color="#2E7D32", s=40, zorder=5, label="Origin (0, 0)")
    ax.set_xlim(-5.0, config.BED_MAX_X_MM + 5.0)
    ax.set_ylim(-5.0, config.BED_MAX_Y_MM + 5.0)
    ax.set_aspect("equal", adjustable="box")
    ax.set_xlabel("X (mm)")
    ax.set_ylabel("Y (mm)")
    ax.set_title(title, fontsize=11, fontweight="bold")
    ax.grid(True, alpha=0.25)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.10), ncol=3, fontsize=8)

    plt.tight_layout()
    fig.savefig(out_png, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate pen-plotter strokes and G-code from a prompt.")
    parser.add_argument("prompt", nargs="?", help='What to draw, e.g. "two airplanes dogfighting"')
    parser.add_argument("--model", default=config.GEMINI_MODEL, help=f"Gemini model ID (default: {config.GEMINI_MODEL})")
    parser.add_argument("--demo-dogfight", action="store_true", help="Use built-in offline dogfight sample (no API key).")
    parser.add_argument("--no-reorder", action="store_true", help="Keep original stroke order.")
    parser.add_argument("--no-preview", action="store_true", help="Skip saving the PNG preview.")
    parser.add_argument("--out-dir", type=Path, default=config.OUTPUT_DIR, help="Directory for JSON, G-code, and PNG.")
    args = parser.parse_args()

    if args.demo_dogfight:
        raw_strokes, title = build_demo_dogfight()
        prompt_text = "two airplanes dogfighting"
        stem = "dogfight_sample"
    else:
        if not args.prompt:
            parser.error('Pass a prompt string or use --demo-dogfight.')
        prompt_text = args.prompt.strip()
        stem = slugify(prompt_text)
        print(f"Calling {args.model}...")
        raw_strokes, title = fetch_strokes_from_gemini(prompt_text, args.model)

    clean_strokes, json_strokes = validate_strokes(raw_strokes)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.out_dir / f"{stem}.json"
    gcode_path = args.out_dir / f"{stem}.gcode"
    png_path = args.out_dir / f"{stem}_preview.png"

    payload = {
        "prompt": prompt_text,
        "title": title,
        "canvas": [CANVAS_SIZE, CANVAS_SIZE],
        "strokes": json_strokes,
    }
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    gcode_lines, stats = strokes_to_gcode(
        clean_strokes,
        prompt=prompt_text,
        fit=True,
        reorder=not args.no_reorder,
    )
    gcode_path.write_text("\n".join(gcode_lines) + "\n", encoding="utf-8")

    print(f"Title   : {title}")
    print(f"JSON    : {json_path}")
    print(f"G-code  : {gcode_path}")
    print(f"Stats   : {stats['strokes']} strokes | {stats['points']} pts | {stats['draw_mm']} mm draw | ~{stats['est_time_sec']} s")

    if not args.no_preview:
        render_gcode_preview(gcode_lines, png_path, title)
        print(f"Preview : {png_path}")


if __name__ == "__main__":
    main()
