import json

import run_chain

# name: (start, before, after, expected)
CASES = {
    "insert.md": (b"## Steps\nGo.\n", "## Steps", "## Steps\nDry.", b"## Steps\nDry.\nGo.\n"),
    "replace.md": (b"Go.\nEnd\n", "Go.", "Stop.", b"Stop.\nEnd\n"),
    "delete.md": (b"Go.\r\nEnd\n", "Go.", "", b"End\n"),
    "in_snapshot.md": (b"Go.\nEnd\n", "Go.", "Go.\n", b"Go.\n\nEnd\n"),
    "twice.md": (b"x\nEnd\n", "x", "x\nx", b"x\nx\nEnd\n"),
    "mostly_lf.md": (b"a\r\nb\nGo.\nEnd\n", "Go.", "Go.\nDry.", b"a\r\nb\nGo.\nDry.\nEnd\n"),
    "mostly_crlf.md": (b"a\nb\r\nGo.\r\nEnd\r\n", "Go.", "Go.\nDry.", b"a\nb\r\nGo.\r\nDry.\r\nEnd\r\n"),
}


def test_f043_repeated_apply_and_line_endings(tmp_path, monkeypatch, capsys):
    out, target = tmp_path.resolve() / "out", tmp_path.resolve() / "target"
    (out / "final").mkdir(parents=True)
    target.mkdir()
    edits = [{"id": "NEW-1", "path": n, "before": c[1], "after": c[2]} for n, c in CASES.items()]
    (out / "final/A-edits.json").write_text(json.dumps({"edits": edits}), encoding="utf-8")
    chain = run_chain.Chain.__new__(run_chain.Chain)
    chain.out, chain.snap, chain.editable, chain.wf = out, out / "src", (".md",), {"A": {"A1": list(CASES)}}
    monkeypatch.setattr(chain, "checked", lambda stages: {})
    faults = []

    def fill(column, extra=b""):
        for name, case in CASES.items():
            (target / name).write_bytes(case[column] + extra)

    def check(label, column, extra=b""):
        faults.extend(f"{label}: {n}" for n, c in CASES.items() if (target / n).read_bytes() != c[column] + extra)

    def apply(label, says, extra=b""):
        code, said = chain.apply(target), capsys.readouterr().out.splitlines()[0]
        if (code, said) != (0, says):
            faults.append(f"{label}: exit {code}, {said}")
        check(label, 3, extra)

    def torn(path, data):
        with open(path, "wb") as f:
            f.write(data[:2])
        raise OSError("killed")

    fill(0)
    apply("first run, line endings", "7 applied, 0 not")
    apply("second run, repeat", "0 applied, 7 already applied, 0 not")
    fill(3, b"Note\n")
    apply("file changed since", "0 applied, 7 already applied, 0 not", b"Note\n")
    fill(0)
    with monkeypatch.context() as m:
        m.setattr(run_chain.Path, "write_bytes", torn)
        # No write lands, the report included: every edit is listed as not applied, and that is the exit code.
        if chain.apply(target) != 1 or "0 applied, 7 not" not in capsys.readouterr().out:
            faults.append("killed while writing: not reported as 7 not applied")
    check("killed while writing", 0)
    apply("target put back", "7 applied, 0 not")
    if (out / "final/APPLY.md").read_text(encoding="utf-8").count("# Applied to") != 4:
        faults.append("APPLY.md: an earlier report was lost")
    assert not faults, "\n".join(faults)
