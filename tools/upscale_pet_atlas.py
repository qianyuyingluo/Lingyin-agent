"""Upscale the Lingyin assistant atlas with the user's local Real-ESRGAN weights.

The atlas is processed one 192x208 frame at a time. This prevents neighboring
animation cells from bleeding into one another and keeps unused cells fully
transparent. This script never downloads weights.
"""

from __future__ import annotations

import argparse
import sys
import types
from pathlib import Path

import cv2
import numpy as np
import torch
from tqdm import tqdm


# Compatibility shim required by the installed BasicSR/torchvision versions.
try:
    import torchvision.transforms.functional as functional

    functional_tensor = types.ModuleType("torchvision.transforms.functional_tensor")
    functional_tensor.rgb_to_grayscale = functional.rgb_to_grayscale
    sys.modules["torchvision.transforms.functional_tensor"] = functional_tensor
except Exception:
    pass

from basicsr.archs.rrdbnet_arch import RRDBNet
from realesrgan import RealESRGANer


BASE_CELL_WIDTH = 192
BASE_CELL_HEIGHT = 208
COLUMNS = 8
ROWS = 9
EXPECTED_SIZE = (BASE_CELL_WIDTH * COLUMNS, BASE_CELL_HEIGHT * ROWS)

MODEL_CONFIGS = {
    "x4plus": {
        "filename": "RealESRGAN_x4plus.pth",
        "blocks": 23,
    },
    "x4plus_anime_6B": {
        "filename": "RealESRGAN_x4plus_anime_6B.pth",
        "blocks": 6,
    },
}


def parse_args() -> argparse.Namespace:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description="逐帧把绫音助手图集进行 4 倍超分，并保留透明通道。"
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=project_root / "pipeline/output/lingyin-atlas-codex.webp",
        help="原始 1536x1872 助手图集（默认使用生产流水线的 Codex 图集）",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=project_root / "pipeline/output/lingyin-atlas-upscaled.png",
        help="输出 6144x7488 透明 PNG",
    )
    parser.add_argument(
        "--weights-dir",
        type=Path,
        default=project_root / "tools",
        help="Real-ESRGAN 权重目录（默认使用项目 tools 目录内附带的权重）",
    )
    parser.add_argument(
        "--model",
        choices=sorted(MODEL_CONFIGS),
        default="x4plus_anime_6B",
        help="动漫人物默认使用 x4plus_anime_6B",
    )
    parser.add_argument(
        "--tile",
        type=int,
        default=0,
        help="单帧很小，RTX 5070 Ti 默认无需分块；显存不足时可设为 128",
    )
    parser.add_argument(
        "--alpha-upsampler",
        choices=("bicubic", "realesrgan"),
        default="bicubic",
        help="透明边缘默认用 bicubic，更稳定且速度更快",
    )
    return parser.parse_args()


def read_image(path: Path) -> np.ndarray:
    data = np.fromfile(path, dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_UNCHANGED)
    if image is None:
        raise RuntimeError(f"无法读取图片：{path}")
    return image


def write_png(path: Path, image: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, encoded = cv2.imencode(".png", image, [cv2.IMWRITE_PNG_COMPRESSION, 6])
    if not ok:
        raise RuntimeError(f"无法编码 PNG：{path}")
    encoded.tofile(path)


def create_upsampler(args: argparse.Namespace) -> RealESRGANer:
    config = MODEL_CONFIGS[args.model]
    weight_path = args.weights_dir / config["filename"]
    if not weight_path.is_file():
        raise FileNotFoundError(f"没有找到权重：{weight_path}")

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    use_half = device.type == "cuda"
    if device.type == "cuda":
        device_name = torch.cuda.get_device_name(0)
    else:
        device_name = "CPU（会非常慢）"
    print(f"[设备] {device_name} | FP16={use_half}")
    print(f"[权重] {weight_path}")

    model = RRDBNet(
        num_in_ch=3,
        num_out_ch=3,
        num_feat=64,
        num_block=config["blocks"],
        num_grow_ch=32,
        scale=4,
    )
    return RealESRGANer(
        scale=4,
        model_path=str(weight_path),
        model=model,
        tile=max(0, args.tile),
        tile_pad=10,
        pre_pad=0,
        half=use_half,
        device=device,
    )


def main() -> int:
    args = parse_args()
    input_path = args.input.resolve()
    output_path = args.output.resolve()
    if input_path == output_path:
        raise ValueError("输出路径不能覆盖原始图集。")

    atlas = read_image(input_path)
    if atlas.shape[1::-1] != EXPECTED_SIZE:
        raise ValueError(
            f"输入尺寸必须是 {EXPECTED_SIZE[0]}x{EXPECTED_SIZE[1]}，"
            f"实际为 {atlas.shape[1]}x{atlas.shape[0]}"
        )
    if atlas.ndim != 3 or atlas.shape[2] != 4:
        raise ValueError("输入图集必须包含 RGBA 透明通道。")

    upsampler = create_upsampler(args)
    output = np.zeros((EXPECTED_SIZE[1] * 4, EXPECTED_SIZE[0] * 4, 4), dtype=np.uint8)

    used_cells = []
    for row in range(ROWS):
        for column in range(COLUMNS):
            y0 = row * BASE_CELL_HEIGHT
            x0 = column * BASE_CELL_WIDTH
            cell = atlas[y0 : y0 + BASE_CELL_HEIGHT, x0 : x0 + BASE_CELL_WIDTH]
            if np.any(cell[..., 3]):
                used_cells.append((row, column, cell))

    print(f"[开始] {len(used_cells)} 个有效动画帧，逐帧 4× 超分")
    with tqdm(total=len(used_cells), desc="Upscaling", unit="frame") as progress:
        for row, column, cell in used_cells:
            enhanced, mode = upsampler.enhance(
                cell,
                outscale=4,
                alpha_upsampler=args.alpha_upsampler,
            )
            if mode != "RGBA" or enhanced.ndim != 3 or enhanced.shape[2] != 4:
                raise RuntimeError(f"第 {row} 行第 {column} 列没有输出 RGBA 图片。")
            expected_cell_size = (BASE_CELL_WIDTH * 4, BASE_CELL_HEIGHT * 4)
            if enhanced.shape[1::-1] != expected_cell_size:
                raise RuntimeError(
                    f"第 {row} 行第 {column} 列尺寸错误："
                    f"{enhanced.shape[1]}x{enhanced.shape[0]}"
                )

            # Fully transparent pixels must not retain hidden RGB residue.
            transparent = enhanced[..., 3] == 0
            enhanced[..., :3][transparent] = 0
            y0 = row * BASE_CELL_HEIGHT * 4
            x0 = column * BASE_CELL_WIDTH * 4
            output[y0 : y0 + BASE_CELL_HEIGHT * 4, x0 : x0 + BASE_CELL_WIDTH * 4] = enhanced
            progress.update(1)

    write_png(output_path, output)
    print(f"[完成] {output_path}")
    print(f"[尺寸] {output.shape[1]}x{output.shape[0]} | RGBA | unused cells transparent")
    print("[下一步] 用该图片重新构建助手：")
    print(
        "powershell.exe -NoProfile -ExecutionPolicy Bypass -File "
        f'"{Path(__file__).resolve().parents[1] / "build.ps1"}" '
        f'-Atlas "{output_path}"'
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n[取消] 用户中止。")
        raise SystemExit(130)
