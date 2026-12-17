"""Public Python API of the video measurements (signatures frozen by specs/media-core-video.md, section 3.6).

    from media_core.video.api import probe, scan, iter_frames, motion_events

Errors raise `media_core._contracts.MediaError`. Results are the same dicts as the CLI's "result".
"""
from __future__ import annotations

from typing import Iterator, NamedTuple

import numpy as np

from .._contracts import MediaError  # noqa: F401  (re-exported for callers)
from . import _ff
from .core import make_decoder, open_input, region_pixels, run_motion, run_scan

__all__ = ["Frame", "probe", "scan", "iter_frames", "motion_events", "MediaError"]


class Frame(NamedTuple):
    index: int            # decode order after filtering (counts every frame ffmpeg output)
    t: float              # pts * time_base, seconds; never index / fps
    pts: int
    time_base: str        # "num/den"
    luma: np.ndarray      # (h, w) uint8, ffmpeg's `gray` conversion of the decoded frame


def probe(path: str, ffprobe: str | None = None) -> dict:
    """Container and stream description (spec 3.1). Needs only ffprobe."""
    _, _, pr = open_input(path, None, ffprobe, need_ffmpeg=False)
    return pr


def scan(path: str, max_frames: int | None = None, ffmpeg: str | None = None, ffprobe: str | None = None) -> dict:
    """Decode every frame and report integrity (spec 3.2). Damage is reported in the dict, not raised."""
    return run_scan(path, max_frames=max_frames, ffmpeg=ffmpeg, ffprobe=ffprobe).result


def iter_frames(path: str, region=None, width: int | None = None, ffmpeg: str | None = None,
                ffprobe: str | None = None) -> Iterator[Frame]:
    """Yield frames in presentation order with their own timestamps, streaming (at most ~3 frames alive).

    region: optional fractional (x0, y0, x1, y1) or "x0,y0,x1,y1", mapped onto the decoded frame size.
    width: optional scale (after cropping) to this width, keeping the aspect ratio.
    Frames whose PTS is missing or not increasing (discontinuities, CONTRACTS C-T6) are not yielded.
    """
    if width is not None and (not isinstance(width, int) or width < 1):
        raise MediaError("ARGUMENT_INVALID", f"width must be a positive integer: {width!r}")
    ff, fp, pr = open_input(path, ffmpeg, ffprobe)
    vs = _ff.video_stream(pr)
    crop = None
    if region is not None:
        x0, y0, x1, y1 = region_pixels(region, int(vs.get("width") or 0), int(vs.get("height") or 0))
        crop = (x0, y0, x1 - x0, y1 - y0)
    dec = make_decoder(path, ff, fp, pr, vs, pix_fmt="gray", crop=crop, width=width)
    try:
        for fr in dec:
            if fr.discontinuous:
                continue
            yield Frame(fr.index, fr.t, fr.pts, fr.time_base, fr.data)
    finally:
        dec.close()


def motion_events(path: str, region, threshold: float = 8.0, gap: float = 0.25, grid: int = 4, min_frames: int = 1,
                  ffmpeg: str | None = None, ffprobe: str | None = None) -> dict:
    """Intervals during which the region changes (spec 3.5). Same dict as the CLI's "result"."""
    return run_motion(path, region, threshold=threshold, gap=gap, grid=grid, min_frames=min_frames,
                      ffmpeg=ffmpeg, ffprobe=ffprobe).result
