from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np


def normalize_image(source: Path, destination: Path, scale: float) -> None:
    image = cv2.imread(str(source), cv2.IMREAD_COLOR)
    if image is None:
        raise FileNotFoundError(f"无法读取图片: {source}")
    height, width = image.shape[:2]
    scale = max(0.5, min(0.95, scale))
    resized_width = max(2, int(round(width * scale)))
    resized_height = max(2, int(round(height * scale)))

    # 使用原图左上角的纯纸张区域作为底色，避免字幕安全区出现新的硬边框。
    patch_h = min(48, height)
    patch_w = min(48, width)
    background_color = np.median(
        image[:patch_h, :patch_w].reshape(-1, 3), axis=0
    ).astype(np.uint8)
    canvas = np.empty_like(image)
    canvas[:] = background_color

    resized = cv2.resize(
        image,
        (resized_width, resized_height),
        interpolation=cv2.INTER_AREA,
    )
    offset_x = (width - resized_width) // 2
    canvas[:resized_height, offset_x:offset_x + resized_width] = resized

    destination.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(destination), canvas):
        raise RuntimeError(f"无法写入图片: {destination}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="将生图画面缩入上方区域，统一生成底部字幕安全区"
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--scale", type=float, default=0.76)
    parser.add_argument("images", nargs="+", type=Path)
    args = parser.parse_args()

    for source in args.images:
        source = source.resolve()
        destination = args.output_dir.resolve() / f"{source.stem}_safe.png"
        normalize_image(source, destination, args.scale)
        print(f"SAFE_AREA {source} -> {destination}", flush=True)


if __name__ == "__main__":
    main()
