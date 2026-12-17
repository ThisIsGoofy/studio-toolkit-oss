"""Test helpers for the audio stream: run the CLI in-process or in a child process, and read ffmpeg's
ebur128 reference values."""
from __future__ import annotations

import json
import math
import re
import subprocess
import sys

from common.measure import cli, cli_env


def strict_json(text: str):
    """Parse one JSON object; NaN/Infinity tokens are rejected (they are not JSON)."""
    def bad(tok):
        raise ValueError(f"non-JSON constant {tok}")
    return json.loads(text, parse_constant=bad)


def run_inproc(capsys, *args: str):
    """Run `tig-media <args> --json` in this process. Returns (exit code, parsed stdout object)."""
    from media_core.cli import main

    capsys.readouterr()
    code = main([*args, "--json"])
    out = capsys.readouterr().out
    lines = [ln for ln in out.splitlines() if ln.strip()]
    assert len(lines) == 1, f"expected exactly one JSON line on stdout, got {out!r}"
    return code, strict_json(lines[0])


def run_sub(*args: str, env_extra: dict | None = None, timeout: float = 300):
    """Run the CLI in a child process with piped stdout. Returns CompletedProcess (bytes)."""
    return subprocess.run(cli(*args), capture_output=True, env=cli_env(env_extra), timeout=timeout)


_I = re.compile(r"lavfi\.r128\.I=(-?[0-9.]+|-?inf|nan)")
_TP = re.compile(r"lavfi\.r128\.true_peaks_ch\d+=([0-9.]+)")


def ffmpeg_ebur128(ffmpeg: str, path: str) -> tuple[float, float]:
    """(integrated LUFS from the last lavfi.r128.I metadata value, true peak dBTP from the largest
    lavfi.r128.true_peaks_chN metadata value: linear, 3 decimals)."""
    cmd = [ffmpeg, "-hide_banner", "-nostats", "-nostdin", "-i", path, "-af",
           "ebur128=peak=true:metadata=1:framelog=quiet,ametadata=mode=print:file=-", "-f", "null", "-"]
    p = subprocess.run(cmd, capture_output=True, timeout=300)
    out = p.stdout.decode("utf-8", "replace")
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")[-2000:]
    vals = _I.findall(out)
    assert vals, out[-2000:]
    tps = [float(v) for v in _TP.findall(out)]
    assert tps and max(tps) > 0, out[-2000:]
    return float(vals[-1]), 20.0 * math.log10(max(tps))


def make_sparse_file(path: str, size: int, writes: list[tuple[int, bytes]]) -> bool:
    """Create a sparse file of `size` bytes with the given (offset, bytes) written. Returns False (and removes the
    file) when the filesystem did not keep it sparse, so the caller can skip."""
    import os
    with open(path, "wb") as f:
        if os.name == "nt":
            import ctypes
            import msvcrt
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                            ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                            ctypes.c_void_p]
            ret = wintypes.DWORD()
            ok = k32.DeviceIoControl(msvcrt.get_osfhandle(f.fileno()), 0x000900C4, None, 0, None, 0,
                                     ctypes.byref(ret), None)  # FSCTL_SET_SPARSE
            if not ok:
                f.close()
                os.remove(path)
                return False
        for off, data in writes:
            f.seek(off)
            f.write(data)
        if max((off + len(d) for off, d in writes), default=0) < size:
            # extend by writing the last byte (truncate() may zero-fill on Windows and defeat sparseness)
            f.seek(size - 1)
            f.write(b"\x00")
    if _allocated(path) > 256 << 20:
        os.remove(path)
        return False
    return True


def _allocated(path: str) -> int:
    import os
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCompressedFileSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
        k32.GetCompressedFileSizeW.restype = wintypes.DWORD
        hi = wintypes.DWORD()
        lo = k32.GetCompressedFileSizeW(path, ctypes.byref(hi))
        return (hi.value << 32) + lo
    return os.stat(path).st_blocks * 512


def python_exe() -> str:
    return sys.executable
