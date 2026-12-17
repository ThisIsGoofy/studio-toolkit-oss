"""Streaming RIFF/WAVE reader: standard library for the header, numpy for sample decoding.

Supported (specs/media-core-audio.md section 3): PCM unsigned 8-bit, signed 16/24/32-bit, IEEE float
32/64, and WAVE_FORMAT_EXTENSIBLE with those sub-formats; 1-8 channels; 8 kHz to 384 kHz.
Everything else fails with MediaError("INPUT_UNSUPPORTED") naming the format.

Memory is O(block x channels): `WavReader.blocks()` reads `block_frames` frames at a time.
"""
from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field
from typing import Iterator

from .._contracts import MediaError, Warning_

WAVE_FORMAT_PCM = 0x0001
WAVE_FORMAT_IEEE_FLOAT = 0x0003
WAVE_FORMAT_EXTENSIBLE = 0xFFFE

FORMAT_NAMES = {
    0x0001: "PCM", 0x0002: "MS ADPCM", 0x0003: "IEEE float", 0x0006: "A-law", 0x0007: "mu-law",
    0x0011: "IMA ADPCM", 0x0031: "GSM 6.10", 0x0050: "MPEG", 0x0055: "MPEG Layer 3", 0x0161: "WMA",
    0x2000: "AC-3", 0xFFFE: "WAVE_FORMAT_EXTENSIBLE",
}

# KSDATAFORMAT_SUBTYPE_* GUIDs: the first 4 bytes (little-endian) carry the format tag, the rest is fixed.
_GUID_TAIL = bytes.fromhex("000010008000 00aa00389b71".replace(" ", ""))

# WAVE_FORMAT_EXTENSIBLE dwChannelMask bit order.
SPEAKER_BITS = ("FL", "FR", "FC", "LFE", "BL", "BR", "FLC", "FRC", "BC", "SL", "SR", "TC",
                "TFL", "TFC", "TFR", "TBL", "TBC", "TBR")

MIN_RATE, MAX_RATE, MAX_CHANNELS = 8000, 384000, 8


def format_name(tag: int) -> str:
    return f"{FORMAT_NAMES.get(tag, 'unknown')} (format tag 0x{tag:04X})"


def _unsupported(msg: str, **details) -> MediaError:
    return MediaError("INPUT_UNSUPPORTED", msg, **details)


@dataclass
class WavInfo:
    path: str
    format_tag: int                 # wFormatTag as stored
    sub_format: int                 # effective tag (the extensible sub-format, else format_tag)
    sample_kind: str                # u8 | s16 | s24 | s32 | f32 | f64
    channels: int
    sample_rate: int
    block_align: int
    bits_per_sample: int            # container bits
    valid_bits: int | None
    channel_mask: int | None
    data_offset: int
    data_bytes: int                 # bytes usable (whole frames that exist in the file)
    declared_data_bytes: int
    frames: int
    warnings: list = field(default_factory=list)

    @property
    def sample_bytes(self) -> int:
        return self.block_align // self.channels


def sniff(path: str) -> str | None:
    """Return the 4-byte RIFF family id ('RIFF', 'RF64', 'BW64', 'RIFX') when the file starts like a WAVE file."""
    with open(path, "rb") as f:
        head = f.read(12)
    if len(head) >= 4 and head[:4] in (b"RIFF", b"RF64", b"BW64", b"RIFX"):
        return head[:4].decode("ascii")
    return None


MAX_CHUNKS = 100000
_4G = 1 << 32


def _chunk_header_at(f, pos: int, size: int) -> bool:
    """True when a plausible chunk header (4 printable ASCII bytes, a size that fits in the file) starts at pos."""
    if pos + 8 > size:
        return False
    f.seek(pos)
    hdr = f.read(8)
    if len(hdr) < 8:
        return False
    cid, csize = struct.unpack("<4sI", hdr)
    return all(0x20 <= c <= 0x7E for c in cid) and pos + 8 + csize <= size + 1


