"""Transport: reassembly by run id and sequence, CRC check, refusal of
missing, duplicate and corrupted chunks, non-ASCII paths and text."""
import json

import pytest

from synth import Spec, as_log, encode_chunks, make_dump
from tweentrace_analyzer import TransportError, decode_lines, read_runs, split_lines


def _dump(run="run-001", label="synthetic"):
    d, _ = make_dump(Spec(run=run))
    d["meta"]["label"] = label
    return d


def test_roundtrip_two_runs_with_noise(tmp_path):
    a, b = _dump("run-a"), _dump("run-b")
    la, lb = encode_chunks(a), encode_chunks(b)
    assert all(len(l.encode("utf-8")) <= 900 for l in la + lb)
    mixed = [x for pair in zip(la, lb) for x in pair] + la[len(lb):] + lb[len(la):]
    p = tmp_path / "output.txt"
    p.write_text(as_log(mixed), encoding="utf-8", newline="")
    runs = read_runs(p)
    assert set(runs) == {"run-a", "run-b"}
    assert runs["run-a"] == json.loads(json.dumps(a))


def test_unicode_labels_split_safely(tmp_path):
    label = "café 日本語 🙂 ñandú | pipes and spaces " * 40
    d = _dump(label=label)
    lines = encode_chunks(d)
    for l in lines:
        l.encode("utf-8")  # each chunk is valid text on its own
        assert " " not in l
    p = tmp_path / "o.txt"
    p.write_text(as_log(lines), encoding="utf-8")
    assert read_runs(p)["run-001"]["meta"]["label"] == label


def test_missing_chunk_is_an_error():
    lines = encode_chunks(_dump())
    del lines[1]
    with pytest.raises(TransportError) as e:
        decode_lines(lines)
    assert e.value.reason == "MISSING_CHUNKS"


def test_missing_trailer_is_an_error():
    lines = encode_chunks(_dump())[:-1]
    with pytest.raises(TransportError) as e:
        decode_lines(lines)
    assert e.value.reason == "MISSING_CHUNKS"


def test_duplicate_chunk_is_an_error():
    lines = encode_chunks(_dump())
    lines.insert(3, lines[2])
    with pytest.raises(TransportError) as e:
        decode_lines(lines)
    assert e.value.reason == "DUPLICATE_CHUNK"


def test_corrupted_chunk_is_an_error():
    lines = encode_chunks(_dump())
    l = lines[1]
    i = len(l) - 4
    lines[1] = l[:i] + ("1" if l[i] != "1" else "2") + l[i + 1:]
    with pytest.raises(TransportError) as e:
        decode_lines(lines)
    assert e.value.reason == "CHECKSUM_MISMATCH"


def test_truncated_chunk_is_an_error():
    lines = encode_chunks(_dump())
    l = lines[1]
    lines[1] = l[:-6] + "|"
    with pytest.raises(TransportError) as e:
        decode_lines(lines)
    assert e.value.reason == "SIZE_MISMATCH"


def test_inconsistent_total_is_an_error():
    lines = encode_chunks(_dump())
    lines[0] = lines[0].replace(f"|1/{len(lines)}|", f"|1/{len(lines) + 1}|", 1)
    with pytest.raises(TransportError) as e:
        decode_lines(lines)
    assert e.value.reason == "INCONSISTENT_TOTAL"


def test_bad_trailer_is_an_error():
    lines = encode_chunks(_dump())
    n = len(lines)
    lines[-1] = f"TTRACE|run-001|{n}/{n}|notatrailer|"
    with pytest.raises(TransportError) as e:
        decode_lines(lines)
    assert e.value.reason == "BAD_TRAILER"


def test_non_ascii_path_and_utf16_file(tmp_path):
    d = tmp_path / "données テスト"
    d.mkdir()
    p = d / "журнал output.txt"
    p.write_text(as_log(encode_chunks(_dump())), encoding="utf-8")
    assert "run-001" in read_runs(p)
    p16 = d / "utf16 ログ.txt"
    p16.write_text(as_log(encode_chunks(_dump())), encoding="utf-16")
    assert "run-001" in read_runs(p16)


def test_no_chunks_gives_no_runs():
    assert decode_lines(["hello", "TTRACE without bars"]) == {}


UNICODE_SPACES = [0x85, 0xA0, 0x1680, *range(0x2000, 0x200B), 0x2028, 0x2029, 0x202F, 0x205F, 0x3000]


# Review fix 4: non-ASCII whitespace / line separators in labels round-trip.
def test_unicode_line_separators_round_trip(tmp_path):
    label = "".join(f"a{chr(cp)}b" for cp in UNICODE_SPACES)
    lines = encode_chunks(_dump(label=label))
    for l in lines:
        assert not any(chr(cp) in l for cp in UNICODE_SPACES)
    p = tmp_path / "o.txt"
    p.write_text(as_log(lines), encoding="utf-8")
    assert read_runs(p)["run-001"]["meta"]["label"] == label


def test_split_only_on_newlines_and_ascii_classes():
    text = "x\u2028y\u0085z\r\nw\n"
    assert split_lines(text) == ["x\u2028y\u0085z", "w", ""]
    # a raw U+2028 inside a payload no longer splits the chunk line
    d = _dump()
    import json, zlib
    body = json.dumps(d, separators=(",", ":")).replace(" ", "\\u0020")
    body = body.replace('"synthetic"', '"syn\u2028thetic"')
    raw = body.encode("utf-8")
    lines = [f"TTRACE|r1|1/2|{body}|", f"TTRACE|r1|2/2|END:crc32={zlib.crc32(raw) & 0xFFFFFFFF:08x}:bytes={len(raw)}:chunks=1|"]
    out = decode_lines(split_lines("\n".join(lines)))
    assert json.loads(out["r1"])["meta"]["label"] == "syn\u2028thetic"
    # Unicode digits and spaces are not accepted where ASCII is required
    from tweentrace_analyzer.transport import CHUNK_RE
    assert CHUNK_RE.search("TTRACE|r2|\u0661/2|abc|") is None
    assert CHUNK_RE.search("TTRACE|r3|1/2|a\u3000b|") is not None  # non-ASCII is payload text, as in Luau's %s
    assert CHUNK_RE.search("TTRACE|r3|1/2|a\tb|") is None
