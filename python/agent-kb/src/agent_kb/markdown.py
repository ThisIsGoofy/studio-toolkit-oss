"""A small, linear-time Markdown scanner: block structure (fenced and indented code, HTML comments),
headings, code spans and link targets. No regular expressions: every function here does O(n) work
on its input, so hostile notes cannot cause super-linear running time.

It follows CommonMark where that matters for link checking and documents its approximations:

- Indented code is a line indented by 4+ columns after a blank line (or continuing such a block),
  unless the last less-indented line was a list item (then it is list content).
- A link is `[text](destination "optional title")` or `![...](...)`; the text's brackets are only
  counted, not matched; the closing `)` is the one matching the `(` after `]`, with backslash escapes;
  a destination ends at whitespace or at that `)`. Titles are checked for their opening and closing
  delimiter only.
- Reference definitions `[label]: destination` are recognised at the start of a line.
"""
from __future__ import annotations

from typing import Iterator

WS = " \t\r\n\f\v"


def strip_html_comments(text: str) -> str:
    """Replace `<!-- ... -->` spans by their newlines only (line numbers stay right). An unclosed
    comment runs to the end of the text."""
    out: list[str] = []
    pos = 0
    while True:
        i = text.find("<!--", pos)
        if i < 0:
            out.append(text[pos:])
            break
        out.append(text[pos:i])
        j = text.find("-->", i + 4)
        end = len(text) if j < 0 else j + 3
        out.append("\n" * text.count("\n", i, end))
        pos = end
    return "".join(out)


def _indent_width(line: str) -> tuple[int, int]:
    """(columns, characters) of leading spaces and tabs (tab stops of 4)."""
    col = 0
    n = 0
    for ch in line:
        if ch == " ":
            col += 1
        elif ch == "\t":
            col += 4 - col % 4
        else:
            break
        n += 1
    return col, n


def _fence_run(line: str) -> tuple[str, int, str] | None:
    """(char, length, rest) when the line opens or closes a code fence (indent at most 3 spaces)."""
    col, n = _indent_width(line)
    if col > 3 or n >= len(line) or line[n] not in "`~":
        return None
    ch = line[n]
    j = n
    while j < len(line) and line[j] == ch:
        j += 1
    if j - n < 3:
        return None
    return ch, j - n, line[j:]


def _is_list_item(line: str, n: int) -> bool:
    s = line[n:]
    if len(s) >= 2 and s[0] in "-*+" and s[1] in " \t":
        return True
    k = 0
    while k < len(s) and k < 9 and s[k].isdigit() and s[k].isascii():
        k += 1
    return 0 < k and k + 1 < len(s) and s[k] in ".)" and s[k + 1] in " \t"


def live_lines(body: str) -> Iterator[tuple[int, str]]:
    """(0-based line index, line) for every line that is not inside fenced code, indented code or an
    HTML comment. The fence lines themselves are not yielded."""
    text = strip_html_comments(body)
    fence: tuple[str, int] | None = None
    prev_blank = True
    in_indented = False
    list_context = False
    for i, line in enumerate(text.split("\n")):
        if line.endswith("\r"):
            line = line[:-1]
        if fence is not None:
            f = _fence_run(line)
            if f and f[0] == fence[0] and f[1] >= fence[1] and not f[2].strip(WS):
                fence = None
            continue
        blank = not line.strip(WS)
        if blank:
            prev_blank = True
            yield i, line
            continue
        col, n = _indent_width(line)
        if col >= 4 and (in_indented or (prev_blank and not list_context)):
            in_indented = True
            prev_blank = False
            continue
        in_indented = False
        f = _fence_run(line)
        if f and not (f[0] == "`" and "`" in f[2]):
            fence = (f[0], f[1])
            prev_blank = False
            continue
        if col < 4:
            list_context = _is_list_item(line, n)
        prev_blank = False
        yield i, line


def heading_text(line: str) -> str | None:
    """The text of an ATX heading line (`# Title ##`), or None. Plain string operations only."""
    col, n = _indent_width(line)
    if col > 3:
        return None
    j = n
    while j < len(line) and line[j] == "#":
        j += 1
    level = j - n
    if level < 1 or level > 6:
        return None
    if j < len(line) and line[j] not in " \t":
        return None
    content = line[j:].strip(" \t")
    # An optional closing sequence of '#' preceded by a space (or the whole content).
    stripped = content.rstrip("#")
    if stripped != content and (stripped == "" or stripped[-1] in " \t"):
        content = stripped.rstrip(" \t")
    return content


