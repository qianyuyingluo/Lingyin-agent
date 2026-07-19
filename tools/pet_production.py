"""Reusable high-resolution production pipeline for Lingyin Office Assistant.

Each independent animation state owns a folder under pipeline/actions/<state>:
  prompt.md       generation specification
  layout-guide.png deterministic grid guide
  source.png      generated action sheet (kept unchanged)
  raw/*.png       grid cells after border-connected background removal
  frames/*.png    normalized 768x832 transparent frames
  metadata.json   extraction evidence

Derived states such as running-left own only deterministic frames and metadata;
their pixels come from the declared source state instead of a second source.png.

The pipeline never invents missing visual frames. Image generation remains a
separate visual step; this script deterministically crops, keys, normalizes,
assembles, validates and previews already-created action sheets.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any, Iterable

import cv2
import numpy as np
from PIL import Image, ImageDraw


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PIPELINE_ROOT = PROJECT_ROOT / "pipeline"
CONFIG_PATH = PIPELINE_ROOT / "config.json"


def read_config() -> dict[str, Any]:
    with CONFIG_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def state_dir(state_id: str) -> Path:
    return PIPELINE_ROOT / "actions" / state_id


def runtime_frame_count(state: dict[str, Any]) -> int:
    return int(state.get("runtime_count", state["count"]))


def runtime_frame_durations(state: dict[str, Any]) -> list[int]:
    return [int(value) for value in state.get("runtime_durations", state["durations"])]


def runtime_frames_dir(state: dict[str, Any]) -> Path:
    folder_name = str(state.get("runtime_frames_dir", "frames"))
    return state_dir(state["id"]) / folder_name


def parse_hex_color(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    if len(value) != 6:
        raise ValueError(f"invalid RGB color: {value}")
    return tuple(int(value[index : index + 2], 16) for index in (0, 2, 4))


def load_rgba(path: Path) -> Image.Image:
    with Image.open(path) as image:
        return image.convert("RGBA")


def save_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def current_reference_hash() -> str:
    canonical = PIPELINE_ROOT / "references" / "canonical-sheet.png"
    if not canonical.is_file():
        raise FileNotFoundError(f"missing canonical reference: {canonical}")
    return sha256_file(canonical)


def make_prompt(config: dict[str, Any], state: dict[str, Any]) -> str:
    mirror_of = state.get("mirror_of")
    if mirror_of:
        return f"""# Deterministic derived animation: {state['id']}

Do not generate or approve an independent source image for this state.
The production pipeline derives frame 00 through frame {state['count'] - 1:02d}
from the same-index frames of `{mirror_of}` using an exact horizontal mirror.
Frame order and durations are preserved.
"""
    columns, rows = state["grid"]
    frame_count = state["count"]
    unused = columns * rows - frame_count
    unused_line = (
        f"Leave the final {unused} grid cell completely empty with only the green background."
        if unused
        else "Every grid cell contains exactly one pose."
    )
    if state["id"] == "running-right":
        direction_line = "Direction lock: every single pose faces and travels toward the viewer's RIGHT; nose, chest, knees and toes must all point right. Never include a left-facing pose."
        gait_line = "Gait phase lock: frames 0-3 use LEFT-leg-forward contact, down, passing and up; frames 4-7 repeat the same four phase geometries with the RIGHT leg forward. Within each 384px cell, keep approximate shoe-center spans at 190px, 150px, 45px and 95px for contact, down, passing and up. Frame pairs 0/4, 1/5, 2/6 and 3/7 must match in stride length, knee bend and pelvis height, changing only the anatomical leading leg. At least one shoe touches the shared baseline in every frame. Open the robe around the calves enough for the alternating ankles and feet to read at 192x208."
    elif state["id"] == "running-left":
        direction_line = "Direction lock: every single pose faces and travels toward the viewer's LEFT; nose, chest, knees and toes must all point left. Never include a right-facing pose."
        gait_line = "Gait phase lock: frames 0-3 use RIGHT-leg-forward contact, down, passing and up; frames 4-7 repeat the same four phase geometries with the LEFT leg forward. Within each 384px cell, keep approximate shoe-center spans at 190px, 150px, 45px and 95px for contact, down, passing and up. Frame pairs 0/4, 1/5, 2/6 and 3/7 must match in stride length, knee bend and pelvis height, changing only the anatomical leading leg. At least one shoe touches the shared baseline in every frame. Open the robe around the calves enough for the alternating ankles and feet to read at 192x208."
    else:
        direction_line = "Camera lock: keep the same front or three-quarter camera orientation across the sequence."
        gait_line = ""
    if state["id"] == "running-left" and state["grid"] == [2, 4]:
        pose_geometry = (
            "Keep each pose around 50-56% of cell height and place it in the upper-middle of the cell, "
            "leaving at least 70 source pixels of clean background at both side edges, at least 18 pixels "
            "above the hair, and a conspicuous 80-pixel green band below the lowest shoe or ribbon."
        )
    elif state["id"] in {"running-right", "running-left", "failed"}:
        pose_geometry = (
            "Keep each pose around 64-70% of cell height and narrow enough to leave at least "
            "60 source pixels of clean background at both side edges and 40 pixels at top and bottom."
        )
    elif state["id"] == "jumping":
        pose_geometry = (
            "Keep each pose around 62-68% of cell height with at least 55 source pixels of clean "
            "background at the side edges and 40 pixels at the top and bottom, while preserving the "
            "required vertical lift between frames."
        )
    else:
        pose_geometry = (
            "Keep each pose around 64-70% of cell height, vertically centered rather than grounded, "
            "with at least 60 source pixels of clean background between every body part and every "
            "cell boundary, including a clearly visible green band below both shoes."
        )
    proportion_lock = (
        "Cross-state proportion lock: match the canonical idle reference's head width, head height, "
        "shoulder width, head-to-body ratio and full-body scale exactly. All four figures must share "
        "the same head-to-shoe height and foot baseline within 1%; only the free arm pose may change "
        "substantially between frames."
        if state["id"] == "waving"
        else ""
    )
    return f"""Generate one high-resolution animation action sheet for the desktop assistant 绫音.

Reference roles:
- canonical-sheet.png: authoritative character identity, outfit, face, palette, fan design, 1:5 head-to-body proportion, line quality and rendering style.
- layout-guide.png: layout-only construction guide; do not copy its lines, boxes or marks.

Action state: {state['id']}
Motion sequence: {state['motion']}.
Exact layout: {frame_count} full-body poses in a {columns}-column by {rows}-row reading-order grid on one 1536x1024 landscape image. {unused_line}
{direction_line}
{gait_line}
{proportion_lock}

Identity lock: preserve the exact same young anime woman from the canonical reference: long silver-lavender hair, wispy bangs, the same side braid and violet-blue floral hair ornament, violet-blue eyes, the same gentle facial features, pale blue-and-white Hanfu with wide layered sleeves, a blue-lavender chest band and waist ribbons, long trailing hair ribbons, a gold-and-blue front tassel, white embroidered shoes, and the same round embroidered decorative fan. Keep the fan in her anatomical right hand in every frame and keep her other hand free for gestures. Preserve the same refined soft anime illustration style and realistic non-chibi 1:5 to 1:6 proportions.

Pose production: one complete separated character per grid cell, centered within that cell, consistent scale and foot baseline except where the action requires vertical displacement. {pose_geometry} Each frame must be a real sequential pose, not duplicate copies. No body part may touch or cross into another cell.

Background: perfectly flat solid {config['background']} chroma-key background. No white background, shadows, floor, gradient, texture, glow, reflection or scenery. Do not use the key color on the character. No visible grid, boxes, labels, frame numbers, text or watermark.

