"""Validate browser-normalized PNG images without third-party image decoders."""

from base64 import b64decode
from dataclasses import dataclass, field
from struct import pack, unpack_from
from typing import Literal
from zlib import crc32, decompressobj
from zlib import error as ZlibError

from nexusai.core.exceptions import InvalidInputError

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGE_BASE64_CHARACTERS = ((MAX_IMAGE_BYTES + 2) // 3) * 4
MAX_IMAGE_PIXELS = 16_000_000
MAX_IMAGE_SIDE = 3072
MAX_PNG_CHUNKS = 4096
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
ImageMediaType = Literal["image/png"]
PreparedMediaType = Literal["image/png"]


@dataclass(frozen=True, slots=True)
class PreparedImage:
    data: bytes = field(repr=False)
    media_type: PreparedMediaType
    width: int
    height: int


def _chunk(kind: bytes, payload: bytes) -> bytes:
    return pack(">I", len(payload)) + kind + payload + pack(">I", crc32(kind + payload))


def _read_png(data: bytes) -> tuple[bytes, bytes, int, int, int]:
    """Accept only non-interlaced, eight-bit RGB/RGBA single-image PNGs."""
    if not data.startswith(PNG_SIGNATURE):
        raise InvalidInputError("Expected a browser-normalized PNG image.")

    offset = len(PNG_SIGNATURE)
    header = b""
    pixels = bytearray()
    width = height = channels = 0
    idat_closed = False
    for index in range(MAX_PNG_CHUNKS):
        if len(data) - offset < 12:
            break
        size = unpack_from(">I", data, offset)[0]
        end = offset + 12 + size
        if end > len(data):
            raise InvalidInputError("Truncated PNG chunk.")
        kind = data[offset + 4 : offset + 8]
        if not (
            len(kind) == 4
            and all(65 <= n <= 90 or 97 <= n <= 122 for n in kind)
            and 65 <= kind[2] <= 90
        ):
            raise InvalidInputError("Invalid PNG chunk type.")
        payload = data[offset + 8 : end - 4]
        expected_crc = unpack_from(">I", data, end - 4)[0]
        if crc32(kind + payload) != expected_crc:
            raise InvalidInputError("PNG chunk checksum mismatch.")
        offset = end

        if index == 0:
            if kind != b"IHDR" or size != 13:
                raise InvalidInputError("Invalid PNG header.")
            width, height, depth, colour, compression, filtering, interlace = (
                unpack_from(">IIBBBBB", payload)
            )
            if (
                not 1 <= width <= MAX_IMAGE_SIDE
                or not 1 <= height <= MAX_IMAGE_SIDE
                or width * height > MAX_IMAGE_PIXELS
            ):
                raise InvalidInputError("PNG dimensions exceed the supported limit.")
            if (depth, compression, filtering, interlace) != (8, 0, 0, 0):
                raise InvalidInputError("Only non-interlaced 8-bit PNGs are supported.")
            if colour not in (2, 6):
                raise InvalidInputError("Only RGB or RGBA PNGs are supported.")
            header = payload
            channels = 3 if colour == 2 else 4
            continue

        if kind == b"IDAT":
            if idat_closed:
                raise InvalidInputError("PNG image data must be consecutive.")
            pixels.extend(payload)
            continue

        if kind == b"IEND":
            if size or not pixels or offset != len(data):
                raise InvalidInputError("Invalid PNG ending.")
            return header, bytes(pixels), width, height, channels

        # APNG chunks, palette/transparency transforms and unknown critical
        # chunks are outside this intentionally narrow input contract.
        if kind in (b"acTL", b"fcTL", b"fdAT", b"tRNS") or 65 <= kind[0] <= 90:
            raise InvalidInputError("Unsupported PNG chunk.")
        if pixels:
            idat_closed = True
        # Do not inflate or forward ancillary metadata (EXIF, text, ICC, etc.).

    raise InvalidInputError("Incomplete PNG or too many chunks.")


def _validate_scanlines(
    compressed: bytes, width: int, height: int, channels: int
) -> None:
    stride = width * channels + 1
    expected = stride * height
    inflater = decompressobj()
    try:
        # One extra byte detects a decompression bomb without inflating it.
        raw = inflater.decompress(compressed, expected + 1)
    except ZlibError as error:
        raise InvalidInputError("Invalid PNG compression stream.") from error

    if (
        len(raw) != expected
        or not inflater.eof
        or inflater.unconsumed_tail
        or inflater.unused_data
    ):
        raise InvalidInputError("Invalid PNG decompressed size or trailing data.")
    if any(value > 4 for value in raw[::stride]):
        raise InvalidInputError("Invalid PNG scanline filter.")


def prepare_image(encoded: str, media_type: ImageMediaType) -> PreparedImage:
    """Validate bounded PNG data, then rebuild a metadata-free container."""
    if (
        not encoded
        or len(encoded) > MAX_IMAGE_BASE64_CHARACTERS
        or media_type != "image/png"
    ):
        raise InvalidInputError("Expected a normalized PNG image.")
    try:
        data = b64decode(encoded, validate=True)
    except ValueError as error:
        raise InvalidInputError("Invalid base64 image input.") from error
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise InvalidInputError("Image size exceeds the supported limit.")

    header, compressed, width, height, channels = _read_png(data)
    _validate_scanlines(compressed, width, height, channels)
    prepared = (
        PNG_SIGNATURE
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", compressed)
        + _chunk(b"IEND", b"")
    )
    return PreparedImage(prepared, "image/png", width, height)
