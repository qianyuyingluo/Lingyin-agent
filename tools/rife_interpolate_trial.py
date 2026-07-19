#!/usr/bin/env python3
"""Create and optionally promote a deterministic 2x RIFE cyclic interpolation."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path


THREAD_CAP = 12
THREAD_ENV_VARS = (
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "BLIS_NUM_THREADS",
)


def _apply_early_thread_limit() -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--threads", type=int, default=THREAD_CAP)
    known, _ = parser.parse_known_args()
    if not 1 <= known.threads <= THREAD_CAP:
        raise SystemExit(f"--threads must be between 1 and {THREAD_CAP}")
    for name in THREAD_ENV_VARS:
        os.environ[name] = str(known.threads)
    return known.threads


def _apply_cpu_affinity(limit: int) -> list[int] | None:
    available = os.cpu_count() or limit
    selected = list(range(min(limit, available)))
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        kernel32.SetProcessAffinityMask.argtypes = (ctypes.c_void_p, ctypes.c_size_t)
        kernel32.SetProcessAffinityMask.restype = ctypes.c_bool
        process = kernel32.GetCurrentProcess()
        affinity_mask = sum(1 << cpu for cpu in selected)
        if not kernel32.SetProcessAffinityMask(process, ctypes.c_size_t(affinity_mask)):
            raise OSError(ctypes.get_last_error(), "SetProcessAffinityMask failed")
        return selected
    if hasattr(os, "sched_setaffinity"):
        current = sorted(os.sched_getaffinity(0))
        selected = current[: min(limit, len(current))]
        os.sched_setaffinity(0, selected)
        return selected
    return None


EARLY_THREAD_LIMIT = _apply_early_thread_limit()
EARLY_CPU_AFFINITY = _apply_cpu_affinity(EARLY_THREAD_LIMIT)

import numpy as np  # noqa: E402
import torch  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
from torch.nn import functional as torch_functional  # noqa: E402


def parse_args() -> argparse.Namespace:
    script_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description="Interpolate a transparent cyclic action and optionally promote validated frames."
    )
    parser.add_argument("--rife-root", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument(
        "--input-dir",
        type=Path,
        default=script_root / "pipeline" / "actions" / "running-right" / "frames",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=script_root / "pipeline" / "config.json",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=script_root / "pipeline" / "qa" / "rife-trial" / "running-right-2x",
    )
    parser.add_argument("--action", default="running-right")
    parser.add_argument(
        "--model-label",
        help="Human-readable model package label recorded in metrics.json",
    )
    parser.add_argument("--threads", type=int, default=EARLY_THREAD_LIMIT)
    parser.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto")
    parser.add_argument(
        "--promote",
        action="store_true",
        help="After deterministic QA passes, replace the configured runtime frame directory.",
    )
    args = parser.parse_args()
    if not 1 <= args.threads <= THREAD_CAP:
        parser.error(f"--threads must be between 1 and {THREAD_CAP}")
    return args


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_action_durations(config_path: Path, action_id: str, frame_count: int) -> list[int]:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    state = next((item for item in config["states"] if item["id"] == action_id), None)
    if state is None:
        raise ValueError(f"Action {action_id!r} is missing from {config_path}")
    durations = [int(value) for value in state["durations"]]
    if len(durations) != frame_count:
        raise ValueError(
            f"Action duration count ({len(durations)}) does not match frame count ({frame_count})"
        )
    return durations


def load_action_state(config_path: Path, action_id: str) -> dict:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    state = next((item for item in config["states"] if item["id"] == action_id), None)
    if state is None:
        raise ValueError(f"Action {action_id!r} is missing from {config_path}")
    return state


def load_rgba_frames(input_dir: Path) -> tuple[list[Path], list[np.ndarray]]:
    paths = sorted(input_dir.glob("*.png"))
    if len(paths) < 2:
        raise ValueError(f"Expected at least two PNG frames in {input_dir}")
    frames = [np.asarray(Image.open(path).convert("RGBA"), dtype=np.uint8) for path in paths]
    shapes = {frame.shape for frame in frames}
    if len(shapes) != 1:
        raise ValueError(f"Input frames do not share one size: {sorted(shapes)}")
    return paths, frames


def load_rife_model(rife_root: Path, model_dir: Path, device: torch.device):
    rife_root = rife_root.resolve()
    model_dir = model_dir.resolve()
    required = (model_dir / "RIFE_HDv3.py", model_dir / "IFNet_HDv3.py", model_dir / "flownet.pkl")
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError("Missing RIFE model files: " + ", ".join(missing))
    if not (rife_root / "model" / "warplayer.py").is_file():
        raise FileNotFoundError(f"Invalid Practical-RIFE checkout: {rife_root}")

    sys.path.insert(0, str(model_dir.parent))
    sys.path.insert(1, str(rife_root))
    from model.warplayer import warp  # type: ignore
    from train_log.RIFE_HDv3 import Model  # type: ignore

    model = Model()
    model.load_model(str(model_dir), -1)
    model.eval()
    model.device()
    if device.type == "cpu":
        model.flownet.to(device)
    return model, warp


def select_device(requested: str) -> torch.device:
    if requested == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA was requested but is unavailable")
    if requested == "cpu":
        return torch.device("cpu")
    return torch.device("cuda" if torch.cuda.is_available() else "cpu")


def interpolate_rgba(model, warp, frame0: np.ndarray, frame1: np.ndarray, device: torch.device) -> np.ndarray:
    height, width, _ = frame0.shape
    padded_height = ((height - 1) // 64 + 1) * 64
    padded_width = ((width - 1) // 64 + 1) * 64
    padding = (0, padded_width - width, 0, padded_height - height)

    rgba0 = frame0.astype(np.float32) / 255.0
    rgba1 = frame1.astype(np.float32) / 255.0
    alpha0 = rgba0[..., 3:4]
    alpha1 = rgba1[..., 3:4]
    premultiplied0 = rgba0[..., :3] * alpha0
    premultiplied1 = rgba1[..., :3] * alpha1

    def to_tensor(image: np.ndarray) -> torch.Tensor:
        tensor = torch.from_numpy(np.ascontiguousarray(image.transpose(2, 0, 1)))
        tensor = tensor.unsqueeze(0).to(device=device, dtype=torch.float32)
        return torch_functional.pad(tensor, padding)

    rgb_tensor0 = to_tensor(premultiplied0)
    rgb_tensor1 = to_tensor(premultiplied1)
    premultiplied_rgba0 = to_tensor(np.concatenate((premultiplied0, alpha0), axis=2))
    premultiplied_rgba1 = to_tensor(np.concatenate((premultiplied1, alpha1), axis=2))

    with torch.inference_mode():
        model_input = torch.cat((rgb_tensor0, rgb_tensor1), dim=1)
        scale_list = [16, 8, 4, 2, 1]
        flow_list, raw_mask, _ = model.flownet(model_input, 0.5, scale_list)
        flow = flow_list[-1]
        mask = torch.sigmoid(raw_mask)
        warped0 = warp(premultiplied_rgba0, flow[:, :2])
        warped1 = warp(premultiplied_rgba1, flow[:, 2:4])
        premultiplied_rgba_mid = warped0 * mask + warped1 * (1.0 - mask)

    result = (
        premultiplied_rgba_mid[0, :, :height, :width]
        .clamp(0.0, 1.0)
        .permute(1, 2, 0)
        .detach()
        .cpu()
        .numpy()
    )
    premultiplied_mid = result[..., :3]
    alpha_mid = result[..., 3:4]

    rgb_mid = np.zeros_like(premultiplied_mid)
    visible = alpha_mid[..., 0] > (0.5 / 255.0)
    rgb_mid[visible] = premultiplied_mid[visible] / alpha_mid[visible]
    rgb_mid = np.clip(rgb_mid, 0.0, 1.0)
    rgba_mid = np.concatenate((rgb_mid, alpha_mid), axis=2)
    output = np.rint(rgba_mid * 255.0).astype(np.uint8)
    output[output[..., 3] == 0, :3] = 0
    return output


def checkerboard(size: tuple[int, int], tile: int = 16) -> Image.Image:
    width, height = size
    image = Image.new("RGB", size, (246, 246, 248))
    draw = ImageDraw.Draw(image)
    darker = (224, 226, 232)
    for y in range(0, height, tile):
        for x in range(0, width, tile):
            if (x // tile + y // tile) % 2:
                draw.rectangle((x, y, min(x + tile - 1, width - 1), min(y + tile - 1, height - 1)), fill=darker)
    return image


def composite_preview(frame: np.ndarray, size: tuple[int, int]) -> Image.Image:
    foreground = Image.fromarray(frame, "RGBA").resize(size, Image.Resampling.LANCZOS)
    background = checkerboard(size)
    background.paste(foreground, (0, 0), foreground)
    return background


def save_gif(path: Path, frames: list[Image.Image], durations: list[int]) -> None:
    frames[0].save(
        path,
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        disposal=2,
        optimize=False,
    )


def create_previews(
    output_dir: Path,
    originals: list[np.ndarray],
    interpolated: list[np.ndarray],
    split_durations: list[int],
) -> None:
    preview_size = (384, 416)
    held_originals = [frame for frame in originals for _ in range(2)]
    original_previews = [composite_preview(frame, preview_size) for frame in held_originals]
    rife_previews = [composite_preview(frame, preview_size) for frame in interpolated]
    save_gif(output_dir / "original-held-preview.gif", original_previews, split_durations)
    save_gif(output_dir / "rife-2x-preview.gif", rife_previews, split_durations)

    comparison_frames: list[Image.Image] = []
    header_height = 34
    for index, (original, rife) in enumerate(zip(original_previews, rife_previews)):
        canvas = Image.new("RGB", (preview_size[0] * 2, preview_size[1] + header_height), "white")
        canvas.paste(original, (0, header_height))
        canvas.paste(rife, (preview_size[0], header_height))
        draw = ImageDraw.Draw(canvas)
        draw.text((12, 10), "Original timing (held)", fill=(30, 34, 42))
        label = "RIFE keyframe" if index % 2 == 0 else "RIFE midpoint"
        draw.text((preview_size[0] + 12, 10), label, fill=(30, 34, 42))
        comparison_frames.append(canvas)
    save_gif(output_dir / "comparison.gif", comparison_frames, split_durations)

    thumb_size = (288, 312)
    columns = 4
    rows = (len(interpolated) + columns - 1) // columns
    label_height = 28
    sheet = Image.new("RGB", (columns * thumb_size[0], rows * (thumb_size[1] + label_height)), "white")
    for index, frame in enumerate(interpolated):
        x = (index % columns) * thumb_size[0]
        y = (index // columns) * (thumb_size[1] + label_height)
        sheet.paste(composite_preview(frame, thumb_size), (x, y + label_height))
        label = f"{index:02d}  " + ("KEY" if index % 2 == 0 else "RIFE")
        ImageDraw.Draw(sheet).text((x + 8, y + 8), label, fill=(30, 34, 42))
    sheet.save(output_dir / "contact-sheet.png")


def alpha_bbox(frame: np.ndarray) -> dict[str, float | int | None]:
    ys, xs = np.nonzero(frame[..., 3] > 8)
    if len(xs) == 0:
        return {"x0": None, "y0": None, "x1": None, "y1": None, "area": 0, "center_x": None, "bottom": None}
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    return {
        "x0": x0,
        "y0": y0,
        "x1": x1,
        "y1": y1,
        "area": int(len(xs)),
        "center_x": round(float(xs.mean()), 3),
        "bottom": y1,
    }


def build_qa(
    originals: list[np.ndarray],
    output_frames: list[np.ndarray],
    source_paths: list[Path],
) -> dict:
    bboxes = [alpha_bbox(frame) for frame in output_frames]
    warnings: list[str] = []
    for source_index in range(len(originals)):
        previous = bboxes[source_index * 2]
        midpoint = bboxes[source_index * 2 + 1]
        following = bboxes[((source_index + 1) % len(originals)) * 2]
        if midpoint["area"] == 0:
            warnings.append(f"midpoint {source_index:02d} is empty")
            continue
        neighbor_areas = [int(previous["area"]), int(following["area"])]
        if int(midpoint["area"]) < min(neighbor_areas) * 0.75 or int(midpoint["area"]) > max(neighbor_areas) * 1.25:
            warnings.append(f"midpoint {source_index:02d} alpha area is outside the 25% neighbor tolerance")
        neighbor_bottoms = [int(previous["bottom"]), int(following["bottom"])]
        if not min(neighbor_bottoms) - 24 <= int(midpoint["bottom"]) <= max(neighbor_bottoms) + 24:
            warnings.append(f"midpoint {source_index:02d} baseline is outside the 24px neighbor tolerance")

    keyframes_exact = all(
        np.array_equal(original, output_frames[index * 2])
        for index, original in enumerate(originals)
    )
    transparent_rgb_nonzero = sum(
        int(np.count_nonzero(np.any(frame[..., :3] != 0, axis=2) & (frame[..., 3] == 0)))
        for frame in output_frames
    )
    return {
        "source_files": [path.name for path in source_paths],
        "cyclic_last_to_first_pair_included": True,
        "keyframes_byte_exact": keyframes_exact,
        "all_frames_same_size": len({frame.shape for frame in output_frames}) == 1,
        "empty_frame_count": sum(1 for bbox in bboxes if bbox["area"] == 0),
        "transparent_pixels_with_nonzero_rgb": transparent_rgb_nonzero,
        "bboxes": bboxes,
        "warnings": warnings,
        "deterministic_checks_passed": (
            keyframes_exact
            and len({frame.shape for frame in output_frames}) == 1
            and all(bbox["area"] != 0 for bbox in bboxes)
            and transparent_rgb_nonzero == 0
            and not warnings
        ),
    }


def main() -> int:
    args = parse_args()
    torch.set_num_threads(args.threads)
    torch.set_num_interop_threads(1)
    device = select_device(args.device)
    if device.type == "cuda":
        torch.backends.cudnn.enabled = True
        torch.backends.cudnn.benchmark = True
        torch.cuda.reset_peak_memory_stats()

    source_paths, originals = load_rgba_frames(args.input_dir.resolve())
    durations = load_action_durations(args.config.resolve(), args.action, len(originals))
    model, warp = load_rife_model(args.rife_root, args.model_dir, device)
    model_path = args.model_dir.resolve() / "flownet.pkl"

    output_dir = args.output_dir.resolve()
    frames_dir = output_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    output_frames: list[np.ndarray] = []
    split_durations: list[int] = []
    pair_seconds: list[float] = []
    started = time.perf_counter()

    for index, frame0 in enumerate(originals):
        frame1 = originals[(index + 1) % len(originals)]
        output_frames.append(frame0.copy())
        pair_started = time.perf_counter()
        output_frames.append(interpolate_rgba(model, warp, frame0, frame1, device))
        if device.type == "cuda":
            torch.cuda.synchronize()
        pair_seconds.append(round(time.perf_counter() - pair_started, 3))
        first_half = durations[index] // 2
        split_durations.extend((first_half, durations[index] - first_half))
        print(f"Interpolated cyclic pair {index:02d} -> {(index + 1) % len(originals):02d}")

    for index, frame in enumerate(output_frames):
        kind = "key" if index % 2 == 0 else "rife"
        Image.fromarray(frame, "RGBA").save(frames_dir / f"{index:02d}-{kind}.png")

    create_previews(output_dir, originals, output_frames, split_durations)
    qa = build_qa(originals, output_frames, source_paths)
    production_dir = None
    if args.promote:
        if not qa["deterministic_checks_passed"]:
            raise ValueError("Refusing to promote RIFE frames because deterministic QA failed")
        state = load_action_state(args.config.resolve(), args.action)
        runtime_count = int(state.get("runtime_count", state["count"]))
        runtime_durations = [
            int(value) for value in state.get("runtime_durations", state["durations"])
        ]
        if runtime_count != len(output_frames):
            raise ValueError(
                f"Configured runtime count {runtime_count} does not match RIFE output {len(output_frames)}"
            )
        if runtime_durations != split_durations:
            raise ValueError("Configured runtime durations do not match the RIFE split durations")
        runtime_folder = str(state.get("runtime_frames_dir", "frames"))
        production_dir = (
            Path(__file__).resolve().parents[1]
            / "pipeline"
            / "actions"
            / args.action
            / runtime_folder
        ).resolve()
        expected_parent = (
            Path(__file__).resolve().parents[1] / "pipeline" / "actions" / args.action
        ).resolve()
        if production_dir.parent != expected_parent or production_dir.name == "frames":
            raise ValueError(f"Refusing unsafe runtime promotion target: {production_dir}")
        production_dir.mkdir(parents=True, exist_ok=True)
        for old_frame in production_dir.glob("*.png"):
            old_frame.unlink()
        for index, frame in enumerate(output_frames):
            Image.fromarray(frame, "RGBA").save(
                production_dir / f"{index:02d}.png", compress_level=6
            )
    metrics = {
        "trial": "RIFE cyclic 2x interpolation",
        "action": args.action,
        "production_assets_modified": production_dir is not None,
        "integrated_frames_dir": (
            str(production_dir.relative_to(Path(__file__).resolve().parents[1]))
            if production_dir is not None
            else None
        ),
        "model_package": args.model_label or args.model_dir.resolve().name,
        "model_wrapper_version": getattr(model, "version", None),
        "model_sha256": sha256_file(model_path),
        "device": str(device),
        "gpu": torch.cuda.get_device_name(0) if device.type == "cuda" else None,
        "torch_version": torch.__version__,
        "cpu_logical_count": os.cpu_count(),
        "thread_cap": THREAD_CAP,
        "torch_threads": torch.get_num_threads(),
        "torch_interop_threads": torch.get_num_interop_threads(),
        "process_cpu_affinity": EARLY_CPU_AFFINITY,
        "thread_environment": {name: os.environ.get(name) for name in THREAD_ENV_VARS},
        "input_frame_count": len(originals),
        "output_frame_count": len(output_frames),
        "frame_size": [int(originals[0].shape[1]), int(originals[0].shape[0])],
        "input_durations_ms": durations,
        "output_durations_ms": split_durations,
        "input_loop_duration_ms": sum(durations),
        "output_loop_duration_ms": sum(split_durations),
        "pair_inference_seconds": pair_seconds,
        "total_seconds": round(time.perf_counter() - started, 3),
        "cuda_peak_memory_mib": (
            round(torch.cuda.max_memory_allocated() / 1024 / 1024, 1)
            if device.type == "cuda"
            else None
        ),
        "alpha_strategy": "one RIFE flow and blend mask shared by premultiplied RGB and alpha",
        "qa": qa,
    }
    (output_dir / "metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    if production_dir is not None:
        (production_dir.parent / "runtime-rife.json").write_text(
            json.dumps(metrics, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    return 0 if qa["deterministic_checks_passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
