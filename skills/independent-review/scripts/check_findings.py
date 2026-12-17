"""Validate a reviewer's findings against its packet, and state what kind of review it was.

Rules:
- `packet_sha256` must equal the hash of the packet's packet.json (the review is of THIS change);
- every finding needs id, title, severity (high/medium/low), where, and repro {command or steps,
  expected, actual};
- provider identity goes through the alias table in providers.py ("Claude Code" = anthropic,
  "gpt" = openai ...). The reviewer's provider is the one the operator records with
  --reviewer-provider (who the packet was sent to), not the reviewer's word alone; a self-report
  in findings.json that names another provider is an error;
- review kind: `cross-provider` when the canonical providers differ (a person reviewing a
  model's work counts); `same-provider` for the same provider whatever the model, prompt or
  session; `self-review` for the same model too; `human-peer` when both are people; `unknown`
  when either provider is not in the table. `--claim-cross-provider` fails (exit 2) unless the
  kind is `cross-provider`;
- `confirmed` is checked, not trusted. It stays confirmed only with a receipt (tig-evidence
  run-receipt) whose path is relative, has no `..` and lies inside the packet folder, whose
  argv equals the finding's repro command (split like a POSIX shell), and which shows the
  failure: exit code not 0, or, for a finding that gives `repro.expected_stdout_sha256`, a
  different stdout hash. Anything else is reported as `unconfirmed`, never confirmed;
- `rejected` needs a `note` saying why;
- every repro command is listed for the operator. Security fix F3: this is an ALLOWLIST. Only
  these narrow forms are `plain`:
      python -m pytest [-q|-v|-x|-s|-rA|--tb=<style>] <test id>...   (also python3, py, or bare pytest)
      python <repo-relative script>.py [simple args]                 (also python3, py)
  where a test id is a repo-relative `path/to/test_x.py[::name[::name]]` (no `..`, no drive, not
  absolute) and a simple arg is letters, digits and `_ . , : = @ % + / -` only (and no path that
  leaves the repository). Everything else is REQUIRES_REVIEW, naming why when it can: interpreter
  `-c`/`-e`/`-m <other>`/other interpreter options, PowerShell `-EncodedCommand`/`-Command`,
  package managers (pip, npm, ...), `git clean/reset/checkout/push` and any other git command,
  pytest `-p` and any pytest option not listed, shell metacharacters, network tools, deletions,
  paths outside the repository. Nothing here runs a command.

Exit codes: 0 valid, no confirmed high-severity defect; 7 valid, at least one confirmed high
defect (do not merge); 2 invalid findings, wrong packet, a provider mismatch, or a false
cross-provider claim.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shlex
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
from providers import canonical, table_text  # noqa: E402

SEVERITIES = ("high", "medium", "low")
STATUSES = ("confirmed", "unreproduced", "rejected")
RISKS = [
    ("shell metacharacter", re.compile(r"[;|&`<>\n]|\$\(")),
    ("network tool", re.compile(r"(?i)(?<![\w-])(curl|wget|invoke-webrequest|iwr|invoke-restmethod|irm|nc|ncat|"
                                r"ssh|scp|sftp|ftp|telnet|rsync)(?![\w-])")),
    ("deletion", re.compile(r"(?i)(?<![\w-])(rm|rmdir|del|erase|rd|remove-item|shred|unlink)(?![\w-])")),
    ("git push", re.compile(r"(?i)\bgit\b.*\bpush\b")),
]


def review_kind(author: dict, reviewer_provider: str | None, reviewer_model: str | None) -> str:
    ap, rp = canonical(author.get("provider")), canonical(reviewer_provider)
    if ap is None or rp is None:
        return "unknown"
    if ap == "human" and rp == "human":
        return "human-peer"
    if ap != rp:
        return "cross-provider"
    am, rm = str(author.get("model") or "").strip().lower(), str(reviewer_model or "").strip().lower()
    return "self-review" if am and am == rm else "same-provider"


PYTHONS = {"python", "python3", "py"}
PYTEST_FLAGS = {"-q", "-v", "-x", "-s", "-rA", "--tb=short", "--tb=long", "--tb=line", "--tb=no", "--tb=native"}
TEST_ID = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*\.py(::[A-Za-z0-9_\[\]-]+){0,2}$")
SCRIPT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*\.py$")
SIMPLE_ARG = re.compile(r"^[A-Za-z0-9_.,:=@%+/-]+$")
# Named reasons for forms that are never allowlisted (the operator sees why).
DANGER = [
    ("interpreter -c/-e (inline code)", re.compile(r"(?i)^(python[\d.]*|py|pypy[\d.]*|node|deno|bun|ruby|perl|php|lua|luau|lune)$"),
     lambda toks: any(t in ("-c", "-e", "--eval", "-p", "--print", "-r", "-E") or re.match(r"^-[A-Za-z]*c", t) for t in toks[1:3])),
    ("PowerShell -EncodedCommand/-Command", re.compile(r"(?i)^(powershell|pwsh)(\.exe)?$"),
     lambda toks: any(re.match(r"(?i)^[-/](e|ec|en|enc|encodedcommand|c|command|f|file)$", t) for t in toks[1:])),
    ("package manager", re.compile(r"(?i)^(pip\d*|pipx|uv|poetry|conda|mamba|npm|npx|pnpm|yarn|gem|cargo|choco|winget|"
                                   r"scoop|brew|apt|apt-get|dnf|yum|go|dotnet|rokit|aftman|foreman)(\.exe)?$"),
     lambda toks: True),
    ("git command (clean/reset/checkout/push and the rest)", re.compile(r"(?i)^git(\.exe)?$"), lambda toks: True),
    ("pytest -p (plugin load)", re.compile(r".*"),
     lambda toks: "pytest" in toks and any(t == "-p" or (t.startswith("-p") and not t.startswith("--")) for t in toks)),
]


def _path_problem(t: str) -> str | None:
    for piece in re.split(r"[=,:](?=[/\\~.])", t):
        if piece.startswith(("~", "/", "\\")) or re.match(r"^[A-Za-z]:[\\/]", piece) \
                or ".." in re.split(r"[\\/]", piece):
            return f"path outside the repository: {piece[:40]}"
    return None


def allowlisted(toks: list[str]) -> bool:
    """True only for the narrow forms listed in the module docstring."""
    if not toks:
        return False
    head = toks[0].lower()
    if head in PYTHONS and len(toks) >= 3 and toks[1] == "-m" and toks[2] == "pytest":
        rest = toks[3:]
    elif head == "pytest":
        rest = toks[1:]
    elif head in PYTHONS and len(toks) >= 2 and SCRIPT.match(toks[1]):
        if _path_problem(toks[1]):
            return False
        return all(SIMPLE_ARG.match(t) and not _path_problem(t) for t in toks[2:])
    else:
        return False
    ids = [t for t in rest if not t.startswith("-")]
    flags = [t for t in rest if t.startswith("-")]
    return bool(ids) and all(f in PYTEST_FLAGS for f in flags) \
        and all(TEST_ID.match(t) and not _path_problem(t.split("::")[0]) for t in ids)


def risks(command: str) -> list[str]:
    """Why a repro command needs the owner's review; [] only for an allowlisted form."""
    out = [name for name, pat in RISKS if pat.search(command)]
    try:
        toks = shlex.split(command)
    except ValueError:
        return out + ["unparseable quoting"]
    for t in toks:
        why = _path_problem(t)
        if why:
            out.append(why)
            break
    if toks:
        exe = re.split(r"[\\/]", toks[0])[-1]
        for name, head, cond in DANGER:
            if head.match(exe) and cond(toks):
                out.append(name)
    if not out and not allowlisted(toks):
        out.append("not an allowlisted form (python -m pytest <test id>, python <repo script>.py <simple args>)")
    elif out and not allowlisted(toks) and not any(o.startswith("not an allowlisted") for o in out):
        out.append("not an allowlisted form")
    return out


