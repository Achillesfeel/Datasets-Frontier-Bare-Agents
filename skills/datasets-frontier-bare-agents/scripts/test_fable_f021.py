import pytest

import flow_io


def _edit(raw, line, text):
    reply = {"status": "fix", "edits": [{"file": "a.py", "line": line, "text": text}], "reason": "r"}
    return flow_io.apply_lines({"a.py": raw}, {"a.py"}, reply)["a.py"]


def test_f021_lines_split_on_lf_only():
    # Counted by LF: 1 one, 2 form feed, 3 three, 4 holds U+2028, 5 holds a lone CR, 6 six.
    raw = b"one\n\x0c\nthree\nfour \xe2\x80\xa8 still four\nfive\rstill five\nsix\n"
    # The edit must land on LF line 6, not on a line shifted by the earlier separators.
    assert _edit(raw, 6, "SIX") == raw.replace(b"six", b"SIX")
    # Line 3 sits after the form feed; everything else stays byte for byte.
    assert _edit(raw, 3, "THREE") == raw.replace(b"three", b"THREE")
    # CRLF endings are kept.
    assert _edit(b"a\r\n\x0c\r\nc\r\n", 3, "C") == b"a\r\n\x0c\r\nC\r\n"
    # A CR-only file is one line, as in the packet.
    assert _edit(b"a\rb\rc\r", 1, "x") == b"x\r"
    with pytest.raises(ValueError, match="line outside"):
        _edit(b"a\rb\rc\r", 2, "x")
