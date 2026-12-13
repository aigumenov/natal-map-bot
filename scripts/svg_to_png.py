"""Конвертация SVG-карты в PNG/JPG.

Бот вызывает convert_svg_to_png(...) и отдаёт пользователю PNG вторым
сообщением — открывается на любом устройстве без дополнительных программ.

Зависимость: pip install cairosvg
(нужна системная библиотека cairo: sudo apt install libcairo2 — в Ubuntu
обычно уже стоит).

SVG из kerykeion обычно уже приходит без CSS-переменных (svg.py пишет с
remove_css_variables=True). Этот модуль дополнительно подчищает var(...)
— в том числе вложенные — на случай старой версии kerykeion.
"""
import logging
import re
from pathlib import Path

log = logging.getLogger("svg_to_png")

# var(--имя, запасное_значение) → запасное_значение
_CSS_VAR_RE = re.compile(
    r"var\(\s*(--[A-Za-z0-9_-]+)\s*(?:,\s*((?:[^()]|\([^()]*\))*?)\s*)?\)")

# пустые значения после чистки: прозрачность → 1, цвет → чёрный
_EMPTY_OPACITY_RE = re.compile(r'\b(fill-opacity|stroke-opacity|stop-opacity|opacity)=""')
_EMPTY_COLOR_RE = re.compile(r'\b(fill|stroke|stop-color|color|flood-color)=""')


def _resolve_css_vars(svg_text: str) -> str:
    """Разрешает var(--имя, fallback), включая вложенные: циклом до победы."""
    for _ in range(20):
        if "var(" not in svg_text:
            break
        svg_text = _CSS_VAR_RE.sub(lambda m: (m.group(2) or "").strip(), svg_text)
    if "var(" in svg_text:
        i = svg_text.find("var(")
        log.warning("не разрешилась CSS-переменная, фрагмент: %r",
                    svg_text[max(0, i - 80):i + 160])
    svg_text = _EMPTY_OPACITY_RE.sub(r'\1="1"', svg_text)
    svg_text = _EMPTY_COLOR_RE.sub(r'\1="#000000"', svg_text)
    return svg_text


def convert_svg_to_png(svg_path: Path, out_path: Path | None = None,
                       scale: float = 2.0,
                       background: str = "#ffffff") -> Path:
    """SVG → PNG. scale=2 даёт 2-кратное разрешение — чётко на экранах Retina.

    background заливает белый фон: у SVG фон прозрачный, а JPEG и многие
    просмотрщики прозрачность показывают чёрным.
    """
    try:
        import cairosvg
    except ImportError as err:
        raise RuntimeError("нет пакета cairosvg — установите: pip install cairosvg") from err

    out = out_path or Path(svg_path).with_suffix(".png")
    svg_text = _resolve_css_vars(Path(svg_path).read_text(encoding="utf-8"))
    cairosvg.svg2png(bytestring=svg_text.encode("utf-8"),
                     write_to=str(out),
                     scale=scale, background_color=background)
    log.info("PNG готов: %s (%d КБ)", out, Path(out).stat().st_size // 1024)
    return out


def convert_svg_to_jpg(svg_path: Path, out_path: Path | None = None,
                       scale: float = 2.0, quality: int = 92) -> Path:
    """SVG → JPG. cairosvg пишет только PNG, поэтому идём через Pillow."""
    from PIL import Image

    tmp_png = Path(svg_path).with_suffix(".tmp.png")
    convert_svg_to_png(svg_path, out_path=tmp_png, scale=scale)
    out = out_path or Path(svg_path).with_suffix(".jpg")
    with Image.open(tmp_png) as img:
        img.convert("RGB").save(out, "JPEG", quality=quality)
    tmp_png.unlink(missing_ok=True)
    log.info("JPG готов: %s (%d КБ)", out, Path(out).stat().st_size // 1024)
    return out


if __name__ == "__main__":
    # быстрый тест: python3 scripts/svg_to_png.py путь/к/карте.svg
    import sys
    if len(sys.argv) > 1:
        src = Path(sys.argv[1])
        print(convert_svg_to_png(src))
    else:
        print("использование: python3 scripts/svg_to_png.py карта.svg")