def _resolve_data_size(f, size: int, riff_size: int, data_offset: int, declared: int, warnings: list) -> int:
    """Decide how many data bytes to read when the 32-bit sizes cannot be trusted.

    - declared 0xFFFFFFFF (size not filled in by a streaming writer): read to end of file, DATA_SIZE_UNSET.
    - declared 0 but bytes follow that are not a chunk header (writer never finished): read to end of file,
      DATA_SIZE_ZERO.
    - a file over 4 GiB whose data chunk ends before the end of the file with no chunk header after it: the
      32-bit size wrapped. If exactly one length declared + k * 2^32 ends at end of file or at a chunk header,
      that length is read (SIZE_WRAPPED); otherwise only the declared bytes are read (SIZE_WRAPPED_SUSPECTED).
    All of these warnings make the run partial (exit 3): the header is wrong, even when the samples are all read.
    """
    end = data_offset + declared
    pad = declared & 1
    if declared == 0xFFFFFFFF:
        n = size - data_offset
        warnings.append(Warning_("DATA_SIZE_UNSET", f"data chunk size is 0xFFFFFFFF (not filled in); read {n} bytes "
                                                    f"to the end of the file"))
        return n
    if declared == 0 and data_offset < size and not _chunk_header_at(f, data_offset, size):
        n = size - data_offset
        warnings.append(Warning_("DATA_SIZE_ZERO", f"data chunk size is 0 but {n} bytes follow it with no chunk "
                                                   f"header; read them to the end of the file (unfinished writer?)"))
        return n
    if size >= _4G and end + pad < size and not _chunk_header_at(f, end + pad, size):
        cands = []
        k = 1
        while end + k * _4G <= size:
            e = end + k * _4G
            if e == size or (e + pad < size and _chunk_header_at(f, e + pad, size)):
                cands.append(declared + k * _4G)
            k += 1
        riff_note = "" if (riff_size + 8) % _4G == size % _4G else "; RIFF size does not match the file either"
        if len(cands) == 1:
            warnings.append(Warning_("SIZE_WRAPPED", f"file is {size} bytes but the data chunk declares {declared}: "
                                                     f"the 32-bit size wrapped; read {cands[0]} bytes{riff_note}"))
            return cands[0]
        warnings.append(Warning_("SIZE_WRAPPED_SUSPECTED",
                                 f"file is {size} bytes but the data chunk declares {declared} bytes and no chunk "
                                 f"follows it: the 32-bit size probably wrapped; only the declared bytes were read "
                                 f"({len(cands)} candidate lengths){riff_note}"))
    return declared


