"""The listen tool's helpers (no LYNX needed): argument checks and the float WAV -> 16-bit PCM copy."""

import array
import math
import struct
import wave

import pytest

from lynx_share_mcp import listening


def _float_wav(path, frames, rate=48000):
    data = array.array("f", [v for pair in frames for v in pair]).tobytes()
    fmt = struct.pack("<HHIIHH", 3, 2, rate, rate * 8, 8, 32)
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(data)) + data
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)


def test_selector_defaults_and_bounds():
    assert listening.check_selector(None, None, None) == {"loops": 1}
    assert listening.check_selector(2, None, None) == {"loops": 2}
    assert listening.check_selector(3.0, None, None) == {"loops": 3}
    assert listening.check_selector(None, 10, None) == {"seconds": 10.0}
    assert listening.check_selector(None, None, 15.5) == {"last_seconds": 15.5}
    for bad in [(1.5, None, None), (0, None, None), (9, None, None), (True, None, None),
                (None, 0, None), (None, -1, None), (None, math.nan, None), (None, math.inf, None), (None, 121, None),
                (None, None, 0), (1, 2, None), (None, 2, 3)]:
        with pytest.raises(ValueError):
            listening.check_selector(*bad)


def test_pcm16_copy_keeps_rate_channels_and_order(tmp_path):
    src = tmp_path / "listen-x.wav"
    _float_wav(src, [(0.0, 0.5), (1.5, -0.25), (-2.0, 0.0)], rate=44100)
    channels, rate, samples = listening.float_frames(src)
    assert (channels, rate) == (2, 44100)
    assert list(samples) == [0.0, 0.5, 1.5, -0.25, -2.0, 0.0]  # (the original keeps values past full scale)
    out = listening.pcm16_copy(src)
    with wave.open(out) as w:
        assert (w.getnchannels(), w.getframerate(), w.getsampwidth(), w.getnframes()) == (2, 44100, 2, 3)
        pcm = array.array("h")
        pcm.frombytes(w.readframes(3))
    assert list(pcm) == [0, 16384, 32767, -8192, -32768, 0]


def test_read_wav_refuses_pcm_as_float(tmp_path):
    p = tmp_path / "pcm.wav"
    with wave.open(str(p), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(b"\0" * 8)
    with pytest.raises(ValueError):
        listening.float_frames(p)
