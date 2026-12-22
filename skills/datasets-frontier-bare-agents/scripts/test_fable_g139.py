import flow_io


def test_g139_a_unicode_separator_is_part_of_its_line():
    """Prefetch numbers lines by LF only, so a worker sees the separator inside line 1 and its text replaces all of it."""
    for sep in ("\u2028", "\u2029", "\x85", "\x0c"):
        originals = {"a.txt": f"one{sep}two\nthree\n".encode("utf-8")}
        reply = {"status": "fix", "reason": "r", "edits": [{"file": "a.txt", "line": 1, "text": f"ONE{sep}two"}]}
        assert flow_io.apply_lines(originals, {"a.txt"}, reply)["a.txt"].decode("utf-8") == f"ONE{sep}two\nthree\n"
        reply["edits"][0]["line"] = 2
        reply["edits"][0]["text"] = "A\nB"      # the line after it is still line 2
        assert flow_io.apply_lines(originals, {"a.txt"}, reply)["a.txt"].decode("utf-8") == f"one{sep}two\nA\nB\n"
