from pathlib import Path

from PIL import Image

from app.photos.metadata import extract_exif as extract_exif


def extract_color_palette(image_path: Path, n: int = 5) -> list[str]:
    """대표 색상 n개를 HEX 문자열로 반환"""
    try:
        with Image.open(image_path) as img:
            img = img.convert("RGB").resize((150, 150))
            result = img.quantize(colors=n, method=Image.Quantize.MEDIANCUT)
            palette_rgb = result.getpalette()[:n * 3]
            colors = []
            for i in range(0, len(palette_rgb), 3):
                r, g, b = palette_rgb[i], palette_rgb[i + 1], palette_rgb[i + 2]
                colors.append(f"#{r:02x}{g:02x}{b:02x}")
            return colors
    except Exception:
        return []
