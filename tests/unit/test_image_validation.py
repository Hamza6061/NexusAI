"""Offline PNG validation tests without an image processing dependency."""

from base64 import b64encode
from struct import pack
from zlib import compress, crc32

import pytest

from nexusai.application.services import image_validation
from nexusai.application.services.image_validation import prepare_image
from nexusai.core.exceptions import InvalidInputError

SIGNATURE = b"\x89PNG\r\n\x1a\n"


def chunk(kind, data):
    return pack(">I", len(data)) + kind + data + pack(">I", crc32(kind + data))


def png(
    width=32,
    height=24,
    colour=2,
    depth=8,
    interlace=0,
    raw=None,
    extra=b"",
    compressed=None,
):
    header = pack(">IIBBBBB", width, height, depth, colour, 0, 0, interlace)
    if raw is None:
        channels = 4 if colour == 6 else 3
        raw = (b"\0" + bytes([50]) * width * channels) * height
    if compressed is None:
        compressed = compress(raw)
    return (
        SIGNATURE
        + chunk(b"IHDR", header)
        + extra
        + chunk(b"IDAT", compressed)
        + chunk(b"IEND", b"")
    )


def encode(data):
    return b64encode(data).decode("ascii")


@pytest.mark.parametrize("colour", [2, 6])
def test_valid_png(colour):
    data = png(colour=colour)
    result = prepare_image(encode(data), "image/png")
    assert result.data == data
    assert (result.width, result.height) == (32, 24)
    assert result.media_type == "image/png"


def test_original_metadata_removed():
    data = png(extra=chunk(b"tEXt", b"private\0secret"))
    assert prepare_image(encode(data), "image/png").data == png()


@pytest.mark.parametrize("encoded", ["", "!!!!", "YWJj", "YQ=="])
def test_invalid_image(encoded):
    with pytest.raises(InvalidInputError):
        prepare_image(encoded, "image/png")


def test_non_png_media_type():
    with pytest.raises(InvalidInputError):
        prepare_image(encode(png()), "image/jpeg")


@pytest.mark.parametrize(
    "data",
    [
        png(depth=16),
        png(colour=3),
        png(interlace=1),
        png(extra=chunk(b"acTL", pack(">II", 2, 0))),
        png(extra=chunk(b"tRNS", b"\0" * 6)),
        png(extra=chunk(b"ABCD", b"")),
        png(compressed=b"invalid"),
        png(raw=b"\x00" * 200000),
        png(raw=b"\x00"),
        png(raw=(b"\x05" + b"\0" * 96) * 24),
        png()[:-1],
        png() + b"extra",
        SIGNATURE + chunk(b"IEND", b""),
    ],
)
def test_malformed_unsupported_or_oversized(data):
    with pytest.raises(InvalidInputError):
        prepare_image(encode(data), "image/png")


def test_crc_validation():
    corrupted = bytearray(png())
    corrupted[20] ^= 1
    with pytest.raises(InvalidInputError):
        prepare_image(encode(corrupted), "image/png")


def test_pixel_budget(monkeypatch):
    monkeypatch.setattr(image_validation, "MAX_IMAGE_PIXELS", 100)
    with pytest.raises(InvalidInputError):
        prepare_image(encode(png()), "image/png")


def test_byte_budget(monkeypatch):
    monkeypatch.setattr(image_validation, "MAX_IMAGE_BYTES", 4)
    with pytest.raises(InvalidInputError):
        prepare_image(encode(png()), "image/png")


def test_chunk_budget(monkeypatch):
    monkeypatch.setattr(image_validation, "MAX_PNG_CHUNKS", 1)
    with pytest.raises(InvalidInputError):
        prepare_image(encode(png()), "image/png")
