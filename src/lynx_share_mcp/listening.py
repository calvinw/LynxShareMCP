"""Helpers for the `listen` tool: argument checks, reading LYNX's 32-bit float WAVs and a 16-bit PCM listening copy.

LYNX writes captures as 32-bit IEEE float stereo WAV (headroom: nothing is clipped or rounded). Some audio inputs
only take 16-bit PCM, so `pcm16_copy` writes a converted copy next to the original (values beyond full scale are
clipped in the copy only; the original keeps them). Python's `wave` module cannot read float WAVs, so the RIFF chunks
are parsed here.
"""

from __future__ import annotations

import array
import math
import struct
import sys
import wave
from pathlib import Path
from typing import Any

MAX_LOOPS = 8
MAX_SECONDS = 120.0


def check_selector(loops: Any, seconds: Any, last_seconds: Any) -> dict[str, Any]:
    """The listen.start args for one selector (none: one loop). Raises ValueError with the reason."""
    given = [name for name, value in (("loops", loops), ("seconds", seconds), ("last_seconds", last_seconds)) if value is not None]
    if len(given) > 1:
        raise ValueError("give at most one of loops, seconds and last_seconds")
    if loops is not None:
        if isinstance(loops, bool) or not isinstance(loops, (int, float)) or not math.isfinite(loops) or loops != int(loops):
            raise ValueError("loops must be a whole number")
        if not 1 <= int(loops) <= MAX_LOOPS:
            raise ValueError(f"loops must be from 1 to {MAX_LOOPS}")
        return {"loops": int(loops)}
    for name, value in (("seconds", seconds), ("last_seconds", last_seconds)):
        if value is not None:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be a positive, finite number")
            if value > MAX_SECONDS:
                raise ValueError(f"{name} is at most {MAX_SECONDS:g}")
            return {name: float(value)}
    return {"loops": 1}


def read_wav(path: str | Path) -> tuple[int, int, int, bytes]:
    """(format tag, channels, rate, bits) and the data chunk of a PCM (1) or IEEE float (3) WAV."""
    data = Path(path).read_bytes()
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError(f"{path} is not a WAV file")
    pos, fmt, payload = 12, None, None
    while pos + 8 <= len(data):
        cid, size = data[pos:pos + 4], struct.unpack_from("<I", data, pos + 4)[0]
        body = data[pos + 8:pos + 8 + size]
        if cid == b"fmt ":
            tag, channels, rate = struct.unpack_from("<HHI", body, 0)
            bits = struct.unpack_from("<H", body, 14)[0]
            if tag == 0xFFFE and len(body) >= 26:  # WAVE_FORMAT_EXTENSIBLE: the subformat's tag
                tag = struct.unpack_from("<H", body, 24)[0]
            fmt = (tag, channels, rate, bits)
        elif cid == b"data":
            payload = body
        pos += 8 + size + (size & 1)
    if fmt is None or payload is None:
        raise ValueError(f"{path} has no fmt or data chunk")
    return (*fmt, payload)


def float_frames(path: str | Path) -> tuple[int, int, array.array]:
    """(channels, rate, interleaved float samples) of a 32-bit float WAV."""
    tag, channels, rate, bits, payload = read_wav(path)
    if tag != 3 or bits != 32:
        raise ValueError(f"{path} is not a 32-bit float WAV (format {tag}, {bits} bits)")
    samples = array.array("f")
    samples.frombytes(payload[: len(payload) // 4 * 4])
    if sys.byteorder != "little":
        samples.byteswap()
    return channels, rate, samples


def pcm16_copy(path: str | Path) -> str:
    """Writes <name>-pcm16.wav beside a float WAV (same rate and channels, clipped to full scale); returns its path."""
    channels, rate, samples = float_frames(path)
    out = array.array("h", (max(-32768, min(32767, int(round(v * 32767.0)))) for v in samples))
    if sys.byteorder != "little":
        out.byteswap()
    target = Path(path).with_name(Path(path).stem + "-pcm16.wav")
    with wave.open(str(target), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(out.tobytes())
    return str(target)
