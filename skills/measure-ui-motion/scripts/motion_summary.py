"""Summarise a `tig-motion conform --json` result as numbers, and check the label it may carry.

It never judges feel ("smooth", "snappy"): it prints the measured errors, the frame resolution
they are quantised to, the recorded device class and the tool's own verdict, unchanged.

Label guard: the recording itself (--dump, the same file conform read; its SHA-256 must match the
result's `dump_input`) must support the claimed --source and --label:
  studio   -> dump tool "tweentrace", meta.is_studio true,  device_class desktop-studio, label PLAYED
  emulator -> dump tool "tweentrace", meta.is_studio true,  device_class emulator,       label EMULATOR
  device   -> dump tool "tweentrace", meta.is_studio false, device_class physical,       label PLAYED
  offline  -> anything (synthetic, Lune, replayed);                                      label SIMULATED
A dump marked `meta.offline: true`, or written by another tool, is offline. Residual risk: a dump
or log can be edited or forged; this guard catches mislabelling, not deliberate forgery.

Exit codes: 0 summary printed, label consistent; 2 unreadable or mismatched input; 7 the label or
source contradicts the recording, or --require-pass and the verdict is not PASS.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zlib
from pathlib import Path

SOURCES = {"studio": ("desktop-studio", True, "PLAYED"), "emulator": ("emulator", True, "EMULATOR"),
           "device": ("physical", False, "PLAYED")}


def decode_text(raw: bytes) -> str:
    # A Windows PowerShell 5.1 `>` redirect writes UTF-16 with a BOM; read it, but say so.
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        print("warning: input is UTF-16 (PowerShell redirect?); run the steps in bash", file=sys.stderr)
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig")


def read_dumps(raw: bytes) -> dict[str, dict]:
    """run -> dump, from a dump JSON file or Output text with TTRACE chunk lines."""
    text = decode_text(raw)
    if text.lstrip().startswith("{"):
        d = json.loads(text)
        return {str(d.get("run")): d}
    chunks: dict[str, dict[int, str]] = {}
    ends: dict[str, tuple[int, str, int, int]] = {}
    for ln in text.split("\n"):
        m = re.search(r"(?:^|\s)TTRACE\|([^|]+)\|(\d+)/(\d+)\|([^|]*)\|", ln)
        if not m:
            continue
        run, seq, total, payload = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4)
        if seq == total:
            e = re.fullmatch(r"END:crc32=([0-9a-f]{8}):bytes=(\d+):chunks=(\d+)", payload)
            if not e:
                raise ValueError(f"run {run}: bad trailer")
            ends[run] = (total, e.group(1), int(e.group(2)), int(e.group(3)))
        elif seq in chunks.setdefault(run, {}):
            raise ValueError(f"run {run}: duplicate chunk {seq}")
        else:
            chunks[run][seq] = payload
    out = {}
    for run, (total, crc, nbytes, n) in ends.items():
        parts = chunks.get(run, {})
        if sorted(parts) != list(range(1, total)) or n != total - 1:
            raise ValueError(f"run {run}: missing chunks")
        data = "".join(parts[i] for i in range(1, total)).encode("utf-8")
        if len(data) != nbytes or f"{zlib.crc32(data) & 0xFFFFFFFF:08x}" != crc:
            raise ValueError(f"run {run}: corrupted (crc or length)")
        out[run] = json.loads(data)
    if not out:
        raise ValueError("no complete TTRACE run found")
    return out


def ms(v: object) -> float | None:
    return None if not isinstance(v, (int, float)) or isinstance(v, bool) else float(v) * 1000.0


def summarise(doc: dict) -> dict:
    if not isinstance(doc, dict) or doc.get("schema") != "tig.motion-result/v0" or doc.get("command") != "conform":
        raise ValueError("not a tig.motion-result/v0 conform result")
    r = doc.get("result")
    if not isinstance(r, dict):
        raise ValueError("result missing")
    dc = r.get("device_class")
    if not isinstance(dc, str) or not dc:
        raise ValueError("no recorded device_class: numbers without a device class are not reported")
    steps = []
    for s in r.get("steps") or []:
        if s.get("verdict") == "NOT_JUDGED":
            steps.append({"index": s.get("index"), "property": s.get("property"), "verdict": "NOT_JUDGED",
                          "reason": s.get("reason")})
            continue
        steps.append({
            "index": s.get("index"), "property": s.get("property"), "target": s.get("target"),
            "start_error_ms": ms(s.get("start_error")), "end_error_ms": ms(s.get("end_error")),
            "value_errors_aligned": s.get("value_errors_aligned"),
            "t_resolution_ms": ms(s.get("t_resolution")), "frames_scored": s.get("frames_scored"),
            "stall_frames": s.get("stall_frames"),
            "failed_checks": [c.get("name") for c in s.get("checks") or [] if c.get("verdict") != "PASS"],
            "verdict": s.get("verdict"),
        })
    return {"motion": r.get("motion"), "device_class": dc, "run": r.get("run"), "verdict": r.get("verdict"),
            "reason": r.get("reason"), "status": doc.get("status"), "median_dt_ms": ms(r.get("median_dt")),
            "tolerance": r.get("tolerance"), "warnings": [w.get("code") for w in doc.get("warnings") or []],
            "dump_sha256": (r.get("dump_input") or {}).get("sha256"), "steps": steps}


def label_problems(summary: dict, dump: dict, source: str, label: str) -> list[str]:
    meta = dump.get("meta") if isinstance(dump.get("meta"), dict) else {}
    offline = meta.get("offline") is True or dump.get("tool") != "tweentrace"
    probs = []
    if source == "offline":
        if label != "SIMULATED":
            probs.append(f"an offline recording is SIMULATED, not {label}")
        return probs
    want_dc, want_studio, want_label = SOURCES[source]
    if offline:
        probs.append(f"the dump is offline (tool {dump.get('tool')!r}, meta.offline {meta.get('offline')!r}): "
                     f"it cannot back source {source}")
    if summary["device_class"] != want_dc or meta.get("device_class") != want_dc:
        probs.append(f"source {source} needs device_class {want_dc}, the recording says {summary['device_class']}")
    if meta.get("is_studio") is not want_studio:
        probs.append(f"source {source} needs meta.is_studio {want_studio}, the recording says {meta.get('is_studio')!r}")
    if label not in (want_label, "SIMULATED"):
        probs.append(f"source {source} supports label {want_label}, not {label}")
    return probs


def fmt(v: float | None) -> str:
    return "n/a" if v is None else f"{v:.1f}"


def _network_arg(ns):
    """Network audit (docs/security/network-audit.md): a `\\\\host\\share`, `//host/share`, `\\\\?\\UNC` path or
    a mapped network drive is refused before any filesystem call; on Windows touching it makes the OS
    contact the host (SMB, then WebDAV) and can send the user's credentials hash. Pure string work."""
    if sys.platform != "win32":
        return None
    import ctypes
    for k, v in sorted(vars(ns).items()):
        for x in (v if isinstance(v, (list, tuple)) else [v]):
            s = x.replace("/", "\\") if isinstance(x, str) else ""
            if s.startswith("\\\\") or s.upper().startswith("\\??\\") or (
                    len(s) >= 2 and s[1] == ":" and s[0].isalpha()
                    and ctypes.windll.kernel32.GetDriveTypeW(s[0] + ":\\") == 4):  # DRIVE_REMOTE
                return k, x
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Summarise a tig-motion conform JSON result (numbers only).")
    ap.add_argument("conform_json", help="file holding the stdout of `tig-motion conform ... --json`")
    ap.add_argument("--dump", required=True, help="the recording conform read (dump JSON or Output text)")
    ap.add_argument("--source", required=True, choices=["studio", "emulator", "device", "offline"],
                    help="where the recording was made")
    ap.add_argument("--label", required=True, choices=["PLAYED", "EMULATOR", "SIMULATED"],
                    help="the evidence label you intend to record")
    ap.add_argument("--json", action="store_true", help="print the summary as one JSON object")
    ap.add_argument("--require-pass", action="store_true", help="exit 7 when the verdict is not PASS")
    a = ap.parse_args(argv)
    bad = _network_arg(a)
    if bad:
        print(f"error: {bad[0]}: network paths are not accepted (offline tool; copy the file to a local folder): {bad[1]}", file=sys.stderr)
        return 2
    try:
        s = summarise(json.loads(decode_text(Path(a.conform_json).read_bytes())))
        raw = Path(a.dump).read_bytes()
        if s["dump_sha256"] and hashlib.sha256(raw).hexdigest() != s["dump_sha256"]:
            raise ValueError("--dump is not the file this conform result read (sha256 differs)")
        dump = read_dumps(raw).get(str(s["run"]))
        if dump is None:
            raise ValueError(f"run {s['run']!r} not found in --dump")
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    s["source"], s["label"] = a.source, a.label
    s["label_problems"] = label_problems(s, dump, a.source, a.label)
    if a.json:
        print(json.dumps(s))
    else:
        print(f"motion {s['motion']}  device_class {s['device_class']}  run {s['run']}  "
              f"verdict {s['verdict']}  (median frame {fmt(s['median_dt_ms'])} ms)  source {a.source}")
        for st in s["steps"]:
            if st["verdict"] == "NOT_JUDGED":
                print(f"  step {st['index']} {st['property']}: NOT_JUDGED ({st['reason']})")
                continue
            print(f"  step {st['index']} {st['property']}: start {fmt(st['start_error_ms'])} ms, "
                  f"end {fmt(st['end_error_ms'])} ms, resolution {fmt(st['t_resolution_ms'])} ms, "
                  f"frames {st['frames_scored']}, verdict {st['verdict']}"
                  + (f", failed {','.join(st['failed_checks'])}" if st["failed_checks"] else ""))
        if s["warnings"]:
            print("  warnings: " + ", ".join(str(w) for w in s["warnings"]))
        for p in s["label_problems"]:
            print("  label refused: " + p)
    if s["label_problems"]:
        return 7
    if a.require_pass and s["verdict"] != "PASS":
        return 7
    return 0


if __name__ == "__main__":
    sys.exit(main())