def remove_code_spans(line: str) -> str:
    """Blank out inline code spans (a backtick run closed by the next run of the same length)."""
    runs: list[tuple[int, int]] = []
    i = 0
    n = len(line)
    while i < n:
        if line[i] == "`":
            j = i
            while j < n and line[j] == "`":
                j += 1
            runs.append((i, j - i))
            i = j
        else:
            i += 1
    if len(runs) < 2:
        return line
    nxt = [-1] * len(runs)
    last: dict[int, int] = {}
    for k in range(len(runs) - 1, -1, -1):
        nxt[k] = last.get(runs[k][1], -1)
        last[runs[k][1]] = k
    out: list[str] = []
    pos = 0
    k = 0
    while k < len(runs):
        m = nxt[k]
        if m < 0:
            k += 1
            continue
        start = runs[k][0]
        end = runs[m][0] + runs[m][1]
        out.append(line[pos:start])
        out.append(" " * (end - start))
        pos = end
        k = m + 1
    out.append(line[pos:])
    return "".join(out)


def _escaped_mask(line: str) -> list[bool]:
    """True at positions escaped by a backslash."""
    mask = [False] * len(line)
    i = 0
    while i < len(line):
        if line[i] == "\\" and i + 1 < len(line):
            mask[i + 1] = True
            i += 2
        else:
            i += 1
    return mask


def inline_link_targets(line: str) -> list[str]:
    """Raw destinations of inline links on one line, in order. Linear time."""
    n = len(line)
    if "](" not in line:
        return []
    esc = _escaped_mask(line)
    # Matching parentheses (unescaped) by a stack, over the whole line.
    match = [-1] * n
    stack: list[int] = []
    for i, ch in enumerate(line):
        if esc[i]:
            continue
        if ch == "(":
            stack.append(i)
        elif ch == ")" and stack:
            match[stack.pop()] = i
    # Next whitespace at or after i; next non-space at or after i; last non-space at or before i.
    next_ws = [n] * (n + 1)
    next_ns = [n] * (n + 1)
    for i in range(n - 1, -1, -1):
        next_ws[i] = i if line[i] in WS else next_ws[i + 1]
        next_ns[i] = next_ns[i + 1] if line[i] in WS else i
    next_gt = [n] * (n + 1)
    for i in range(n - 1, -1, -1):
        next_gt[i] = i if (line[i] == ">" and not esc[i]) else next_gt[i + 1]
    prev_ns = [-1] * n
    last = -1
    for i in range(n):
        if line[i] not in WS:
            last = i
        prev_ns[i] = last
    out: list[str] = []
    open_brackets = 0
    i = 0
    while i < n:
        ch = line[i]
        if esc[i]:
            i += 1
            continue
        if ch == "[":
            open_brackets += 1
        elif ch == "]" and open_brackets > 0:
            open_brackets -= 1
            if i + 1 < n and line[i + 1] == "(" and not esc[i + 1]:
                close = match[i + 1]
                if close >= 0:
                    q = next_ns[i + 2]
                    if q < close:
                        if line[q] == "<":
                            gt = next_gt[q]
                            if gt < close:
                                rest_start = gt + 1
                                dest = line[q:gt + 1]
                            else:
                                dest = None
                                rest_start = close
                        else:
                            end = min(next_ws[q], close)
                            dest = line[q:end]
                            rest_start = end
                        if dest is not None and _title_ok(line, next_ns[rest_start], prev_ns[close - 1], close):
                            out.append(dest)
                            open_brackets = 0
                            i = close + 1
                            continue
        i += 1
    return out


def _title_ok(line: str, a: int, b: int, close: int) -> bool:
    """Whatever lies between the destination and `)` must be nothing or one quoted title."""
    if a >= close:
        return True
    if b <= a:
        return False
    pairs = {'"': '"', "'": "'", "(": ")"}
    return line[a] in pairs and line[b] == pairs[line[a]]


def reference_definition_target(line: str) -> str | None:
    """Destination of `[label]: destination` at the start of a line (up to 3 spaces of indent)."""
    col, n = _indent_width(line)
    if col > 3 or n >= len(line) or line[n] != "[":
        return None
    j = line.find("]:", n + 1)
    if j <= n + 1:
        return None
    k = j + 2
    while k < len(line) and line[k] in " \t":
        k += 1
    if k >= len(line):
        return None
    if line[k] == "<":
        e = line.find(">", k)
        return line[k:e + 1] if e > 0 else None
    e = k
    while e < len(line) and line[e] not in WS:
        e += 1
    return line[k:e]


def extract_links(body: str, first_line: int = 1) -> list[tuple[str, int]]:
    links: list[tuple[str, int]] = []
    for i, line in live_lines(body):
        if "[" not in line:
            continue
        clean = remove_code_spans(line) if "`" in line else line
        for t in inline_link_targets(clean):
            links.append((t, first_line + i))
        d = reference_definition_target(clean)
        if d:
            links.append((d, first_line + i))
    return links


def headings(body: str) -> list[str]:
    out = []
    for _i, line in live_lines(body):
        if "#" in line:
            h = heading_text(line)
            if h is not None:
                out.append(h)
    return out
