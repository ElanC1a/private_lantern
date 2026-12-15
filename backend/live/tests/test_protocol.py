import pytest

from live.protocol import FrameHeader, encode_frame, parse_frame


def test_frame_round_trip():
    header = FrameHeader(heading=87.5, tilt=-3.0, captured_at=1234.0)
    assert parse_frame(encode_frame(b"jpeg bytes", header)) == (header, b"jpeg bytes")


def test_frame_without_metadata():
    assert parse_frame(b"\x00\x00\x00\x00jpeg") == (FrameHeader(), b"jpeg")


@pytest.mark.parametrize("message", [b"", b"\x00\x00", b"\x00\x00\x00\x09{}", b"\x00\x00\x00\x02[]jpeg", b"\x00\x00\x00\x03{x}jpeg"])
def test_malformed_frames_are_rejected(message):
    with pytest.raises(ValueError):
        parse_frame(message)