Avoid: chibi or oversized head, identity drift, costume redesign, fan redesign, missing limbs, extra limbs, cropped feet, detached effects, motion lines, speed lines, dust, floating symbols, blur, overlapping poses, or inconsistent camera scale.
"""


def create_layout_guide(path: Path, state: dict[str, Any], size: tuple[int, int], background: tuple[int, int, int]) -> None:
    width, height = size
    columns, rows = state["grid"]
    guide = Image.new("RGB", size, background)
    draw = ImageDraw.Draw(guide)
    line = tuple(max(0, channel - 80) for channel in background)
    safe = tuple(max(0, channel - 35) for channel in background)
    cell_width = width / columns
    cell_height = height / rows
    for column in range(1, columns):
        x = round(column * cell_width)
        draw.line((x, 0, x, height), fill=line, width=3)
    for row in range(1, rows):
        y = round(row * cell_height)
        draw.line((0, y, width, y), fill=line, width=3)
    safe_margin_x = 0.17
    safe_margin_top = 0.08 if state["id"] == "jumping" else 0.13
    safe_margin_bottom = safe_margin_top
    if state["id"] == "running-left" and state["grid"] == [2, 4]:
        safe_margin_x = 0.15
        safe_margin_top = 0.04
        safe_margin_bottom = 0.34
    for index in range(columns * rows):
        row, column = divmod(index, columns)
        left = round(column * cell_width + cell_width * safe_margin_x)
        right = round((column + 1) * cell_width - cell_width * safe_margin_x)
        top = round(row * cell_height + cell_height * safe_margin_top)
        bottom = round((row + 1) * cell_height - cell_height * safe_margin_bottom)
        if index < state["count"]:
            draw.rectangle((left, top, right, bottom), outline=safe, width=3)
    path.parent.mkdir(parents=True, exist_ok=True)
    guide.save(path, "PNG")


def create_gait_phase_guide(
    path: Path,
    direction: str,
    size: tuple[int, int],
    grid: tuple[int, int] = (4, 2),
) -> None:
    if direction not in {"right", "left"}:
        raise ValueError(f"unsupported gait direction: {direction}")
    width, height = size
    columns, rows = grid
    if columns * rows != 8:
        raise ValueError(f"gait guide grid must contain 8 cells: {grid}")
    cell_width, cell_height = width // columns, height // rows
    scale_x = min(cell_width / 384.0, 1.5)
    scale_y = cell_height / 512.0
    stroke_scale = max(0.5, min(scale_x, scale_y))
    guide = Image.new("RGB", size, (246, 246, 246))
    draw = ImageDraw.Draw(guide)
    for column in range(1, columns):
        draw.line((column * cell_width, 0, column * cell_width, height), fill=(205, 205, 205), width=3)
    for row in range(1, rows):
        draw.line((0, row * cell_height, width, row * cell_height), fill=(205, 205, 205), width=3)

    # (left knee, left ankle, right knee, right ankle, body drop). Colors are
    # anatomy labels only; prompts explicitly forbid copying them into artwork.
    phases = [
        ((40, 65), (105, 160), (-25, 75), (-75, 150), 0),
        ((35, 60), (80, 145), (-20, 65), (-60, 140), 18),
        ((-10, 65), (-30, 155), (15, 60), (25, 145), 4),
        ((-25, 70), (-80, 150), (55, 35), (85, 95), -8),
        ((-25, 75), (-75, 150), (40, 65), (105, 160), 0),
        ((-20, 65), (-60, 140), (35, 60), (80, 145), 18),
        ((15, 60), (25, 145), (-10, 65), (-30, 155), 4),
        ((55, 35), (85, 95), (-25, 70), (-80, 150), -8),
    ]
    mirror = 1 if direction == "right" else -1
    toe = 24 * mirror
    for index, (left_knee, left_ankle, right_knee, right_ankle, body_drop) in enumerate(phases):
        row, column = divmod(index, columns)
        cell_left, cell_top = column * cell_width, row * cell_height
        center_x = cell_left + cell_width // 2
        pelvis_y = cell_top + round((270 + body_drop) * scale_y)
        head_y = cell_top + round((92 + body_drop) * scale_y)

        arrow_length = round(75 * scale_x)
        arrow_y = cell_top + round(42 * scale_y)
        arrow_start = center_x - arrow_length * mirror
        arrow_end = center_x + arrow_length * mirror
        arrow_head_x = round(22 * scale_x)
        arrow_head_y = max(6, round(12 * scale_y))
        draw.line((arrow_start, arrow_y, arrow_end, arrow_y), fill=(80, 80, 80), width=max(3, round(7 * stroke_scale)))
        draw.polygon(
            [
                (arrow_end, arrow_y),
                (arrow_end - arrow_head_x * mirror, arrow_y - arrow_head_y),
                (arrow_end - arrow_head_x * mirror, arrow_y + arrow_head_y),
            ],
            fill=(80, 80, 80),
        )

        head_radius_x = round(34 * scale_x)
        head_radius_y = max(8, round(34 * scale_y))
        draw.ellipse(
            (center_x - head_radius_x, head_y - head_radius_y, center_x + head_radius_x, head_y + head_radius_y),
            outline=(55, 55, 55),
            width=max(3, round(9 * stroke_scale)),
        )
        draw.line((center_x, head_y + head_radius_y, center_x, pelvis_y), fill=(55, 55, 55), width=max(4, round(13 * stroke_scale)))
        shoulder_x = round(48 * scale_x)
        shoulder_y = head_y + round(75 * scale_y)
        draw.line((center_x - shoulder_x, shoulder_y, center_x + shoulder_x, shoulder_y), fill=(55, 55, 55), width=max(4, round(11 * stroke_scale)))

        leg_specs = [
            (left_knee, left_ankle, (55, 125, 230)),
            (right_knee, right_ankle, (235, 115, 45)),
        ]
        for knee_offset, ankle_offset, color in leg_specs:
            knee = (
                center_x + round(knee_offset[0] * scale_x) * mirror,
                pelvis_y + round(knee_offset[1] * scale_y),
            )
            ankle = (
                center_x + round(ankle_offset[0] * scale_x) * mirror,
                pelvis_y + round(ankle_offset[1] * scale_y),
            )
            leg_width = max(5, round(18 * stroke_scale))
            joint_radius = max(3, round(9 * stroke_scale))
            draw.line((center_x, pelvis_y, knee[0], knee[1], ankle[0], ankle[1]), fill=color, width=leg_width, joint="curve")
            draw.ellipse((knee[0] - joint_radius, knee[1] - joint_radius, knee[0] + joint_radius, knee[1] + joint_radius), fill=color)
            scaled_toe = round(toe * scale_x)
            draw.line((ankle[0], ankle[1], ankle[0] + scaled_toe, ankle[1]), fill=color, width=max(4, round(16 * stroke_scale)))

        shoulder_half = round(48 * scale_x)
        robe_half = round(76 * scale_x)
        body_66 = head_y + round(66 * scale_y)
        body_35 = round(35 * scale_y)
        body_48 = round(48 * scale_y)
        draw.polygon(
            [
                (center_x - shoulder_half, body_66),
                (center_x + shoulder_half, body_66),
                (center_x + robe_half, pelvis_y + body_48),
                (center_x + round(18 * scale_x), pelvis_y + body_35),
                (center_x, pelvis_y),
                (center_x - round(18 * scale_x), pelvis_y + body_35),
                (center_x - robe_half, pelvis_y + body_48),
            ],
            outline=(90, 90, 90),
            fill=(225, 225, 225),
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    guide.save(path, "PNG")


def border_connected_alpha(image: Image.Image, transparent_threshold: float = 12.0, opaque_threshold: float = 105.0) -> tuple[Image.Image, dict[str, Any]]:
    rgba = np.asarray(image.convert("RGBA"), dtype=np.uint8).copy()
    rgb = rgba[..., :3].astype(np.float32)
    height, width = rgb.shape[:2]
    border = np.concatenate((rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]), axis=0)
    key = np.median(border, axis=0)
    distance = np.linalg.norm(rgb - key, axis=2)

    key_max = float(np.max(key))
    spill_channels = [
        index
        for index, value in enumerate(key)
        if key_max >= 128 and value >= key_max - 16 and value >= 128
    ]
    non_spill_channels = [index for index in range(3) if index not in spill_channels]
    chroma_key = (
        len(spill_channels) == 1
        and key[spill_channels[0]] >= 160
        and key[spill_channels[0]] - np.max(key[non_spill_channels]) >= 80
    )
    if spill_channels and non_spill_channels:
        key_strength = np.min(rgb[..., spill_channels], axis=2)
        non_key_strength = np.max(rgb[..., non_spill_channels], axis=2)
        dominance = key_strength - non_key_strength
        dominance_denominator = np.maximum(1.0, key_max - non_key_strength)
        dominance_alpha = np.clip(1.0 - dominance / dominance_denominator, 0.0, 1.0)
    else:
        dominance = np.zeros((height, width), dtype=np.float32)
        dominance_alpha = np.ones((height, width), dtype=np.float32)

    key_like = (distance <= 32.0) | (dominance >= 16.0)
    candidate = ((distance <= opaque_threshold) | (dominance >= 16.0)).astype(np.uint8)
    _, labels = cv2.connectedComponents(candidate, connectivity=8)
    edge_labels = np.unique(
        np.concatenate((labels[0], labels[-1], labels[:, 0], labels[:, -1]))
    )
    edge_labels = edge_labels[edge_labels != 0]
    connected = np.isin(labels, edge_labels)
    matte_region = connected.copy()
    enclosed_key_components = np.zeros((height, width), dtype=bool)
    if chroma_key:
        # Chroma-green can occur in enclosed negative spaces (for example,
        # between the fan, hair and shoulder). Those regions are not connected
        # to the cell border. Select only candidate components that contain a
        # true key-color core and are not edge-connected. This avoids erasing
        # intentional green costume or fan details.
        key_core_labels = np.unique(labels[distance <= 32.0])
        key_core_labels = key_core_labels[key_core_labels != 0]
        enclosed_labels = np.setdiff1d(key_core_labels, edge_labels)
        enclosed_key_components = np.isin(labels, enclosed_labels)
        matte_region |= enclosed_key_components

    distance_alpha = np.clip(
        (distance - transparent_threshold) / (opaque_threshold - transparent_threshold),
        0.0,
        1.0,
    )
    matte = np.where(key_like, np.minimum(distance_alpha, dominance_alpha), distance_alpha)
    generated_alpha = np.full((height, width), 255, dtype=np.uint8)
    generated_alpha[matte_region] = np.rint(matte[matte_region] * 255).astype(np.uint8)
    if chroma_key:
        # Pixels that remain green-dominant inside a confirmed enclosed key
        # component are generator-produced background shading, not artwork.
        generated_alpha[enclosed_key_components & (dominance >= 16.0)] = 0
    rgba[..., 3] = np.minimum(rgba[..., 3], generated_alpha)

    # Remove key-color contamination from partially transparent edge pixels.
    # Neutral backgrounds remain border-connected only. Saturated chroma keys
    # additionally include enclosed negative spaces selected above.
    partial_key_edge = matte_region & key_like & (rgba[..., 3] < 252) & (rgba[..., 3] > 0)
    if spill_channels and non_spill_channels and np.any(partial_key_edge):
        anchor = np.max(rgb[..., non_spill_channels], axis=2)
        cap = np.maximum(0.0, anchor - 1.0)
        for channel in spill_channels:
            channel_values = rgba[..., channel]
            channel_values[partial_key_edge] = np.minimum(
                channel_values[partial_key_edge], cap[partial_key_edge]
            ).astype(np.uint8)
    rgba[..., 3][rgba[..., 3] <= 16] = 0

    # AI-generated chroma sheets sometimes shade a small enclosed background
    # gap without leaving any exact key-color core. Remove only highly
    # saturated, near-pure green residue; teal costume fabric and the muted
    # green fan ornament fall outside this narrow hue test.
    pure_chroma_residue = np.zeros((height, width), dtype=bool)
    if chroma_key:
        channel_max = np.max(rgb, axis=2)
        channel_min = np.min(rgb, axis=2)
        saturation = (channel_max - channel_min) / np.maximum(channel_max, 1.0)
        red_blue_delta = np.abs(rgb[..., non_spill_channels[0]] - rgb[..., non_spill_channels[1]])
        pure_chroma_residue = (
            (rgba[..., 3] > 0)
            & (dominance >= 30.0)
            & (red_blue_delta <= 32.0)
            & (saturation >= 0.45)
            & (key_strength >= 80.0)
        )
        rgba[..., 3][pure_chroma_residue] = 0

    # Some generated sheets contain a one- or two-pixel fully opaque green rim.
    # Limit opaque despill to the immediate alpha boundary so intentional green
    # details inside the fan or costume remain unchanged.
    opaque_boundary_spill = np.zeros((height, width), dtype=bool)
    if chroma_key:
        transparent = (rgba[..., 3] == 0).astype(np.uint8)
        near_transparent = cv2.dilate(transparent, np.ones((5, 5), np.uint8), iterations=1) > 0
        opaque_boundary_spill = (
            near_transparent
            & (rgba[..., 3] > 0)
            & (dominance >= 8.0)
            & (distance <= 200.0)
        )
        if np.any(opaque_boundary_spill):
            anchor = np.max(rgb[..., non_spill_channels], axis=2)
            cap = np.maximum(0.0, anchor - 1.0)
            for channel in spill_channels:
                channel_values = rgba[..., channel]
                channel_values[opaque_boundary_spill] = np.minimum(
                    channel_values[opaque_boundary_spill], cap[opaque_boundary_spill]
                ).astype(np.uint8)
    rgba[..., :3][rgba[..., 3] == 0] = 0

    # Remove tiny detached alpha specks while keeping the main connected art.
    component_mask = (rgba[..., 3] > 16).astype(np.uint8)
    component_count, component_labels, component_stats, _ = cv2.connectedComponentsWithStats(
        component_mask, connectivity=8
    )
    removed_components = 0
    for label in range(1, component_count):
        area = int(component_stats[label, cv2.CC_STAT_AREA])
        if area < 48:
            rgba[component_labels == label] = 0
            removed_components += 1

    alpha_bbox = Image.fromarray(rgba[..., 3], mode="L").getbbox()
    result = Image.fromarray(rgba, mode="RGBA")
    metadata = {
        "sampled_key_rgb": [round(float(channel), 2) for channel in key],
        "transparent_pixels": int(np.count_nonzero(rgba[..., 3] == 0)),
        "opaque_pixels": int(np.count_nonzero(rgba[..., 3] == 255)),
        "alpha_bbox": list(alpha_bbox) if alpha_bbox else None,
        "removed_tiny_components": removed_components,
        "partial_key_spill_pixels": int(np.count_nonzero(partial_key_edge)),
        "pure_chroma_residue_pixels": int(np.count_nonzero(pure_chroma_residue)),
        "opaque_boundary_spill_pixels": int(np.count_nonzero(opaque_boundary_spill)),
        "global_chroma_key": bool(chroma_key),
        "enclosed_chroma_pixels": int(np.count_nonzero(enclosed_key_components)),
    }
    return result, metadata


def crop_or_pad_to_ratio(image: Image.Image, target_ratio: float) -> Image.Image:
    width, height = image.size
    current_ratio = width / height
    if abs(current_ratio - target_ratio) < 1e-6:
        return image
    if current_ratio > target_ratio:
        target_width = max(1, round(height * target_ratio))
        left = (width - target_width) // 2
        return image.crop((left, 0, left + target_width, height))
    target_width = max(width, round(height * target_ratio))
    canvas = Image.new("RGBA", (target_width, height), (0, 0, 0, 0))
    canvas.alpha_composite(image, ((target_width - width) // 2, 0))
    return canvas


def clear_pngs(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for path in folder.glob("*.png"):
        path.unlink()


def approval_path(state_id: str) -> Path:
    return state_dir(state_id) / "approval.json"


def approve_source(state_id: str, note: str) -> dict[str, Any]:
    source = state_dir(state_id) / "source.png"
    if not source.is_file():
        raise FileNotFoundError(f"missing action source: {source}")
    payload = {
        "state": state_id,
        "approved": True,
        "source_sha256": sha256_file(source),
        "canonical_sha256": current_reference_hash(),
        "visual_checks": {
            "identity_consistent": True,
            "proportions_consistent_with_canonical": True,
            "frame_count_and_grid": True,
            "direction_and_semantics": True,
            "no_cross_cell_overlap": True,
            "no_forbidden_effects": True,
        },
        "note": note,
    }
    save_json(approval_path(state_id), payload)
    return payload


def require_current_approval(state_id: str, source: Path) -> dict[str, Any]:
    path = approval_path(state_id)
    if not path.is_file():
        raise RuntimeError(
            f"{state_id} has no visual approval. Inspect source.png, then run "
            f"`python tools/pet_production.py approve --state {state_id} --note \"...\"`."
        )
    with path.open("r", encoding="utf-8") as handle:
        approval = json.load(handle)
    if not approval.get("approved"):
        raise RuntimeError(f"{state_id} approval is not passing")
    if approval.get("source_sha256") != sha256_file(source):
        raise RuntimeError(f"{state_id} source changed after visual approval")
    if approval.get("canonical_sha256") != current_reference_hash():
        raise RuntimeError(f"{state_id} was approved against a different canonical reference")
    return approval


def reject_source(state_id: str, note: str) -> Path:
    folder = state_dir(state_id)
    source = folder / "source.png"
    if not source.is_file():
        raise FileNotFoundError(f"missing action source: {source}")
    source_hash = sha256_file(source)
    rejected_dir = folder / "rejected"
    rejected_dir.mkdir(parents=True, exist_ok=True)
    rejected_source = rejected_dir / f"{source_hash[:12]}-source.png"
    shutil.move(str(source), str(rejected_source))
    approval = approval_path(state_id)
    if approval.exists():
        shutil.move(str(approval), str(rejected_dir / f"{source_hash[:12]}-approval.json"))
    save_json(
        rejected_dir / f"{source_hash[:12]}-rejection.json",
        {
            "state": state_id,
            "source_sha256": source_hash,
            "source": str(rejected_source.relative_to(PROJECT_ROOT)),
            "reason": note,
        },
    )
    for derived_name in ("raw", "frames"):
        derived = folder / derived_name
        if derived.exists():
            shutil.rmtree(derived)
    metadata = folder / "metadata.json"
    if metadata.exists():
        metadata.unlink()
    return rejected_source


def normalize_action_frames(
    keyed_frames: list[Image.Image],
    state: dict[str, Any],
    target_size: tuple[int, int],
) -> tuple[list[Image.Image], list[dict[str, Any]]]:
    target_width, target_height = target_size
    margin = 16
    bboxes = [frame.getchannel("A").getbbox() for frame in keyed_frames]
    if any(bbox is None for bbox in bboxes):
        raise ValueError(f"{state['id']} contains an empty frame")
    concrete_bboxes = [bbox for bbox in bboxes if bbox is not None]

    source_width, source_height = keyed_frames[0].size
    for index, bbox in enumerate(concrete_bboxes):
        left, top, right, bottom = bbox
        if left <= 1 or top <= 1 or right >= source_width - 1 or bottom >= source_height - 1:
            raise ValueError(
                f"{state['id']} frame {index} touches its source-cell border {bbox}; "
                "regenerate the action sheet with more padding and no cross-cell overlap"
            )

    max_width = max(right - left for left, top, right, bottom in concrete_bboxes)
    max_height = max(bottom - top for left, top, right, bottom in concrete_bboxes)
    preserve_vertical_motion = state["id"] == "jumping"
    ground_frames = set(state.get("ground_frames", [])) if preserve_vertical_motion else set()
    if any(index < 0 or index >= len(concrete_bboxes) for index in ground_frames):
        raise ValueError(f"{state['id']} has an invalid ground_frames index")
    baseline_bboxes = (
        [concrete_bboxes[index] for index in sorted(ground_frames)]
        if ground_frames
        else concrete_bboxes
    )
    source_baseline = max(bottom for left, top, right, bottom in baseline_bboxes)
    vertical_extent = (
        max(
            (bottom - top) + max(0, source_baseline - bottom)
            for left, top, right, bottom in concrete_bboxes
        )
        if preserve_vertical_motion
        else max_height
    )
    scale = min(
        (target_width - margin * 2) / max_width,
        (target_height - margin * 2) / vertical_extent,
    )
    target_baseline = target_height - margin

    normalized_frames: list[Image.Image] = []
    metrics: list[dict[str, Any]] = []
    for index, (frame, bbox) in enumerate(zip(keyed_frames, concrete_bboxes)):
        left, top, right, bottom = bbox
        sprite = frame.crop(bbox)
        resized_size = (
            max(1, round(sprite.width * scale)),
            max(1, round(sprite.height * scale)),
        )
        sprite = sprite.resize(resized_size, Image.Resampling.LANCZOS)
        x = (target_width - sprite.width) // 2
        source_lift = max(0, source_baseline - bottom)
        lift = round(source_lift * scale) if preserve_vertical_motion else 0
        if index in ground_frames:
            lift = 0
        if preserve_vertical_motion:
            # Rounding the resized sprite and lift independently can otherwise
            # consume the last pixel of the top safety margin.
            lift = min(lift, max(0, target_baseline - sprite.height - margin))
        y = target_baseline - lift - sprite.height
        if x < margin or y < margin or x + sprite.width > target_width - margin or y + sprite.height > target_height - margin:
            raise ValueError(
                f"{state['id']} frame {index} cannot fit target cell with safe padding: "
                f"position={(x, y)}, size={sprite.size}"
            )
        canvas = Image.new("RGBA", target_size, (0, 0, 0, 0))
        canvas.alpha_composite(sprite, (x, y))
        pixels = np.asarray(canvas, dtype=np.uint8).copy()
        pixels[..., 3][pixels[..., 3] <= 16] = 0
        pixels[..., :3][pixels[..., 3] == 0] = 0
        canvas = Image.fromarray(pixels, mode="RGBA")
        normalized_bbox = canvas.getchannel("A").getbbox()
        if normalized_bbox is None:
            raise ValueError(f"{state['id']} frame {index} became empty")
        normalized_frames.append(canvas)
        metrics.append(
            {
                "index": index,
                "source_alpha_bbox": list(bbox),
                "normalized_alpha_bbox": list(normalized_bbox),
                "center_x": (normalized_bbox[0] + normalized_bbox[2]) / 2.0,
                "bottom": normalized_bbox[3],
                "scale": round(scale, 6),
                "vertical_lift": lift,
            }
        )
    return normalized_frames, metrics


def split_sheet(
    config: dict[str, Any],
    state: dict[str, Any],
    *,
    require_approval: bool = True,
) -> dict[str, Any]:
    if state.get("mirror_of"):
        raise ValueError(
            f"{state['id']} is derived from {state['mirror_of']}; "
            "use extract_states so the source state is processed first"
        )
    folder = state_dir(state["id"])
    source_path = folder / "source.png"
    if not source_path.is_file():
        raise FileNotFoundError(f"missing action source: {source_path}")
    approval = require_current_approval(state["id"], source_path) if require_approval else None

    source = load_rgba(source_path)
    columns, rows = state["grid"]
    if source.width % columns != 0 or source.height % rows != 0:
        raise ValueError(
            f"{state['id']} source {source.size} is not divisible by grid {columns}x{rows}"
        )
    cell_width = source.width // columns
    cell_height = source.height // rows
    target_width, target_height = config["frame_size"]
    raw_dir = folder / "raw"
    frames_dir = folder / "frames"
    clear_pngs(raw_dir)
    clear_pngs(frames_dir)

    frame_metadata = []
    keyed_frames: list[Image.Image] = []
    for index in range(state["count"]):
        row, column = divmod(index, columns)
        box = (
            column * cell_width,
            row * cell_height,
            (column + 1) * cell_width,
            (row + 1) * cell_height,
        )
        cell = source.crop(box)
        keyed, key_metadata = border_connected_alpha(cell)
        raw_path = raw_dir / f"{index:02d}.png"
        keyed.save(raw_path, "PNG", compress_level=6)
        keyed_frames.append(keyed)
        frame_metadata.append(
            {
                "index": index,
                "source_cell": list(box),
                **key_metadata,
            }
        )

    normalized_frames, normalized_metrics = normalize_action_frames(
        keyed_frames, state, (target_width, target_height)
    )
    for index, (normalized, metrics) in enumerate(zip(normalized_frames, normalized_metrics)):
        frame_path = frames_dir / f"{index:02d}.png"
        normalized.save(frame_path, "PNG", compress_level=6)
        frame_metadata[index].update(
            {
                "frame": str(frame_path.relative_to(PROJECT_ROOT)),
                **metrics,
            }
        )

    payload = {
        "state": state["id"],
        "source": str(source_path.relative_to(PROJECT_ROOT)),
        "source_size": list(source.size),
        "grid": state["grid"],
        "frame_count": state["count"],
        "cell_size": [cell_width, cell_height],
        "normalized_size": config["frame_size"],
        "source_sha256": sha256_file(source_path),
        "canonical_sha256": current_reference_hash(),
        "approval": approval,
        "frames": frame_metadata,
    }
    save_json(folder / "metadata.json", payload)
    return payload


def mirror_action_frames(
    config: dict[str, Any],
    state: dict[str, Any],
    source_state: dict[str, Any],
) -> dict[str, Any]:
    """Derive a directional action by mirroring same-index normalized frames."""
    if state.get("mirror_of") != source_state["id"]:
        raise ValueError(
            f"{state['id']} does not declare {source_state['id']} as its mirror source"
        )
    if state["count"] != source_state["count"]:
        raise ValueError(
            f"{state['id']} frame count must match {source_state['id']}"
        )
    if state["durations"] != source_state["durations"]:
        raise ValueError(
            f"{state['id']} frame durations must match {source_state['id']}"
        )

    source_folder = state_dir(source_state["id"])
    source_metadata_path = source_folder / "metadata.json"
    if not source_metadata_path.is_file():
        raise FileNotFoundError(f"missing source-state metadata: {source_metadata_path}")
    with source_metadata_path.open("r", encoding="utf-8") as handle:
        source_metadata = json.load(handle)
    if source_metadata.get("state") != source_state["id"]:
        raise ValueError(f"metadata does not belong to {source_state['id']}")

    target_width, target_height = config["frame_size"]
    folder = state_dir(state["id"])
    raw_dir = folder / "raw"
    frames_dir = folder / "frames"
    clear_pngs(raw_dir)
    clear_pngs(frames_dir)

    frame_metadata = []
    for index in range(state["count"]):
        source_frame_path = source_folder / "frames" / f"{index:02d}.png"
        if not source_frame_path.is_file():
            raise FileNotFoundError(f"missing source-state frame: {source_frame_path}")
        source_frame = load_rgba(source_frame_path)
        if source_frame.size != (target_width, target_height):
            raise ValueError(
                f"wrong frame size for {source_frame_path}: {source_frame.size}"
            )
        source_bbox = source_frame.getchannel("A").getbbox()
        if source_bbox is None:
            raise ValueError(f"empty source-state frame: {source_frame_path}")

        mirrored = source_frame.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        mirrored_bbox = mirrored.getchannel("A").getbbox()
        if mirrored_bbox is None:
            raise ValueError(f"{state['id']} frame {index} became empty")
        frame_path = frames_dir / f"{index:02d}.png"
        mirrored.save(frame_path, "PNG", compress_level=6)
        left, _top, right, bottom = mirrored_bbox
        frame_metadata.append(
            {
                "index": index,
                "source_frame": str(source_frame_path.relative_to(PROJECT_ROOT)),
                "source_frame_sha256": sha256_file(source_frame_path),
                "frame": str(frame_path.relative_to(PROJECT_ROOT)),
                "frame_sha256": sha256_file(frame_path),
                "source_alpha_bbox": list(source_bbox),
                "normalized_alpha_bbox": list(mirrored_bbox),
                "center_x": (left + right) / 2.0,
                "bottom": bottom,
                "scale": 1.0,
                "vertical_lift": 0,
            }
        )

    runtime_metadata = None
    target_runtime_count = runtime_frame_count(state)
    source_runtime_count = runtime_frame_count(source_state)
    if target_runtime_count != source_runtime_count:
        raise ValueError(
            f"{state['id']} runtime frame count differs from {source_state['id']}"
        )
    if runtime_frame_durations(state) != runtime_frame_durations(source_state):
        raise ValueError(
            f"{state['id']} runtime durations differ from {source_state['id']}"
        )
    target_runtime_dir = runtime_frames_dir(state)
    source_runtime_dir = runtime_frames_dir(source_state)
    if target_runtime_dir != folder / "frames" or target_runtime_count != state["count"]:
        clear_pngs(target_runtime_dir)
        runtime_frames = []
        for index in range(target_runtime_count):
            source_frame_path = source_runtime_dir / f"{index:02d}.png"
            if not source_frame_path.is_file():
                raise FileNotFoundError(f"missing runtime mirror source frame: {source_frame_path}")
            source_frame = load_rgba(source_frame_path)
            if source_frame.size != (target_width, target_height):
                raise ValueError(
                    f"wrong runtime frame size for {source_frame_path}: {source_frame.size}"
                )
            mirrored = source_frame.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            frame_path = target_runtime_dir / f"{index:02d}.png"
            mirrored.save(frame_path, "PNG", compress_level=6)
            runtime_frames.append(
                {
                    "index": index,
                    "source_frame": str(source_frame_path.relative_to(PROJECT_ROOT)),
                    "source_frame_sha256": sha256_file(source_frame_path),
                    "frame": str(frame_path.relative_to(PROJECT_ROOT)),
                    "frame_sha256": sha256_file(frame_path),
                }
            )
        runtime_metadata = {
            "count": target_runtime_count,
            "durations": runtime_frame_durations(state),
            "frames_dir": str(target_runtime_dir.relative_to(PROJECT_ROOT)),
            "method": state.get("runtime_method"),
            "transform": "horizontal-mirror",
            "frame_order": "preserved",
            "frames": runtime_frames,
        }

    payload = {
        "state": state["id"],
        "derived": True,
        "mirror_of": source_state["id"],
        "source_state": source_state["id"],
        "transform": "horizontal-mirror",
        "frame_order": "preserved",
        "source": source_metadata.get("source"),
        "source_metadata": str(source_metadata_path.relative_to(PROJECT_ROOT)),
        "source_size": source_metadata.get("source_size"),
        "source_grid": source_state["grid"],
        "grid": state["grid"],
        "frame_count": state["count"],
        "normalized_size": config["frame_size"],
        "source_sha256": source_metadata.get("source_sha256"),
        "canonical_sha256": source_metadata.get("canonical_sha256"),
        "approval": source_metadata.get("approval"),
        "frames": frame_metadata,
    }
    if runtime_metadata is not None:
        payload["runtime"] = runtime_metadata
    save_json(folder / "metadata.json", payload)
    return payload


def extract_states(
    config: dict[str, Any],
    states: Iterable[dict[str, Any]],
    *,
    require_approval: bool = True,
) -> dict[str, dict[str, Any]]:
    """Extract requested states after resolving deterministic dependencies."""
    state_lookup = {candidate["id"]: candidate for candidate in config["states"]}
    results: dict[str, dict[str, Any]] = {}
    done: set[str] = set()
    visiting: set[str] = set()

    def extract_one(state: dict[str, Any]) -> None:
        state_id = state["id"]
        if state_id in done:
            return
        if state_id in visiting:
            raise ValueError(f"cyclic animation derivation involving {state_id}")
        visiting.add(state_id)
        try:
            source_state_id = state.get("mirror_of")
            if source_state_id:
                source_state = state_lookup.get(source_state_id)
                if source_state is None:
                    raise ValueError(
                        f"{state_id} references unknown mirror source {source_state_id}"
                    )
                extract_one(source_state)
                results[state_id] = mirror_action_frames(config, state, source_state)
            else:
                results[state_id] = split_sheet(
                    config, state, require_approval=require_approval
                )
            done.add(state_id)
        finally:
            visiting.remove(state_id)

    for requested_state in states:
        extract_one(requested_state)
    return results


def checkerboard(size: tuple[int, int], block: int = 16) -> Image.Image:
    width, height = size
    canvas = Image.new("RGB", size, (238, 238, 238))
    draw = ImageDraw.Draw(canvas)
    for y in range(0, height, block):
        for x in range(0, width, block):
            if (x // block + y // block) % 2:
                draw.rectangle((x, y, x + block - 1, y + block - 1), fill=(210, 210, 210))
    return canvas


def flatten_for_preview(frame: Image.Image, size: tuple[int, int]) -> Image.Image:
    frame = frame.convert("RGBA").resize(size, Image.Resampling.LANCZOS)
    background = checkerboard(size)
    background.paste(frame, (0, 0), frame)
    return background


def directional_gait_metrics(
    frames: list[Image.Image], lower_region_start: float = 0.6
) -> dict[str, Any]:
    if len(frames) != 8:
        raise ValueError("directional gait validation requires exactly 8 frames")
    preview_masks = []
    for frame in frames:
        preview = frame.convert("RGBA").resize((192, 208), Image.Resampling.LANCZOS)
        alpha = np.asarray(preview.getchannel("A"), dtype=np.uint8)
        start = int(round(alpha.shape[0] * lower_region_start))
        preview_masks.append(alpha[start:] > 16)

    def changed_fraction(first: np.ndarray, second: np.ndarray) -> float:
        return float(np.count_nonzero(first ^ second) / first.size)

    adjacent = [
        changed_fraction(preview_masks[index], preview_masks[(index + 1) % 8])
        for index in range(8)
    ]
    phase_pairs = [
        changed_fraction(preview_masks[index], preview_masks[index + 4])
        for index in range(4)
    ]
    adjacent_mean = float(np.mean(adjacent))
    adjacent_cv = (
        float(np.std(adjacent) / adjacent_mean) if adjacent_mean > 0 else 0.0
    )
    phase_pair_mean = float(np.mean(phase_pairs))
    return {
        "lower_region_start": lower_region_start,
        "adjacent_changes": [round(value, 6) for value in adjacent],
        "adjacent_change_mean": round(adjacent_mean, 6),
        "adjacent_change_min": round(float(np.min(adjacent)), 6),
        "adjacent_change_max": round(float(np.max(adjacent)), 6),
        "adjacent_change_cv": round(adjacent_cv, 6),
        "phase_pair_changes": [round(value, 6) for value in phase_pairs],
        "phase_pair_change_mean": round(phase_pair_mean, 6),
        # Retain the old names for readers of earlier validation reports.
        "opposite_change_mean": round(phase_pair_mean, 6),
        "opposite_pairs": [round(value, 6) for value in phase_pairs],
    }


def assemble(config: dict[str, Any]) -> dict[str, Any]:
    frame_width, frame_height = config["frame_size"]
    runtime_columns = int(config.get("runtime_atlas_columns", 8))
    codex_columns = int(config.get("codex_atlas_columns", 8))
    if runtime_columns < max(runtime_frame_count(state) for state in config["states"]):
        raise ValueError("runtime atlas does not have enough columns")
    if codex_columns < max(int(state["count"]) for state in config["states"]):
        raise ValueError("Codex atlas does not have enough columns")

    atlas = Image.new(
        "RGBA", (frame_width * runtime_columns, frame_height * 9), (0, 0, 0, 0)
    )
    codex = Image.new("RGBA", (192 * codex_columns, 208 * 9), (0, 0, 0, 0))
    validation_states = []
    validation_errors: list[str] = []
    state_lookup = {state["id"]: state for state in config["states"]}

    for state in config["states"]:
        base_frames = []
        base_centers = []
        base_bottoms = []
        for index in range(state["count"]):
            path = state_dir(state["id"]) / "frames" / f"{index:02d}.png"
            if not path.is_file():
                raise FileNotFoundError(f"missing normalized frame: {path}")
            frame = load_rgba(path)
            if frame.size != (frame_width, frame_height):
                raise ValueError(f"wrong frame size for {path}: {frame.size}")
            bbox = frame.getchannel("A").getbbox()
            if bbox is None:
                raise ValueError(f"empty frame: {path}")
            left, top, right, bottom = bbox
            if min(left, top, frame_width - right, frame_height - bottom) < 8:
                validation_errors.append(
                    f"{state['id']}:{index} violates 8px safe padding: {bbox}"
                )
            base_centers.append((left + right) / 2.0)
            base_bottoms.append(bottom)
            base_frames.append(frame)
            codex_frame = frame.resize((192, 208), Image.Resampling.LANCZOS)
            codex_pixels = np.asarray(codex_frame, dtype=np.uint8).copy()
            codex_pixels[..., :3][codex_pixels[..., 3] == 0] = 0
            codex.alpha_composite(
                Image.fromarray(codex_pixels, mode="RGBA"),
                (index * 192, state["row"] * 208),
            )

        configured_runtime_count = runtime_frame_count(state)
        configured_runtime_durations = runtime_frame_durations(state)
        if len(configured_runtime_durations) != configured_runtime_count:
            validation_errors.append(
                f"{state['id']} runtime duration count does not match runtime frame count"
            )
        if sum(configured_runtime_durations) != sum(state["durations"]):
            validation_errors.append(
                f"{state['id']} runtime loop duration differs from source loop duration"
            )

        runtime_frames = []
        runtime_centers = []
        runtime_bottoms = []
        runtime_dir = runtime_frames_dir(state)
        for index in range(configured_runtime_count):
            path = runtime_dir / f"{index:02d}.png"
            if not path.is_file():
                raise FileNotFoundError(f"missing runtime frame: {path}")
            frame = load_rgba(path)
            if frame.size != (frame_width, frame_height):
                raise ValueError(f"wrong runtime frame size for {path}: {frame.size}")
            bbox = frame.getchannel("A").getbbox()
            if bbox is None:
                raise ValueError(f"empty runtime frame: {path}")
            left, top, right, bottom = bbox
            if min(left, top, frame_width - right, frame_height - bottom) < 8:
                validation_errors.append(
                    f"{state['id']} runtime:{index} violates 8px safe padding: {bbox}"
                )
            runtime_centers.append((left + right) / 2.0)
            runtime_bottoms.append(bottom)
            runtime_frames.append(frame)
            atlas.alpha_composite(
                frame, (index * frame_width, state["row"] * frame_height)
            )

        center_drift = max(base_centers) - min(base_centers)
        bottom_drift = max(base_bottoms) - min(base_bottoms)
        runtime_center_drift = max(runtime_centers) - min(runtime_centers)
        runtime_bottom_drift = max(runtime_bottoms) - min(runtime_bottoms)
        if center_drift > 3:
            validation_errors.append(
                f"{state['id']} horizontal anchor drift is {center_drift:.2f}px"
            )
        if state["id"] != "jumping" and bottom_drift > 3:
            validation_errors.append(f"{state['id']} baseline drift is {bottom_drift}px")
        runtime_bottom_tolerance = int(state.get("runtime_bottom_tolerance", 3))
        if state["id"] != "jumping" and runtime_bottom_drift > runtime_bottom_tolerance:
            validation_errors.append(
                f"{state['id']} runtime baseline drift is {runtime_bottom_drift}px "
                f"> {runtime_bottom_tolerance}px"
            )

        keyframe_stride = int(state.get("runtime_keyframe_stride", 1))
        keyframes_exact = True
        if keyframe_stride < 1:
            validation_errors.append(f"{state['id']} has invalid runtime keyframe stride")
            keyframes_exact = False
        elif configured_runtime_count != state["count"] * keyframe_stride:
            validation_errors.append(
                f"{state['id']} runtime frame count is incompatible with keyframe stride"
            )
            keyframes_exact = False
        else:
            for index, base_frame in enumerate(base_frames):
                if not np.array_equal(
                    np.asarray(base_frame, dtype=np.uint8),
                    np.asarray(runtime_frames[index * keyframe_stride], dtype=np.uint8),
                ):
                    keyframes_exact = False
                    validation_errors.append(
                        f"{state['id']} runtime keyframe {index * keyframe_stride} "
                        f"differs from source frame {index}"
                    )

        state_validation = {
            "id": state["id"],
            "row": state["row"],
            "frames": configured_runtime_count,
            "source_frames": len(base_frames),
            "runtime_method": state.get("runtime_method", "source frames"),
            "runtime_keyframe_stride": keyframe_stride,
            "runtime_keyframes_exact": keyframes_exact,
            "runtime_loop_duration_ms": sum(configured_runtime_durations),
            "center_x_drift": round(center_drift, 3),
            "bottom_drift": bottom_drift,
            "runtime_bbox_center_drift": round(runtime_center_drift, 3),
            "runtime_bottom_drift": runtime_bottom_drift,
        }

        if state["id"] in {"running-right", "running-left"}:
            gait_config = config.get("gait_validation", {})
            gait = directional_gait_metrics(
                base_frames, float(gait_config.get("lower_region_start", 0.6))
            )
            state_validation["gait"] = gait
            adjacent_minimum = float(gait_config.get("minimum_adjacent_change_mean", 0.1))
            adjacent_cv_maximum = float(gait_config.get("maximum_adjacent_change_cv", 0.25))
            phase_pair_minimum = float(gait_config.get("minimum_phase_pair_change_mean", 0.03))
            phase_pair_maximum = float(gait_config.get("maximum_phase_pair_change_mean", 0.09))
            if gait["adjacent_change_mean"] < adjacent_minimum:
                validation_errors.append(
                    f"{state['id']} gait is too static between adjacent frames: "
                    f"{gait['adjacent_change_mean']:.3f} < {adjacent_minimum:.3f}"
                )
            if gait["adjacent_change_cv"] > adjacent_cv_maximum:
                validation_errors.append(
                    f"{state['id']} gait has uneven adjacent phase spacing: "
                    f"CV {gait['adjacent_change_cv']:.3f} > {adjacent_cv_maximum:.3f}"
                )
            if gait["phase_pair_change_mean"] < phase_pair_minimum:
                validation_errors.append(
                    f"{state['id']} half-cycle phase pairs look duplicated rather than leg-swapped: "
                    f"{gait['phase_pair_change_mean']:.3f} < {phase_pair_minimum:.3f}"
                )
            if gait["phase_pair_change_mean"] > phase_pair_maximum:
                validation_errors.append(
                    f"{state['id']} half-cycle phase geometry is inconsistent: "
                    f"{gait['phase_pair_change_mean']:.3f} > {phase_pair_maximum:.3f}"
                )

        mirror_source_id = state.get("mirror_of")
        if mirror_source_id:
            source_state = state_lookup.get(mirror_source_id)
            exact_mirror = source_state is not None
            if source_state is None:
                validation_errors.append(
                    f"{state['id']} references unknown mirror source {mirror_source_id}"
                )
            else:
                if runtime_frame_count(source_state) != configured_runtime_count:
                    exact_mirror = False
                    validation_errors.append(
                        f"{state['id']} runtime frame count differs from {mirror_source_id}"
                    )
                if runtime_frame_durations(source_state) != configured_runtime_durations:
                    exact_mirror = False
                    validation_errors.append(
                        f"{state['id']} runtime durations differ from {mirror_source_id}"
                    )
                source_runtime_dir = runtime_frames_dir(source_state)
                for index, frame in enumerate(runtime_frames):
                    source_path = source_runtime_dir / f"{index:02d}.png"
                    if not source_path.is_file():
                        exact_mirror = False
                        validation_errors.append(f"missing runtime mirror source frame: {source_path}")
                        continue
                    expected = load_rgba(source_path).transpose(Image.Transpose.FLIP_LEFT_RIGHT)
                    if not np.array_equal(
                        np.asarray(frame, dtype=np.uint8),
                        np.asarray(expected, dtype=np.uint8),
                    ):
                        exact_mirror = False
                        validation_errors.append(
                            f"{state['id']} runtime:{index} is not the exact same-index "
                            f"horizontal mirror of {mirror_source_id}:{index}"
                        )
            state_validation.update(
                {
                    "mirror_of": mirror_source_id,
                    "transform": "horizontal-mirror",
                    "frame_order": "preserved",
                    "pixel_exact_mirror": exact_mirror,
                }
            )
        validation_states.append(state_validation)

    output_dir = PIPELINE_ROOT / "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    hd_path = output_dir / "lingyin-atlas-hd.png"
    atlas.save(hd_path, "PNG", compress_level=6)
    codex_path = output_dir / "lingyin-atlas-codex.webp"
    codex.save(codex_path, "WEBP", lossless=True, method=6, exact=True)

    atlas_pixels = np.asarray(atlas, dtype=np.uint8)
    alpha = atlas_pixels[..., 3]
    transparent_rgb_ok = bool(np.all(atlas_pixels[..., :3][alpha == 0] == 0))
    unused_cells_transparent = True
    atlas_alpha = atlas.getchannel("A")
    for state in config["states"]:
        for column in range(runtime_frame_count(state), runtime_columns):
            cell = atlas_alpha.crop(
                (
                    column * frame_width,
                    state["row"] * frame_height,
                    (column + 1) * frame_width,
                    (state["row"] + 1) * frame_height,
                )
            )
            if cell.getbbox() is not None:
                unused_cells_transparent = False
                validation_errors.append(
                    f"unused runtime cell is not transparent: row={state['row']} col={column}"
                )

    with Image.open(codex_path) as encoded_codex:
        decoded_codex = encoded_codex.convert("RGBA")
    codex_pixels = np.asarray(decoded_codex, dtype=np.uint8)
    codex_alpha = codex_pixels[..., 3]
    codex_transparent_rgb_ok = bool(
        np.all(codex_pixels[..., :3][codex_alpha == 0] == 0)
    )
    if not codex_transparent_rgb_ok:
        validation_errors.append(
            "Codex WebP has nonzero RGB values under fully transparent pixels"
        )
    codex_unused_cells_transparent = True
    codex_alpha_image = decoded_codex.getchannel("A")
    for state in config["states"]:
        for column in range(state["count"], codex_columns):
            cell = codex_alpha_image.crop(
                (
                    column * 192,
                    state["row"] * 208,
                    (column + 1) * 192,
                    (state["row"] + 1) * 208,
                )
            )
            if cell.getbbox() is not None:
                codex_unused_cells_transparent = False
                validation_errors.append(
                    f"Codex unused cell is not transparent: row={state['row']} col={column}"
                )

    validation = {
        "ok": (
            transparent_rgb_ok
            and unused_cells_transparent
            and codex_transparent_rgb_ok
            and codex_unused_cells_transparent
            and not validation_errors
        ),
        "atlas": str(hd_path.relative_to(PROJECT_ROOT)),
        "codex_atlas": str(codex_path.relative_to(PROJECT_ROOT)),
        "atlas_sha256": sha256_file(hd_path),
        "codex_atlas_sha256": sha256_file(codex_path),
        "atlas_size": list(atlas.size),
        "codex_atlas_size": list(decoded_codex.size),
        "frame_size": config["frame_size"],
        "grid": [runtime_columns, 9],
        "codex_grid": [codex_columns, 9],
        "states": validation_states,
        "transparent_rgb_zero": transparent_rgb_ok,
        "unused_cells_transparent": unused_cells_transparent,
        "codex_transparent_rgb_zero": codex_transparent_rgb_ok,
        "codex_unused_cells_transparent": codex_unused_cells_transparent,
        "total_frames": sum(state["frames"] for state in validation_states),
        "codex_total_frames": sum(state["source_frames"] for state in validation_states),
        "errors": validation_errors,
    }
    save_json(output_dir / "validation.json", validation)
    if not validation["ok"]:
        raise ValueError("atlas validation failed: " + "; ".join(validation_errors))
    return validation


def render_previews(config: dict[str, Any]) -> None:
    qa_dir = PIPELINE_ROOT / "qa"
    preview_dir = qa_dir / "previews"
    preview_dir.mkdir(parents=True, exist_ok=True)
    preview_size = (192, 208)
    runtime_columns = int(config.get("runtime_atlas_columns", 8))
    codex_columns = int(config.get("codex_atlas_columns", 8))
    contact = Image.new(
        "RGB", (preview_size[0] * codex_columns, preview_size[1] * 9), (245, 245, 245)
    )
    runtime_contact = Image.new(
        "RGB", (preview_size[0] * runtime_columns, preview_size[1] * 9), (245, 245, 245)
    )

    for state in config["states"]:
        base_frames = [
            load_rgba(state_dir(state["id"]) / "frames" / f"{index:02d}.png")
            for index in range(state["count"])
        ]
        runtime_frames = [
            load_rgba(runtime_frames_dir(state) / f"{index:02d}.png")
            for index in range(runtime_frame_count(state))
        ]
        preview_frames = [flatten_for_preview(frame, preview_size) for frame in runtime_frames]
        gif_path = preview_dir / f"{state['id']}.gif"
        preview_frames[0].save(
            gif_path,
            save_all=True,
            append_images=preview_frames[1:],
            duration=runtime_frame_durations(state),
            loop=0,
            optimize=False,
        )
        for index, frame in enumerate(base_frames):
            contact.paste(
                flatten_for_preview(frame, preview_size),
                (index * preview_size[0], state["row"] * preview_size[1]),
            )
        for index, preview in enumerate(preview_frames):
            runtime_contact.paste(
                preview, (index * preview_size[0], state["row"] * preview_size[1])
            )

    contact.save(qa_dir / "contact-sheet.png", "PNG", compress_level=6)
    runtime_contact.save(
        qa_dir / "runtime-contact-sheet.png", "PNG", compress_level=6
    )


def initialize(reference: Path | None, force: bool, regenerate_prompts: bool) -> None:
    config = read_config()
    references = PIPELINE_ROOT / "references"
    references.mkdir(parents=True, exist_ok=True)
    canonical_sheet = references / "canonical-sheet.png"
    previous_hash = sha256_file(canonical_sheet) if canonical_sheet.is_file() else None
    if reference is not None:
        if canonical_sheet.exists() and not force:
            raise FileExistsError(f"reference already exists: {canonical_sheet}; use --force")
        shutil.copy2(reference, canonical_sheet)
    if not canonical_sheet.is_file():
        raise FileNotFoundError("canonical reference is required for initialization")

    canonical_hash = sha256_file(canonical_sheet)
    reference_changed = previous_hash is not None and previous_hash != canonical_hash
    if reference_changed:
        for derived in (PIPELINE_ROOT / "output", PIPELINE_ROOT / "qa"):
            if derived.exists():
                shutil.rmtree(derived)

    background = parse_hex_color(config["background"])
    sheet_size = tuple(config["sheet_size"])
    gait_guide_dir = references / "gait-guides"
    running_right_state = next(state for state in config["states"] if state["id"] == "running-right")
    running_left_state = next(state for state in config["states"] if state["id"] == "running-left")
    create_gait_phase_guide(
        gait_guide_dir / "running-right.png",
        "right",
        sheet_size,
        tuple(running_right_state["grid"]),
    )
    create_gait_phase_guide(
        gait_guide_dir / "running-left.png",
        "left",
        sheet_size,
        tuple(running_left_state["grid"]),
    )
    for state in config["states"]:
        folder = state_dir(state["id"])
        folder.mkdir(parents=True, exist_ok=True)
        prompt_path = folder / "prompt.md"
        guide_path = folder / "layout-guide.png"
        if regenerate_prompts or not prompt_path.exists():
            prompt_path.write_text(make_prompt(config, state), encoding="utf-8")
        if regenerate_prompts or not guide_path.exists():
            create_layout_guide(guide_path, state, sheet_size, background)

    idle_source = state_dir("idle") / "source.png"
    if force or not idle_source.exists():
        shutil.copy2(canonical_sheet, idle_source)
    idle_state = next(state for state in config["states"] if state["id"] == "idle")
    approve_source("idle", "Canonical idle reference accepted during pipeline initialization.")
    split_sheet(config, idle_state)
    canonical_frame = load_rgba(state_dir("idle") / "frames" / "00.png")
    canonical_frame.save(references / "canonical-frame.png", "PNG", compress_level=6)
    save_json(
        PIPELINE_ROOT / "run.json",
        {
            "version": 1,
            "canonical": str(canonical_sheet.relative_to(PROJECT_ROOT)),
            "canonical_sha256": canonical_hash,
            "frame_size": config["frame_size"],
            "reference_changed": reference_changed,
        },
    )


def selected_states(config: dict[str, Any], requested: str) -> Iterable[dict[str, Any]]:
    if requested == "all":
        return config["states"]
    matches = [state for state in config["states"] if state["id"] == requested]
    if not matches:
        raise ValueError(f"unknown state: {requested}")
    return matches


def source_managed_state(
    config: dict[str, Any], state_id: str, operation: str
) -> dict[str, Any]:
    if state_id == "all":
        raise ValueError(f"{operation} requires one independent source state")
    state = next(iter(selected_states(config, state_id)))
    mirror_source_id = state.get("mirror_of")
    if mirror_source_id:
        raise ValueError(
            f"{state_id} is derived from {mirror_source_id}; "
            f"{operation} {mirror_source_id} instead"
        )
    return state


def main() -> int:
    parser = argparse.ArgumentParser(description="绫音办公助手高清角色生产流水线")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="建立动作目录、提示词和布局参考")
    init_parser.add_argument("--reference", type=Path)
    init_parser.add_argument("--force", action="store_true")
    init_parser.add_argument(
        "--regenerate-prompts",
        action="store_true",
        help="明确覆盖现有 prompt.md 和 layout-guide.png",
    )

    approve_parser = subparsers.add_parser("approve", help="记录动作源图的人工视觉检查结果")
    approve_parser.add_argument("--state", required=True)
    approve_parser.add_argument("--note", required=True)

    reject_parser = subparsers.add_parser("reject", help="保存失败源图证据并清除派生产物")
    reject_parser.add_argument("--state", required=True)
    reject_parser.add_argument("--note", required=True)

    extract_parser = subparsers.add_parser("extract", help="裁切一个或全部动作源图")
    extract_parser.add_argument("--state", default="all")

    subparsers.add_parser("assemble", help="将标准化帧组装为高清和 Codex 图集")
    subparsers.add_parser("preview", help="生成九种动作 GIF 和联系表")
    subparsers.add_parser("all", help="裁切全部动作、组图并生成 QA 预览")

    args = parser.parse_args()
    config = read_config()
    if args.command == "init":
        initialize(args.reference, args.force, args.regenerate_prompts)
    elif args.command == "approve":
        state = source_managed_state(config, args.state, "approve")
        approve_source(state["id"], args.note)
    elif args.command == "reject":
        state = source_managed_state(config, args.state, "reject")
        reject_source(state["id"], args.note)
    elif args.command == "extract":
        extract_states(config, selected_states(config, args.state))
    elif args.command == "assemble":
        assemble(config)
    elif args.command == "preview":
        render_previews(config)
    elif args.command == "all":
        extract_states(config, config["states"])
        assemble(config)
        render_previews(config)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
