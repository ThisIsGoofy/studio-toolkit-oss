"""CLI contract: --help without numpy, JSON envelope, exit codes, errors."""
import json
import subprocess
import sys
from pathlib import Path

from synth import Spec, as_log, encode_chunks, make_dump

ANALYZER = Path(__file__).resolve().parent.parent


def run(*args):
    p = subprocess.run([sys.executable, "-m", "tweentrace_analyzer", *args], cwd=ANALYZER, capture_output=True)
    return p.returncode, p.stdout.decode("utf-8"), p.stderr.decode("utf-8")


def write_log(path, *dumps):
    lines = []
    for d in dumps:
        lines += encode_chunks(d)
    path.write_text(as_log(lines), encoding="utf-8")
    return path


def test_help_without_numpy():
    code = "import sys; sys.modules['numpy'] = None; sys.argv=['x','--help']\nfrom tweentrace_analyzer.cli import main\ntry:\n    main()\nexcept SystemExit as e:\n    sys.exit(e.code)"
    p = subprocess.run([sys.executable, "-c", code], cwd=ANALYZER, capture_output=True)
    assert p.returncode == 0, p.stderr
    assert b"analyze" in p.stdout


def test_envelope_and_non_ascii_path(tmp_path):
    d = tmp_path / "ログ données"
    d.mkdir()
    dump, _ = make_dump(Spec())
    p = write_log(d / "output é.txt", dump)
    code, out, err = run("analyze", str(p), "--json")
    assert code == 0, err
    env = json.loads(out)
    assert env["schema"] == "tig.tweentrace-result/v0"
    assert env["status"] == "ok"
    assert env["input"]["path"] == str(p)
    assert len(env["input"]["sha256"]) == 64
    assert env["result"]["runs"] == 1
    assert out.count("\n") == 1  # exactly one JSON object


def test_human_output(tmp_path):
    dump, _ = make_dump(Spec())
    p = write_log(tmp_path / "o.txt", dump)
    code, out, _ = run("analyze", str(p))
    assert code == 0
    assert "durations.linear_0.50" in out


def test_missing_chunk_exit_2(tmp_path):
    dump, _ = make_dump(Spec())
    lines = encode_chunks(dump)
    del lines[0]
    p = tmp_path / "o.txt"
    p.write_text("\n".join(lines), encoding="utf-8")
    code, out, _ = run("analyze", str(p), "--json")
    assert code == 2
    e = json.loads(out)
    assert e["schema"] == "tig.error/v0" and e["details"]["reason"] == "MISSING_CHUNKS"


def test_mixed_classes_exit_2_and_filter(tmp_path):
    a, _ = make_dump(Spec(run="r1"))
    b, _ = make_dump(Spec(run="r2", device_class="emulator"))
    p = write_log(tmp_path / "o.txt", a, b)
    code, out, _ = run("analyze", str(p), "--json")
    assert code == 2 and json.loads(out)["details"]["reason"] == "MIXED_DEVICE_CLASSES"
    code, out, _ = run("analyze", str(p), "--json", "--device-class", "emulator")
    assert code == 0 and json.loads(out)["result"]["device_class"] == "emulator"


def test_overflow_is_partial_exit_3(tmp_path):
    dump, _ = make_dump(Spec(max_rows=50))
    p = write_log(tmp_path / "o.txt", dump)
    code, out, _ = run("analyze", str(p), "--json")
    assert code == 3
    assert json.loads(out)["status"] == "partial"


def test_empty_and_input_errors(tmp_path):
    p = tmp_path / "empty.txt"
    p.write_text("nothing here\n", encoding="utf-8")
    code, out, _ = run("analyze", str(p), "--json")
    assert code == 0 and json.loads(out)["status"] == "empty"
    code, out, _ = run("analyze", str(tmp_path / "nope.txt"), "--json")
    assert code == 2 and json.loads(out)["code"] == "INPUT_NOT_FOUND"
    code, out, _ = run("analyze", str(tmp_path), "--json")
    assert code == 2 and json.loads(out)["code"] == "INPUT_NOT_A_FILE"
    code, out, _ = run("analyze", "--json")
    assert code == 2 and json.loads(out)["code"] == "ARGUMENT_INVALID"


def test_contradicted_physical_label_exit_2(tmp_path):
    d, _ = make_dump(Spec(device_class="physical"))  # synthetic meta says is_studio = true
    p = write_log(tmp_path / "o.txt", d)
    code, out, _ = run("analyze", str(p), "--json")
    e = json.loads(out)
    assert code == 2 and e["schema"] == "tig.error/v0"
    assert e["details"]["reason"] == "DEVICE_LABEL_CONTRADICTED"
    assert "result" not in e  # no physical results at all
