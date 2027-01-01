import gzip
import sys

import pytest

from renderbench.blendfile import NotABlendFile, parse_header_bytes, read_header, read_header_from_bytes

PAYLOAD = b"REND" + b"\x00" * 60  # what follows the header does not matter for parsing


def test_format0_little_endian_8byte():
    h = parse_header_bytes(b"BLENDER-v405" + PAYLOAD)
    assert (h.file_version, h.format_version, h.pointer_size, h.endian) == (405, 0, 8, "little")
    assert h.blender_version == "4.5"
    assert h.compression == "none"


def test_format0_big_endian_4byte():
    h = parse_header_bytes(b"BLENDER_V279" + PAYLOAD)
    assert (h.file_version, h.pointer_size, h.endian) == (279, 4, "big")
    assert h.blender_version == "2.79"


def test_format1_header():
    h = parse_header_bytes(b"BLENDER17-01v0503" + PAYLOAD)
    assert (h.file_version, h.format_version, h.pointer_size, h.endian) == (503, 1, 8, "little")
    assert h.blender_version == "5.3"


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"NOTBLEND-v405",
        b"BLENDER",
        b"BLENDER*v405",
        b"BLENDER-x405",
        b"BLENDER-vABC",
        b"BLENDER18-01v0503",
        b"BLENDER17-01x0503",
        b"BLENDER17-01v05a3",
    ],
)
def test_rejects_garbage(data):
    with pytest.raises(NotABlendFile):
        parse_header_bytes(data)


def test_read_plain_file(tmp_path):
    p = tmp_path / "scene.blend"
    p.write_bytes(b"BLENDER17-01v0503" + PAYLOAD)
    assert read_header(p).file_version == 503


def test_read_gzip_file(tmp_path):
    p = tmp_path / "old.blend"
    p.write_bytes(gzip.compress(b"BLENDER-v279" + PAYLOAD))
    h = read_header(p)
    assert (h.file_version, h.compression) == (279, "gzip")


def test_zstd_without_decoder_is_unknown_not_an_error():
    blob = b"\x28\xb5\x2f\xfd" + b"\x00" * 32
    h = read_header_from_bytes(blob)
    assert h.compression == "zstd"
    if sys.version_info < (3, 14):
        assert h.file_version is None
        assert h.blender_version is None


def test_not_a_blend_file(tmp_path):
    p = tmp_path / "image.png"
    p.write_bytes(b"\x89PNG\r\n\x1a\n" + PAYLOAD)
    with pytest.raises(NotABlendFile):
        read_header(p)


def test_reading_does_not_modify_file(tmp_path):
    p = tmp_path / "scene.blend"
    content = b"BLENDER-v405" + PAYLOAD
    p.write_bytes(content)
    read_header(p)
    assert p.read_bytes() == content
