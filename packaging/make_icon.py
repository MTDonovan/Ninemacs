"""Generate the Windows icon from assets/app-icon.png using the installed Qt.

Replace the PNG and rebuild; no separate artwork or imaging dependency needed.
"""
from pathlib import Path
import struct

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter

PROJECT = Path(__file__).resolve().parent.parent
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


def make_icon(source=None, destination=None):
    source = Path(source) if source is not None else PROJECT / "assets/app-icon.png"
    destination = Path(destination) if destination is not None else source.with_suffix(".ico")
    image = QImage(str(source))
    if image.isNull():
        raise ValueError(f"Cannot read app icon: {source}")
    frames = []
    for size in ICON_SIZES:
        frame = QImage(size, size, QImage.Format.Format_ARGB32)
        frame.fill(Qt.GlobalColor.transparent)
        scaled = image.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                              Qt.TransformationMode.SmoothTransformation)
        painter = QPainter(frame)
        painter.drawImage((size - scaled.width()) // 2,
                          (size - scaled.height()) // 2, scaled)
        painter.end()
        data = QByteArray()
        buffer = QBuffer(data)
        if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not frame.save(buffer, "PNG"):
            raise RuntimeError(f"Cannot encode app icon at {size}px")
        buffer.close()
        frames.append(bytes(data))
    offset = 6 + 16 * len(frames)
    directory = []
    for size, payload in zip(ICON_SIZES, frames):
        directory.append(struct.pack("<BBBBHHII", size % 256, size % 256,
                                     0, 0, 1, 32, len(payload), offset))
        offset += len(payload)
    result = struct.pack("<HHH", 0, 1, len(frames)) + b"".join(directory + frames)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(result)
    return destination


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", type=Path)
    parser.add_argument("destination", nargs="?", type=Path)
    args = parser.parse_args()
    print(make_icon(args.source, args.destination))
