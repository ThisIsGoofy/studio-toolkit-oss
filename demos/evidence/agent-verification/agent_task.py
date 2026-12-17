"""The pretend AI agent's work: it 'measures' a jump-pad bounce and writes two artifacts.

Run by the demo through `tig-evidence run-receipt`, inside the work folder:
    python agent_task.py
Deterministic output, so every run of the demo produces the same artifact bytes.
"""
import json
from pathlib import Path

out = Path("artifacts")
out.mkdir(exist_ok=True)
bounces = [598, 601, 600, 599, 602, 600, 600, 601, 599, 600, 600, 600]
result = {"test": "jump pad bounce", "bounces": len(bounces), "result": {"duration_ms": sum(bounces) / len(bounces)}}
(out / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
(out / "report.txt").write_text(
    "Jump pad test\n"
    "The test character stepped on the green jump pad 12 times.\n"
    "Every bounce played the squash-and-stretch animation and landed safely.\n"
    f"Average bounce animation: {result['result']['duration_ms']:.0f} ms.\n",
    encoding="utf-8")
print(json.dumps(result))