def parse_wav(path: str) -> WavInfo:
    """Parse the header chunks. Raises MediaError (exit 2) for anything that is not a supported WAVE file."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(12)
        if len(head) < 12:
            raise _unsupported(f"not a RIFF/WAVE file (only {len(head)} bytes): {path}", format="unknown")
        riff, _riff_size, wave = struct.unpack("<4sI4s", head)
        if riff in (b"RF64", b"BW64"):
            raise _unsupported(f"{riff.decode()} (64-bit RIFF) WAVE files are not supported: {path}",
                               format=riff.decode())
        if riff == b"RIFX":
            raise _unsupported(f"RIFX (big-endian RIFF) WAVE files are not supported: {path}", format="RIFX")
        if riff != b"RIFF" or wave != b"WAVE":
            raise _unsupported(f"not a RIFF/WAVE file: {path}", format="unknown")

        fmt: bytes | None = None
        data_offset = data_declared = None
        pos = 12
        walked = 0
        while pos + 8 <= size and walked < MAX_CHUNKS:
            walked += 1
            f.seek(pos)
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            cid, csize = struct.unpack("<4sI", hdr)
            body = pos + 8
            if cid == b"fmt " and fmt is None:
                fmt = f.read(min(csize, 64))
            elif cid == b"data" and data_offset is None:
                data_offset, data_declared = body, csize
            nxt = body + csize + (csize & 1)  # chunks are padded to an even size
            if nxt <= pos:
                break
            pos = nxt
            if data_offset is not None and fmt is not None:
                break  # both found: later chunks are not needed (and a wrapped data size points into samples)

    if fmt is None:
        raise _unsupported(f"WAVE file has no 'fmt ' chunk: {path}", format="missing fmt chunk")
    if len(fmt) < 16:
        raise _unsupported(f"WAVE 'fmt ' chunk too short ({len(fmt)} bytes): {path}", format="corrupt fmt chunk")
    tag, channels, rate, _avg, block_align, bits = struct.unpack("<HHIIHH", fmt[:16])
    sub = tag
    valid_bits = None
    mask = None
    if tag == WAVE_FORMAT_EXTENSIBLE:
        if len(fmt) < 40:
            raise _unsupported(f"WAVE_FORMAT_EXTENSIBLE 'fmt ' chunk too short ({len(fmt)} bytes): {path}",
                               format="WAVE_FORMAT_EXTENSIBLE")
        valid_bits, mask = struct.unpack("<HI", fmt[18:24])
        guid = fmt[24:40]
        sub = struct.unpack("<I", guid[:4])[0]
        if guid[4:] != _GUID_TAIL or sub > 0xFFFF:
            raise _unsupported(f"WAVE_FORMAT_EXTENSIBLE with unknown sub-format GUID {guid.hex()}: {path}",
                               format="WAVE_FORMAT_EXTENSIBLE", subformat_guid=guid.hex())
    where = format_name(tag) if sub == tag else f"WAVE_FORMAT_EXTENSIBLE sub-format {format_name(sub)}"
    if sub not in (WAVE_FORMAT_PCM, WAVE_FORMAT_IEEE_FLOAT):
        raise _unsupported(f"unsupported WAVE sample format {where}: {path}", format=FORMAT_NAMES.get(sub, "unknown"),
                           format_tag=sub)
    if channels == 0:
        raise _unsupported(f"WAVE file declares zero channels ({where}): {path}", format=where)
    if channels > MAX_CHANNELS:
        raise _unsupported(f"{channels} channels: at most {MAX_CHANNELS} are supported ({where}): {path}",
                           format=where)
    if not (MIN_RATE <= rate <= MAX_RATE):
        raise _unsupported(f"sample rate {rate} Hz outside {MIN_RATE}-{MAX_RATE} Hz ({where}): {path}", format=where)
    if bits == 0:
        raise _unsupported(f"bits_per_sample is 0 ({where}): {path}", format=where)
    container = (bits + 7) // 8
    if sub == WAVE_FORMAT_IEEE_FLOAT:
        if bits not in (32, 64):
            raise _unsupported(f"IEEE float with {bits} bits per sample is not supported ({where}): {path}",
                               format=where)
        kind = "f32" if bits == 32 else "f64"
    else:
        if container > 4:
            raise _unsupported(f"PCM with {bits} bits per sample is not supported ({where}): {path}", format=where)
        kind = {1: "u8", 2: "s16", 3: "s24", 4: "s32"}[container]
    if block_align != channels * container:
        raise _unsupported(
            f"block_align {block_align} is inconsistent with bits_per_sample {bits} x {channels} channels "
            f"(expected {channels * container}) ({where}): {path}", format=where, block_align=block_align,
            bits_per_sample=bits, channels=channels)
    if valid_bits is not None and valid_bits > container * 8:
        raise _unsupported(f"valid bits {valid_bits} exceed the {container * 8}-bit container ({where}): {path}",
                           format=where)

    warnings: list = []
    if data_offset is None:
        # A fmt chunk but no data chunk: an incomplete file. Nothing to read.
        warnings.append(Warning_("TRUNCATED", "WAVE file has no 'data' chunk; no samples read"))
        data_offset, data_declared, available = size, 0, 0
    else:
        available = max(0, size - data_offset)
        with open(path, "rb") as f:
            data_declared = _resolve_data_size(f, size, _riff_size, data_offset, data_declared, warnings)
        if data_declared > available:
            warnings.append(Warning_("TRUNCATED", f"data chunk declares {data_declared} bytes but only {available} "
                                                  f"exist before end of file; read what exists"))
    usable = min(data_declared, available)
    rem = usable % block_align
    if rem:
        warnings.append(Warning_("TRUNCATED", f"data ends with a partial frame ({rem} of {block_align} bytes); "
                                              f"it was dropped"))
        usable -= rem
    return WavInfo(path=path, format_tag=tag, sub_format=sub, sample_kind=kind, channels=channels, sample_rate=rate,
                   block_align=block_align, bits_per_sample=bits,
                   valid_bits=valid_bits if tag == WAVE_FORMAT_EXTENSIBLE else None,
                   channel_mask=mask, data_offset=data_offset, data_bytes=usable,
                   declared_data_bytes=data_declared, frames=usable // block_align, warnings=warnings)


def decode_frames(raw: bytes, kind: str, channels: int):
    """Raw little-endian frames -> float64 array (frames, channels), scaled per spec section 3."""
    import numpy as np

    if kind == "u8":
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    elif kind == "s16":
        x = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif kind == "s24":
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        v = (v ^ 0x800000) - 0x800000
        x = v.astype(np.float64) / 8388608.0
    elif kind == "s32":
        x = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    elif kind == "f32":
        x = np.frombuffer(raw, dtype="<f4").astype(np.float64)
    elif kind == "f64":
        x = np.frombuffer(raw, dtype="<f8").astype(np.float64)
    else:  # pragma: no cover - parse_wav never produces another kind
        raise ValueError(kind)
    return x.reshape(-1, channels)


class WavReader:
    """Block reader over a parsed WAVE file."""

    def __init__(self, info: WavInfo):
        self.info = info

    def blocks(self, block_frames: int, max_frames: int | None = None) -> Iterator:
        info = self.info
        total = info.frames if max_frames is None else min(info.frames, max_frames)
        done = 0
        with open(info.path, "rb") as f:
            f.seek(info.data_offset)
            while done < total:
                n = min(block_frames, total - done)
                raw = f.read(n * info.block_align)
                got = len(raw) // info.block_align
                if got == 0:
                    break
                if got != n:  # the file shrank while reading: never end silently
                    raw = raw[:got * info.block_align]
                    info.warnings.append(Warning_("TRUNCATED", f"file ended early while reading: {done + got} of "
                                                               f"{total} frames"))
                yield decode_frames(raw, info.sample_kind, info.channels)
                done += got
                if got != n:
                    break