def receipt_problem(rc: object, packet_dir: Path, finding: dict) -> str | None:
    """None when the receipt confirms the finding, else why it does not."""
    if not isinstance(rc, str) or not rc.strip():
        return "no receipt"
    if PurePosixPath(rc).is_absolute() or PureWindowsPath(rc).is_absolute() or PureWindowsPath(rc).drive \
            or rc.startswith(("/", "\\", "~")):
        return f"receipt path {rc!r} is absolute"
    if ".." in re.split(r"[\\/]", rc):
        return f"receipt path {rc!r} contains '..'"
    p = (packet_dir / rc).resolve()
    if packet_dir.resolve() not in p.parents:
        return f"receipt path {rc!r} is outside the packet folder"
    try:
        d = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return f"receipt {rc!r} is missing or not JSON"
    d = d.get("receipt", d) if isinstance(d, dict) else d
    if not (isinstance(d, dict) and isinstance(d.get("argv"), list) and isinstance(d.get("exit_code"), int)
            and isinstance(d.get("stdout_sha256"), str)):
        return f"{rc!r} is not a run-receipt"
    command = str((finding.get("repro") or {}).get("command") or "")
    try:
        want = shlex.split(command)
    except ValueError:
        return "the repro command cannot be split"
    if not want:
        return "the finding has no repro command (steps alone cannot be re-run under a receipt)"
    if d["argv"] != want:
        return f"receipt argv {d['argv']} is not the repro command {want}"
    expected = (finding.get("repro") or {}).get("expected_stdout_sha256")
    if d["exit_code"] != 0:
        return None
    if isinstance(expected, str) and expected and expected != d["stdout_sha256"]:
        return None
    return "the re-run exited 0" + (" with the expected output" if expected else
                                    " and the finding gives no expected_stdout_sha256 to compare")


