"""Local images shown in Org Read view."""
import os
import re
from collections import OrderedDict
from pathlib import Path
from PySide6.QtCore import QUrl
from PySide6.QtGui import QImage, QImageIOHandler, QImageReader

# Qt can read these as pictures, but a link to one means the document.
NOT_IMAGES = {"pdf"}
# Decoded images shared by every Read pane, newest last, within this budget.
CACHE_BYTES = 256 * 1024 * 1024
_sizes = {}
_images = OrderedDict()


def local_path(target, document_path=None):
    """The local file an Org link target names, or None.

    Web links, other schemes and network shares return None, so opening a
    document never waits on a remote or offline host.
    """
    target = target.strip()
    if target.lower().startswith("file://"):
        url = QUrl(target)
        if url.host():
            return None
        target = url.toLocalFile()
    elif target.lower().startswith("file:"):
        target = target[5:]
    elif re.match(r"[a-z][a-z0-9+.-]+:", target, re.I):
        # Two or more letters before the colon is a scheme, not a drive.
        return None
    if not target or target.startswith(("//", "\\\\")):
        return None
    path = Path(target).expanduser()
    if not path.is_absolute():
        path = (document_path.parent if document_path else Path.cwd()) / path
    if str(path).startswith(("//", "\\\\")):
        return None
    return path


def _key(path):
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return str(path), stat.st_mtime_ns, stat.st_size


def _reader(path):
    reader = QImageReader(str(path))
    # Phone photos store their rotation separately from the pixels.
    reader.setAutoTransform(True)
    return reader


def image_size(path):
    """Displayed pixel (width, height) of a readable image file, otherwise None."""
    suffix = path.suffix[1:].lower()
    if suffix in NOT_IMAGES or suffix.encode() not in QImageReader.supportedImageFormats():
        return None
    key = _key(path)
    if key is None:
        return None
    if key not in _sizes:
        if len(_sizes) > 512:
            _sizes.clear()
        reader = _reader(path)
        size = reader.size()
        if size.isValid() and size.width() > 0 and size.height() > 0:
            width, height = size.width(), size.height()
            if reader.transformation() & QImageIOHandler.Transformation.TransformationRotate90:
                width, height = height, width
            _sizes[key] = (width, height)
        else:
            _sizes[key] = None
    return _sizes[key]


def load_image(path):
    """The decoded, upright image, reused until the file changes."""
    key = _key(path)
    if key is None:
        return QImage()
    if key in _images:
        _images.move_to_end(key)
        return _images[key]
    image = _reader(path).read()
    _images[key] = image
    total = sum(item.sizeInBytes() for item in _images.values())
    while total > CACHE_BYTES and len(_images) > 1:
        _, dropped = _images.popitem(last=False)
        total -= dropped.sizeInBytes()
    return image


def fitted(wanted, available):
    return max(1, min(wanted, available))
