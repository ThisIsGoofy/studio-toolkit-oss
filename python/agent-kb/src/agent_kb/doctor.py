"""`tig-kb doctor`: the fresh-session discovery test (spec section 3.3).

The agent command comes only from the command line. kb.json `search_command` and anything else in
the knowledge base is never run, and never placed in the temporary instruction file.

Response format and scoring (documented in the README):

- The prompt asks for a short answer and, on its own line, `SOURCE: <path>` for each note used
  (path relative to the knowledge base), or `SOURCE: none`.
- If the agent echoes the prompt, everything up to the end of the last full copy of the prompt is
  ignored, and so is any remaining line that equals a line of the prompt.
- `expect.note`: found only when a SOURCE line names exactly that note. Paths are compared after
  turning `\\` into `/`, dropping `./`, making an absolute path under the KB relative, and NFC.
  Letter case: a cited path that differs only by case counts when it names exactly one note of the
  KB case-insensitively (the same rule lint uses for links). Mentions outside SOURCE lines never
  count, so "I did not use a.md" is not a citation.
- `expect.contains`: found when the cleaned answer contains the text (case-insensitive). A question
  whose expected text already appears in the prompt it would be sent (template or question) is not
  run and is reported `ambiguous`: an echo would count as found.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import unicodedata
from typing import Any

from . import kb as kbmod
from . import runner
from ._contracts import input_error
from .install import find_block, kb_path_text, new_file_text
from .kb import load_config, safe_relpath

PROMPT_TEMPLATE = (
    "You are starting a fresh session in this folder. Its instruction file points to a knowledge base. "
    "Use that knowledge base to answer the question below. Answer briefly. Then, on a line of its own, "
    "write SOURCE: followed by the path of the note you used, relative to the knowledge base "
    "(one SOURCE line per note; write SOURCE: none if no note answered it).\n\n"
    "Question: {question}"
)
MAX_QUESTIONS = 10_000
MAX_QUESTIONS_BYTES = 8 * 1024 * 1024
INSTRUCTION_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def load_questions(path: str) -> list[dict[str, Any]]:
    if not os.path.exists(path):
        raise input_error("INPUT_NOT_FOUND", f"questions file not found: {path}")
    if not os.path.isfile(path):
        raise input_error("INPUT_NOT_A_FILE", f"questions file is not a regular file: {path}")
    if os.path.getsize(path) > MAX_QUESTIONS_BYTES:
        raise input_error("INPUT_UNSUPPORTED", f"questions file is larger than {MAX_QUESTIONS_BYTES} bytes")
    try:
        with open(path, "rb") as fh:
            obj = json.loads(fh.read().decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise input_error("INPUT_UNSUPPORTED", f"questions file is not valid UTF-8 JSON: {type(exc).__name__}")
    if not isinstance(obj, list) or len(obj) > MAX_QUESTIONS:
        raise input_error("INPUT_UNSUPPORTED", "questions file must be a JSON list of question objects")
    out = []
    ids: set[str] = set()
    for i, q in enumerate(obj):
        if not isinstance(q, dict) or set(q) - {"id", "question", "expect"}:
            raise input_error("INPUT_UNSUPPORTED", f"question {i}: must be an object with id, question, expect")
        qid, text, expect = q.get("id"), q.get("question"), q.get("expect")
        if not isinstance(qid, (str, int)) or isinstance(qid, bool) or str(qid) in ids:
            raise input_error("INPUT_UNSUPPORTED", f"question {i}: 'id' must be a unique string or integer")
        if not isinstance(text, str) or not text.strip():
            raise input_error("INPUT_UNSUPPORTED", f"question {i}: 'question' must be a non-empty string")
        if not isinstance(expect, dict) or len(expect) != 1 or not (
                isinstance(expect.get("note"), str) or isinstance(expect.get("contains"), str)):
            raise input_error("INPUT_UNSUPPORTED",
                              f"question {i}: 'expect' must be {{\"note\": \"path.md\"}} or {{\"contains\": \"text\"}}")
        if "note" in expect:
            rel = safe_relpath(expect["note"])
            if rel is None:
                raise input_error("INPUT_UNSUPPORTED", f"question {i}: expect.note must be a relative path")
            expect = {"note": rel}
        elif not expect["contains"].strip():
            raise input_error("INPUT_UNSUPPORTED", f"question {i}: expect.contains is empty")
        ids.add(str(qid))
        out.append({"id": qid, "question": text, "expect": expect})
    return out


def strip_echo(answer: str, prompt: str) -> str:
    """Drop an echoed prompt: text up to the last full copy, then lines equal to a prompt line."""
    a = answer.replace("\r\n", "\n")
    p = prompt.replace("\r\n", "\n")
    i = a.rfind(p) if p else -1
    if i >= 0:
        a = a[i + len(p):]
    prompt_lines = {ln.strip() for ln in p.split("\n") if ln.strip()}
    return "\n".join(ln for ln in a.split("\n") if ln.strip() not in prompt_lines)


_WRAP = "`'\"<>[]()* "
_DECOR = " \t>*_-`#"


def source_values(answer: str) -> list[str]:
    """The values of `SOURCE:` lines (case-insensitive label, optional Markdown decoration)."""
    out: list[str] = []
    for line in answer.split("\n"):
        s = line.strip().lstrip(_DECOR)
        if s[:7].casefold() != "source:":
            continue
        val = s[7:].strip().strip("*_ ").strip()
        if val:
            out.append(val)
    return out


def _clean_item(item: str) -> str:
    v = item.strip().strip(_WRAP).rstrip(".,;:").strip(_WRAP)
    return v


def _normalise_cited(path: str, kb_abs: str) -> str | None:
    p = path.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    if os.path.isabs(p) or re.match(r"^[A-Za-z]:/", p):
        base = os.path.normcase(kb_abs.replace("\\", "/")).replace("\\", "/").rstrip("/") + "/"
        cand = os.path.normcase(os.path.abspath(p)).replace("\\", "/")
        if not cand.startswith(base):
            return None
        p = os.path.abspath(p).replace("\\", "/")[len(base):]
    rel = safe_relpath(p)
    return None if rel is None else unicodedata.normalize("NFC", rel)


def cited_notes(answer: str, kb: "kbmod.Kb", kb_abs: str) -> list[str]:
    """KB note paths named by SOURCE lines, resolved like lint resolves links."""
    out: list[str] = []
    for val in source_values(answer):
        if _clean_item(val).casefold() in ("none", "n/a", "-", ""):
            continue
        whole = _normalise_cited(_clean_item(val), kb_abs)
        if whole is not None and kb.resolve(whole)[0] is not None:
            items = [whole]
        else:
            parts = [p for p in re.split(r"[,;]", val) if _clean_item(p)]
            items = [_normalise_cited(_clean_item(p), kb_abs) for p in parts] if len(parts) > 1 else [whole]
        for rel in items:
            if rel is None:
                continue
            hit, _exact = kb.resolve(rel)
            note = hit if hit is not None else rel
            if note not in out:
                out.append(note)
    return out


def is_ambiguous(expect: dict[str, str], prompt: str) -> bool:
    return "contains" in expect and expect["contains"].casefold() in prompt.casefold()


def score(expect: dict[str, str], answer: str, prompt: str, kb: "kbmod.Kb", kb_abs: str) -> tuple[bool, list[str]]:
    cleaned = strip_echo(answer, prompt)
    cited = cited_notes(cleaned, kb, kb_abs)
    if "note" in expect:
        want, _ = kb.resolve(expect["note"])
        return (want or expect["note"]) in cited, cited
    return expect["contains"].casefold() in cleaned.casefold(), cited


def prepare_workspace(kb_dir: str, instructions: str | None, name: str, marker: str) -> tuple[str, str, list[str]]:
    """A fresh temporary folder holding only the instruction file. Returns (dir, file, notes)."""
    notes: list[str] = []
    if instructions is None:
        cfg = load_config(kb_dir)
    tmp = tempfile.mkdtemp(prefix="tig-kb-doctor-")
    target = os.path.join(tmp, name)
    try:
        if instructions is not None:
            with open(instructions, "rb") as fh:
                data = fh.read()
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                raise input_error("INPUT_UNSUPPORTED", f"--instructions file is not UTF-8: {instructions}")
            if find_block(text, marker) is None:
                notes.append(f"the --instructions file has no tig-kb block with marker '{marker}'")
        else:
            kbp = kb_path_text(kb_dir, target, absolute=True)
            data = new_file_text(marker, kbp, cfg).encode("utf-8")
        with open(target, "wb") as fh:
            fh.write(data)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return tmp, target, notes


def _argv_for(template_argv: list[str], prompt: str, cwd: str, prompt_file: str) -> list[str]:
    return runner.fill(template_argv, {"prompt": prompt, "cwd": cwd, "prompt_file": prompt_file})


def run_doctor(kb_dir: str, agent_cmd: str, questions: list[dict[str, Any]], *, timeout: float,
               dry_run: bool, instructions: str | None, instruction_name: str, marker: str,
               keep: bool, allow_batch_shim: bool = False) -> dict[str, Any]:
    template_argv = runner.split_template(agent_cmd)
    if not INSTRUCTION_NAME_RE.match(instruction_name) or instruction_name in (".", ".."):
        raise input_error("ARGUMENT_INVALID", "--instructions-name must be a plain file name")
    via = ("argv" if runner.uses(template_argv, "prompt") else
           "file" if runner.uses(template_argv, "prompt_file") else "stdin")
    prompts = {str(q["id"]): PROMPT_TEMPLATE.format(question=q["question"]) for q in questions}
    ambiguous = {str(q["id"]) for q in questions if is_ambiguous(q["expect"], prompts[str(q["id"])])}
    # Batch-file check (Windows) on the argv each question would really get, before anything runs.
    stand_in = os.path.join(tempfile.gettempdir(), "tig-kb-doctor-x")
    for q in questions:
        if str(q["id"]) not in ambiguous:
            runner.check_batch(_argv_for(template_argv, prompts[str(q["id"])], stand_in,
                                         os.path.join(stand_in + "-prompt", "prompt.txt")),
                               allow_batch_shim=allow_batch_shim, what="--agent-cmd")
    rows: list[dict[str, Any]] = []
    if dry_run:
        for q in questions:
            qid = str(q["id"])
            rows.append({"id": q["id"], "outcome": "ambiguous" if qid in ambiguous else "not_run",
                         "argv": _argv_for(template_argv, prompts[qid], "<temporary folder>", "<prompt file>"),
                         "prompt_via": via})
        return {"dry_run": True, "template_argv": template_argv, "questions": rows,
                "summary": _summary(rows), "notes": []}
    kb = kbmod.load(kb_dir)
    kb_abs = os.path.abspath(kb_dir)
    notes: list[str] = []
    for q in questions:
        if "note" in q["expect"] and kb.resolve(q["expect"]["note"])[0] is None:
            notes.append(f"question {q['id']}: expected note {q['expect']['note']} is not in the knowledge base")
    tmp, target, ws_notes = prepare_workspace(kb_dir, instructions, instruction_name, marker)
    notes = ws_notes + notes
    prompt_dir = tempfile.mkdtemp(prefix="tig-kb-prompt-") if via == "file" else None
    prompt_file = os.path.join(prompt_dir, "prompt.txt") if prompt_dir else ""
    try:
        for q in questions:
            qid = str(q["id"])
            prompt = prompts[qid]
            row: dict[str, Any] = {"id": q["id"], "expect": q["expect"]}
            if qid in ambiguous:
                row.update(outcome="ambiguous", argv=None,
                           reason="the expected text already appears in the prompt, so an echo would score; not run")
                rows.append(row)
                continue
            if prompt_dir:
                with open(prompt_file, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(prompt)
            argv = _argv_for(template_argv, prompt, tmp, prompt_file)
            r = runner.run(argv, cwd=tmp, timeout=timeout, stdin_text=prompt if via == "stdin" else None)
            row.update(argv=argv, exit_code=r.exit_code, duration_s=r.duration_s, tree_kill=r.tree_kill)
            if r.start_error is not None:
                row.update(outcome="error", reason=f"could not start: {r.start_error}")
            elif r.timed_out:
                row.update(outcome="error", reason=f"timed out after {timeout} s; process tree killed ({r.tree_kill})")
            elif r.exit_code != 0:
                row.update(outcome="error", reason=f"exit code {r.exit_code}")
            else:
                ok, cited = score(q["expect"], r.stdout, prompt, kb, kb_abs)
                row.update(outcome="found" if ok else "missed", cited=cited)
            row["answer_excerpt"] = r.stdout[-4000:]
            if r.stdout_truncated:
                row["answer_truncated"] = True
            rows.append(row)
    finally:
        if not keep:
            shutil.rmtree(tmp, ignore_errors=True)
        if prompt_dir:
            shutil.rmtree(prompt_dir, ignore_errors=True)
    return {"dry_run": False, "template_argv": template_argv, "workspace_kept": tmp if keep else None,
            "instruction_file": os.path.basename(target), "prompt_via": via, "questions": rows,
            "summary": _summary(rows), "notes": notes}


def _summary(rows: list[dict[str, Any]]) -> dict[str, int]:
    out = {"total": len(rows)}
    for k in ("found", "missed", "error", "ambiguous", "not_run"):
        out[k] = sum(1 for r in rows if r["outcome"] == k)
    return out
