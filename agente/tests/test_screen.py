"""Las fuentes de imagen y clics, con un móvil de mentira que responde como el `adb` de verdad."""

import io
import sys

import numpy as np
import pytest
from PIL import Image

from farol import screen
from farol.screen import Android, SourceError, android_devices, open_source

FAKE_ADB = """#!{python}
import pathlib, sys
here = pathlib.Path(__file__).parent
args = sys.argv[1:]
with open(here / "ordenes.txt", "a") as f:
    f.write(" ".join(args) + "\\n")
if args[0] == "devices":
    print("List of devices attached")
    print((here / "moviles.txt").read_text())
elif "screencap" in args:
    sys.stdout.buffer.write((here / "pantalla.png").read_bytes())
elif (here / "error.txt").exists():
    sys.exit((here / "error.txt").read_text())
"""


@pytest.fixture
def phone(tmp_path, monkeypatch):
    if sys.platform == "win32":
        pytest.skip("el móvil de mentira es un script de Unix")
    adb = tmp_path / "adb"
    adb.write_text(FAKE_ADB.replace("{python}", sys.executable))
    adb.chmod(0o755)
    (tmp_path / "moviles.txt").write_text("R58N123 device usb:1-1 product:a52 model:Galaxy_A52 device:a52\n")
    img = np.zeros((40, 20, 3), np.uint8)
    img[5, 7] = (10, 200, 30)
    out = io.BytesIO()
    Image.fromarray(img).save(out, "PNG")
    (tmp_path / "pantalla.png").write_bytes(out.getvalue())
    monkeypatch.setattr(screen, "_adb_path", lambda: str(adb))
    monkeypatch.setattr(screen.time, "sleep", lambda s: None)
    return tmp_path


def orders(phone):
    return [line for line in (phone / "ordenes.txt").read_text().splitlines() if not line.startswith("devices")]


def test_phone_sees_and_touches(phone):
    source = open_source({"kind": "android"})
    assert source.name == "Galaxy A52"
    img = source.grab()
    assert img.shape == (40, 20, 3) and tuple(img[5, 7]) == (10, 200, 30)
    source.click(100.4, 250.6)
    source.drag((10, 20), (110, 20))
    source.type_text(50, 60, "1250 fichas")
    assert orders(phone) == [
        "-s R58N123 exec-out screencap -p",
        "-s R58N123 shell input tap 100 251",
        "-s R58N123 shell input swipe 10 20 110 20 300",
        "-s R58N123 shell input tap 50 60",
        "-s R58N123 shell input keyevent KEYCODE_MOVE_END" + " KEYCODE_DEL" * 12,
        "-s R58N123 shell input text 1250",
    ]


def test_phone_problems_are_explained(phone):
    (phone / "moviles.txt").write_text("R58N123 unauthorized usb:1-1\n")
    assert android_devices() == [{"serial": "R58N123", "name": "R58N123", "ready": False}]
    with pytest.raises(SourceError, match="No encuentro el móvil"):
        Android()

    (phone / "moviles.txt").write_text("A1 device model:Uno\nB2 device model:Dos\n")
    source = Android("B2")
    assert source.name == "Dos"
    (phone / "error.txt").write_text("error: device unauthorized.")
    with pytest.raises(SourceError, match="permiso para la depuración"):
        source.click(1, 1)
    (phone / "error.txt").write_text("adb: device 'B2' not found")
    with pytest.raises(SourceError, match="No encuentro el móvil"):
        source.click(1, 1)
    (phone / "pantalla.png").write_bytes(b"")
    with pytest.raises(SourceError, match="desbloquéalo"):
        source.grab()


def test_missing_adb(monkeypatch, tmp_path):
    monkeypatch.setattr(screen, "_adb_path", lambda: str(tmp_path / "no-existe"))
    with pytest.raises(SourceError, match="pip install adbutils"):
        android_devices()
