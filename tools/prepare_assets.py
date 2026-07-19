from pathlib import Path
import sys

from PIL import Image


def main() -> None:
    if len(sys.argv) != 4:
        raise SystemExit("usage: prepare_assets.py INPUT_WEBP OUTPUT_PNG OUTPUT_ICO")

    source = Path(sys.argv[1])
    output_png = Path(sys.argv[2])
    output_ico = Path(sys.argv[3])
    output_png.parent.mkdir(parents=True, exist_ok=True)
    output_ico.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(source) as atlas_source:
        atlas = atlas_source.convert("RGBA")
    if atlas.width % 3072 != 0 or atlas.height % 1872 != 0:
        raise SystemExit(f"atlas must be an integer multiple of 3072x1872: {atlas.size}")
    atlas_scale_x = atlas.width // 3072
    atlas_scale_y = atlas.height // 1872
    if atlas_scale_x != atlas_scale_y:
        raise SystemExit(f"atlas scale must match on both axes: {atlas.size}")
    atlas.save(output_png, format="PNG", compress_level=6)

    cell_width = 192 * atlas_scale_x
    cell_height = 208 * atlas_scale_x
    first_frame = atlas.crop((0, 0, cell_width, cell_height))
    alpha_box = first_frame.getchannel("A").getbbox()
    if alpha_box is None:
        raise SystemExit("first frame is transparent")
    character = first_frame.crop(alpha_box)
    side = max(character.size)
    margin = max(4, side // 12)
    icon_canvas = Image.new("RGBA", (side + margin * 2, side + margin * 2), (0, 0, 0, 0))
    x = (icon_canvas.width - character.width) // 2
    y = (icon_canvas.height - character.height) // 2
    icon_canvas.alpha_composite(character, (x, y))
    icon_canvas.save(output_ico, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])

    print(f"prepared atlas={output_png} icon={output_ico}")


if __name__ == "__main__":
    main()
