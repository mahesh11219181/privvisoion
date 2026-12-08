from __future__ import annotations

from pathlib import Path
from typing import Any


def _status_text(config_dir: Path, port: int) -> str:
    from .cli import _health

    return "Engine: running" if _health(port, config_dir) else "Engine: stopped"


def create_tray_icon(pystray: Any, config_dir: Path, port: int):
    from PIL import Image, ImageDraw
    from .cli import _start, _stop

    def refresh(icon) -> None:
        icon.title = f"PrivVision - {_status_text(config_dir, port)}"
        icon.menu = build_menu()
        icon.update_menu()

    def start(icon, _item) -> None:
        _start(port, config_dir, background=True)
        refresh(icon)

    def stop(icon, _item) -> None:
        _stop(config_dir)
        refresh(icon)

    def build_menu():
        return pystray.Menu(
            pystray.MenuItem(
                lambda _item: _status_text(config_dir, port),
                None,
                enabled=False,
            ),
            pystray.MenuItem("Start engine", start),
            pystray.MenuItem("Stop engine", stop),
            pystray.MenuItem("Quit", lambda icon, _item: icon.stop()),
        )

    image = Image.new("RGB", (64, 64), "white")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((8, 8, 56, 56), radius=10, fill=(16, 24, 40))
    draw.rectangle((18, 19, 46, 25), fill="white")
    draw.rectangle((18, 30, 40, 36), fill="white")
    draw.rectangle((18, 41, 46, 47), fill="white")
    return pystray.Icon(
        "PrivVision",
        image,
        f"PrivVision - {_status_text(config_dir, port)}",
        menu=build_menu(),
    )


def run_tray(config_dir: Path, port: int) -> None:
    try:
        import pystray
    except ImportError as error:
        raise RuntimeError(
            "The tray app is optional; install it with `pip install 'privvision[desktop]'`."
        ) from error
    create_tray_icon(pystray, config_dir, port).run()
