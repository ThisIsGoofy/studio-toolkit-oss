"""Regression (Directive 005 fail-closed audit): check_provenance used to skip files outside a fixed folder list,
so a file in a new folder (or at the top level) passed with no provenance row. Every tracked file now needs one."""
import pathlib, shutil, subprocess, sys

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "check_provenance.py"


def _repo(tmp_path, rows, files):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "PROVENANCE.md").write_text("| path | o |\n|---|---|\n" + "".join(f"| `{r}` | NEW |\n" for r in rows), encoding="utf-8")
    for f in files:
        p = tmp_path / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    return subprocess.run([sys.executable, str(SCRIPT)], cwd=tmp_path, capture_output=True, text=True)


def test_file_in_new_folder_without_row_fails(tmp_path):
    r = _repo(tmp_path, ["PROVENANCE.md"], ["extra/new_tool.py"])
    assert r.returncode == 1 and "extra/new_tool.py" in r.stdout


def test_top_level_file_without_row_fails(tmp_path):
    r = _repo(tmp_path, ["PROVENANCE.md"], ["launcher.py"])
    assert r.returncode == 1 and "launcher.py" in r.stdout


def test_rows_and_globs_pass_and_git_metadata_is_exempt(tmp_path):
    r = _repo(tmp_path, ["PROVENANCE.md", "extra/**", "launcher.py"], ["extra/a/b.py", "launcher.py", ".gitignore", ".gitattributes"])
    assert r.returncode == 0, r.stdout