def check(findings_path: Path, packet_dir: Path, reviewer_provider: str,
          reviewer_model: str | None = None) -> tuple[list[str], dict]:
    errors: list[str] = []
    try:
        doc = json.loads(findings_path.read_text(encoding="utf-8-sig"))
        packet = json.loads((packet_dir / "packet.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return [f"unreadable: {exc}"], {}
    if not isinstance(doc, dict) or doc.get("schema") != "skills.review-findings/v0":
        return ["not a skills.review-findings/v0 file"], {}
    want = hashlib.sha256((packet_dir / "packet.json").read_bytes()).hexdigest()
    if doc.get("packet_sha256") != want:
        errors.append("packet_sha256 does not match packet.json: these findings are for another packet")
    reviewer = doc.get("reviewer") if isinstance(doc.get("reviewer"), dict) else {}
    if reviewer.get("context") != "packet-only":
        errors.append("reviewer.context must be 'packet-only' (the reviewer saw only the spec and the diff)")
    said = str(reviewer.get("provider") or "").strip()
    if said and said != "<provider>" and canonical(said) != canonical(reviewer_provider):
        errors.append(f"the reviewer says provider {said!r} ({canonical(said) or 'not in the table'}), "
                      f"the operator recorded {reviewer_provider!r} ({canonical(reviewer_provider) or 'not in the table'})")
    model = reviewer_model or reviewer.get("model")
    kind = review_kind(packet.get("author") or {}, reviewer_provider, None if model == "<model>" else model)
    counts = {s: 0 for s in (*STATUSES, "unconfirmed")}
    blocking, downgraded, repro_list = [], [], []
    items = doc.get("findings")
    if not isinstance(items, list):
        errors.append("findings must be a list")
        items = []
    seen = set()
    for i, f in enumerate(items):
        tag = f"finding {f.get('id', i) if isinstance(f, dict) else i}"
        if not isinstance(f, dict):
            errors.append(f"{tag}: not an object")
            continue
        if not f.get("id") or f["id"] in seen:
            errors.append(f"{tag}: missing or duplicate id")
        seen.add(f.get("id"))
        for k in ("title", "where"):
            if not str(f.get(k) or "").strip():
                errors.append(f"{tag}: '{k}' is empty")
        if f.get("severity") not in SEVERITIES:
            errors.append(f"{tag}: severity must be one of {SEVERITIES}")
        repro = f.get("repro") if isinstance(f.get("repro"), dict) else {}
        command = str(repro.get("command") or "").strip()
        if not ((command or str(repro.get("steps") or "").strip())
                and str(repro.get("expected") or "").strip() and str(repro.get("actual") or "").strip()):
            errors.append(f"{tag}: repro needs a command or steps, expected and actual")
        if command:
            r = risks(command)
            repro_list.append({"id": f.get("id"), "command": command,
                               "requires_review": r, "verdict": "REQUIRES_REVIEW" if r else "plain"})
        st = f.get("status")
        if st not in STATUSES:
            errors.append(f"{tag}: status must be one of {STATUSES}")
            continue
        if st == "confirmed":
            why = receipt_problem(f.get("receipt"), packet_dir, f)
            if why:
                st = "unconfirmed"
                downgraded.append({"id": f.get("id"), "reason": why})
            elif f.get("severity") == "high":
                blocking.append(f["id"])
        counts[st] += 1
        if st == "rejected" and not str(f.get("note") or "").strip():
            errors.append(f"{tag}: rejected without a note saying why")
    return errors, {"review_kind": kind, "counts": counts, "blocking": blocking, "unconfirmed": downgraded,
                    "repro_commands": repro_list, "author": packet.get("author"),
                    "reviewer": {"provider_recorded": reviewer_provider, "provider_canonical": canonical(reviewer_provider),
                                 "provider_self_reported": said or None, "model": model}}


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
    ap = argparse.ArgumentParser(description="Validate review findings against their packet.")
    ap.add_argument("findings", help="the reviewer's findings JSON")
    ap.add_argument("--packet", required=True, help="the packet folder made by review_packet.py")
    ap.add_argument("--reviewer-provider", required=True,
                    help="who YOU sent the packet to (e.g. openai, google, human); aliases: " + table_text())
    ap.add_argument("--reviewer-model", help="the reviewer's model, if you know it (else the self-report)")
    ap.add_argument("--claim-cross-provider", action="store_true",
                    help="fail unless the canonical providers differ")
    ap.add_argument("--json", action="store_true", help="print one JSON object")
    a = ap.parse_args(argv)
    bad = _network_arg(a)
    if bad:
        print(f"error: {bad[0]}: network paths are not accepted (offline tool; copy the file to a local folder): {bad[1]}", file=sys.stderr)
        return 2
    errors, info = check(Path(a.findings), Path(a.packet), a.reviewer_provider, a.reviewer_model)
    if a.claim_cross_provider and info.get("review_kind") != "cross-provider":
        errors.append(f"claimed cross-provider, but this is a {info.get('review_kind')} review: "
                      "a same-provider review is not a cross-provider review, and an unknown provider is never one")
    code = 2 if errors else (7 if info.get("blocking") else 0)
    out = {"valid": not errors, "errors": errors, **info, "exit_code": code}
    if a.json:
        print(json.dumps(out))
    else:
        print(f"review kind: {info.get('review_kind')}; findings {info.get('counts')}; "
              f"blocking: {info.get('blocking') or 'none'}")
        for r in info.get("repro_commands") or []:
            flags = ": " + "; ".join(r["requires_review"]) if r["requires_review"] else ""
            print(f"  repro {r['id']} [{r['verdict']}{flags}]: {r['command']}")
        for d in info.get("unconfirmed") or []:
            print(f"  {d['id']} is unconfirmed: {d['reason']}")
        for e in errors:
            print("  error: " + e)
    return code


if __name__ == "__main__":
    sys.exit(main())
