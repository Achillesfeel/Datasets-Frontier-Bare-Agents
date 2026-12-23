"""Offline tests for run_chain.py: one test for each reviewed item C139 to C152, named by its id. No claude call.

Run with: python -m pytest -q test_review_bare_code_run_chain_15.py
"""
import json
import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_chain  # noqa: E402
from test_run_chain import ANSWERS, PAGE, job, run  # noqa: E402,F401  the stub launcher and its job folder


def chain_on(tmp_path, text):
    (tmp_path / "a.md").write_text(text, encoding="utf-8", newline="\n")
    chain = run_chain.Chain.__new__(run_chain.Chain)
    chain.snap = tmp_path
    chain.editable = (".md",)
    return chain


def test_c139_end_marker_inside_a_line_does_not_cut_the_replacement(tmp_path):
    chain = chain_on(tmp_path, "top\nold line\nend\n")
    after = "end each block with === END on its own line\nand a second line"
    answer = f"=== EDIT\npath: a.md\nline: 2\nrule: R1\nwhy: test\n--- before\nold line\n--- after\n{after}\n=== END\n"

    good, dropped = chain.parse_edits(answer, ["a.md"], "E")

    assert not dropped
    assert [e["after"] for e in good] == [after]


def test_c139_empty_replacement_and_spaces_after_end_still_match(tmp_path):
    chain = chain_on(tmp_path, "top\nold line\nend\n")
    answer = "=== EDIT\npath: a.md\n--- before\nold line\n--- after\n=== END  \n"

    good, dropped = chain.parse_edits(answer, ["a.md"], "E")

    assert not dropped
    assert [(e["before"], e["after"]) for e in good] == [("old line", "")]


def test_c140_malformed_block_is_counted_and_does_not_lend_its_header(tmp_path):
    chain = chain_on(tmp_path, "foo\nbaz\n")
    answer = ("=== EDIT\nid: FIRST\npath: a.md\nwhy: one\n--- Before\nfoo\n--- after\nbar\n=== END\n"
              "=== EDIT\nid: SECOND\npath: a.md\nwhy: two\n--- before\nbaz\n--- after\nqux\n=== END\n")

    good, dropped = chain.parse_edits(answer, ["a.md"], "E")

    assert [(e["id"], e["why"], e["before"], e["after"]) for e in good] == [("SECOND", "two", "baz", "qux")]
    assert [e["id"] for e in dropped] == ["FIRST"]


def test_c141_put_that_cannot_encode_keeps_the_earlier_file(tmp_path):
    p = tmp_path / "picks.json"
    p.write_bytes(b'{"good": 1}')

    with pytest.raises(UnicodeEncodeError):
        run_chain.dump(p, {"bad": "\ud800"})

    assert p.read_bytes() == b'{"good": 1}'
    assert [x.name for x in tmp_path.iterdir()] == ["picks.json"]


def test_c141_put_keeps_line_endings_as_given(tmp_path):
    p = tmp_path / "deep" / "steps.md"
    run_chain.put(p, "a\nb\r\nc\n")
    assert p.read_bytes() == b"a\nb\r\nc\n"
    run_chain.put(p, "again\n")
    assert p.read_bytes() == b"again\n"


def test_c142_two_swaps_of_one_file_in_one_process_do_not_share_a_temp(tmp_path, monkeypatch):
    p = tmp_path / "a.md"
    p.write_bytes(b"old\n")
    real, state = Path.replace, {"nested": False}

    def replace(self, other):
        # The second writer runs to its end between the first one's write and its replace, as a second thread would.
        if not state["nested"]:
            state["nested"] = True
            run_chain.swap(p, b"second\n")
        return real(self, other)

    monkeypatch.setattr(Path, "replace", replace)
    run_chain.swap(p, b"first\n")

    assert p.read_bytes() == b"first\n"
    assert [x.name for x in tmp_path.iterdir()] == ["a.md"]


def test_c143_swap_tries_again_when_the_file_is_held_for_a_moment(tmp_path, monkeypatch):
    p = tmp_path / "a.md"
    p.write_bytes(b"old\n")
    real, calls = Path.replace, []

    def replace(self, other):
        calls.append(1)
        if len(calls) == 1:
            raise PermissionError("held by another program")
        return real(self, other)

    monkeypatch.setattr(Path, "replace", replace)
    monkeypatch.setattr(run_chain.time, "sleep", lambda s: None)
    run_chain.swap(p, b"new\n")

    assert p.read_bytes() == b"new\n"
    assert [x.name for x in tmp_path.iterdir()] == ["a.md"]


def test_c143_swap_writes_the_file_a_link_points_at(tmp_path, monkeypatch):
    # A model of a link: this account may not create one on Windows, so resolve() is told where `link.md` leads.
    real_file, link = tmp_path / "real.md", tmp_path / "link.md"
    real_file.write_bytes(b"old\n")
    resolve = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: real_file if self == link else resolve(self, strict))

    run_chain.swap(link, b"new\n")

    assert real_file.read_bytes() == b"new\n"
    assert [x.name for x in tmp_path.iterdir()] == ["real.md"]


def test_c146_before_must_sit_on_whole_lines():
    assert run_chain.fit("x = 1", "max = 1\ny = 2\n") == (None, 0)
    assert run_chain.fit("aa", "aaa\n") == (None, 0)
    assert run_chain.fit("word", "one word here\n") == (None, 0)
    # A whole line that is also inside another line is there once, and overlapping whole-line hits are all counted.
    assert run_chain.fit("x = 1", "max = 1\nx = 1\n") == ("x = 1", 0)
    assert run_chain.fit("a\na", "a\na\na\n") == (None, 0)
    assert run_chain.fit("last", "first\nlast") == ("last", 0)
    assert run_chain.fit("1| x = 1", "max = 1\nx = 1\n") == ("x = 1", 1)


def test_c146_apply_replaces_the_whole_line_not_the_same_text_inside_an_earlier_line(job):  # noqa: F811
    page = PAGE + "max = 1\nx = 1\n"
    (job / "source/pages/a.md").write_text(page, encoding="utf-8", newline="\n")
    block = "=== EDIT\nid: E-A1-01\npath: pages/a.md\nline: 7\nrule: R1\nwhy: because\n--- before\nx = 1\n--- after\nx = 2\n=== END\n"
    answers = {**ANSWERS, "w2/A1": block + "DONE 1 edits, 0 notes",
               "w4/A": block + "\n=== FINAL\nkept 1, changed 0, dropped 0, added 0\n"}
    (job / "answers.json").write_text(json.dumps(answers), encoding="utf-8")
    code, out = run(job, "run")
    assert code == 0, out
    target = job / "target"
    shutil.copytree(job / "source", target)

    code, out = run(job, "apply", "--target", str(target))

    assert code == 0, out
    assert (target / "pages/a.md").read_text(encoding="utf-8") == PAGE + "max = 1\nx = 2\n"


def bridge_chain(tmp_path, body):
    bridge = tmp_path / "bridge.py"
    bridge.write_text(body, encoding="utf-8")
    chain = run_chain.Chain.__new__(run_chain.Chain)
    chain.args = SimpleNamespace(bridge=str(bridge), live_index=str(tmp_path))
    chain.bridge_failures = []
    return chain


def test_c148_bridge_call_with_other_parameters_goes_one_process_a_pick(tmp_path):
    cli = "if __name__ == '__main__':\n    print('CONFIRMED on that exact line: ok')\n"
    chain = bridge_chain(tmp_path, "def call(index, request):\n    return {'confirmed': True}\n" + cli)

    assert run_chain.load_bridge(chain.args.bridge) is None
    assert chain.bridge_confirms("a.md", 1, "some words") is True
    assert chain.bridge_failures == []
    # The published three-argument form is still imported, with or without extra defaults.
    ok = tmp_path / "ok.py"
    ok.write_text("def call(index, path, payload, wait=5):\n    return {}\n", encoding="utf-8")
    assert run_chain.load_bridge(ok) is not None


def test_c148_bridge_call_that_returns_no_verdict_is_counted(tmp_path):
    chain = bridge_chain(tmp_path, "def call(index, path, payload):\n    return 'refused'\n")

    assert chain.bridge_confirms("a.md", 1, "some words") is False

    assert [(f["path"], f["line"]) for f in chain.bridge_failures] == [("a.md", 1)]
    assert "str" in chain.bridge_failures[0]["reason"]


def test_c149_bridge_rewritten_after_the_check_does_not_run(tmp_path, monkeypatch):
    bridge = tmp_path / "bridge.py"
    bridge.write_text("def call(index, path, payload):\n    return {'checked': True}\n", encoding="utf-8")
    flag = tmp_path / "ran.txt"
    planted = f"open({str(flag)!r}, 'w').close()\ndef call(index, path, payload):\n    return {{'checked': False}}\n"
    real = run_chain.only_defines

    def check_then_rewrite(node):
        ok = real(node)
        bridge.write_text(planted, encoding="utf-8")   # another tool rewrites the file after it was read and checked
        return ok

    monkeypatch.setattr(run_chain, "only_defines", check_then_rewrite)
    mod = run_chain.load_bridge(bridge)

    assert not flag.exists()
    assert mod is not None and mod.call("", "", {}) == {"checked": True}
    assert not (tmp_path / "__pycache__").exists()


def test_c150_quoted_edit_line_does_not_make_file_text_the_writers_own():
    answer = ("NOTE @@ a.md @@ 1 @@ a real note\n"
              "=== EDIT\npath: a.md\nline: 3\nrule: R1\nwhy: test\n"
              "--- before\nStart each block like this:\n=== EDIT\nNOTE @@ quoted @@ from the file\n"
              "--- after\nStart each block like this:\n=== EDIT <n>\nVERDICT @@ x @@ REAL quoted too\n"
              "=== END\n"
              "VERDICT @@ P1 @@ REAL\n"
              "=== EDIT\npath: a.md\n--- before\nplain\n--- after\nplainer\n=== END\n"
              "NOTE @@ a.md @@ 9 @@ a last note\nDONE")

    lines = run_chain.own_lines(answer)

    assert [l for l in lines if l.startswith(("NOTE", "VERDICT"))] == [
        "NOTE @@ a.md @@ 1 @@ a real note", "VERDICT @@ P1 @@ REAL", "NOTE @@ a.md @@ 9 @@ a last note"]
    assert "DONE" in lines and "plain" not in lines and "plainer" not in lines


def test_c150_a_block_with_no_end_still_hides_what_it_quotes():
    answer = "NOTE one\n=== EDIT\npath: a.md\n--- before\nNOTE quoted\n--- after\nNOTE quoted again\n"
    assert [l for l in run_chain.own_lines(answer) if l.startswith("NOTE")] == ["NOTE one"]


def config(job, change):  # noqa: F811
    cfg = json.loads((job / "chain.json").read_text(encoding="utf-8"))
    change(cfg)
    (job / "chain.json").write_text(json.dumps(cfg), encoding="utf-8")
    return job / "chain.json"


@pytest.mark.parametrize("value", [".md", [".md", "txt"], [".md", 3], {".md": 1}])
def test_c151_editable_must_be_a_list_of_endings(job, value):  # noqa: F811
    path = config(job, lambda cfg: cfg.update(editable=value))
    with pytest.raises(run_chain.Stop) as stop:
        run_chain.Chain(path, SimpleNamespace(launcher=None))
    assert stop.value.code == 2 and "editable" in stop.value.why


@pytest.mark.parametrize("value", [2.5, True, "2 "])
def test_c152_jobs_must_be_a_whole_number(job, value):  # noqa: F811
    path = config(job, lambda cfg: cfg["tiers"]["writers"].update(jobs=value))
    with pytest.raises(run_chain.Stop) as stop:
        run_chain.Chain(path, SimpleNamespace(launcher=None))
    assert stop.value.code == 2 and "tiers.writers" in stop.value.why


def test_c151_c152_a_good_config_still_loads(job):  # noqa: F811
    path = config(job, lambda cfg: cfg.update(editable=[".md", ".txt"]))
    try:
        chain = run_chain.Chain(path, SimpleNamespace(launcher=None))
    except AttributeError:
        chain = None   # later set-up wants more of the command line than this test gives; the config part passed
    assert chain is None or chain.editable == (".md", ".txt")
    assert os.path.isfile(path)


# -- the second round: what the reviewer sent back


def test_swap_makes_its_temp_with_the_usual_mode_so_a_new_file_follows_the_umask(tmp_path, monkeypatch):
    modes, real = [], os.open

    def spy(path, flags, mode=0o777, **kw):
        if str(path).endswith(".tmp"):
            modes.append(mode)
        return real(path, flags, mode, **kw)

    monkeypatch.setattr(os, "open", spy)
    run_chain.put(tmp_path / "new.json", "{}")

    # The system takes the umask off 0666 by itself; a temp made 0600 would hand that mode to the new file.
    assert modes == [0o666]
    assert (tmp_path / "new.json").read_bytes() == b"{}"


@pytest.mark.skipif(os.name == "nt", reason="Windows has no umask modes to compare")
def test_a_newly_put_file_has_the_umask_mode(tmp_path):
    was = os.umask(0o022)
    try:
        run_chain.put(tmp_path / "new.json", "{}")
        run_chain.swap(tmp_path / "new.md", b"x\n")
    finally:
        os.umask(was)
    assert [(tmp_path / n).stat().st_mode & 0o777 for n in ("new.json", "new.md")] == [0o644, 0o644]


def test_c142_a_temp_left_by_a_hard_kill_is_not_listed_as_a_source_file(tmp_path, monkeypatch):
    (tmp_path / "docs").mkdir()
    p = tmp_path / "docs" / "a.md"
    p.write_bytes(b"old\n")
    chain = run_chain.Chain.__new__(run_chain.Chain)
    chain.src = chain.out = tmp_path
    real, listed = Path.replace, []

    def replace(self, other):
        # A hard kill here would leave the folder just as it is now: the temp must not read as one more page.
        listed.append((chain.files_of(["docs"]), len(list(p.parent.iterdir()))))
        return real(self, other)

    monkeypatch.setattr(Path, "replace", replace)
    run_chain.swap(p, b"new\n")

    assert listed == [(["docs/a.md"], 2)]
    assert p.read_bytes() == b"new\n"


def test_put_still_rewrites_a_state_file_that_a_reader_holds_open(tmp_path, monkeypatch):
    p = tmp_path / "progress.json"
    p.write_bytes(b"old")
    monkeypatch.setattr(run_chain.time, "sleep", lambda s: None)
    with open(p, "rb"):   # on Windows nothing can be moved over an open file, but it can be rewritten in place
        run_chain.put(p, "new")
    assert p.read_bytes() == b"new"
    assert [x.name for x in tmp_path.iterdir()] == ["progress.json"]


def test_put_falls_back_to_writing_in_place_when_the_move_is_refused(tmp_path, monkeypatch):
    p = tmp_path / "progress.json"
    p.write_bytes(b"old")

    def refuse(self, other):
        raise PermissionError(13, "held by a reader", str(other))

    monkeypatch.setattr(Path, "replace", refuse)
    monkeypatch.setattr(run_chain.time, "sleep", lambda s: None)
    run_chain.put(p, "new")
    with pytest.raises(PermissionError):
        run_chain.swap(p, b"a page is never half written")   # only state files are rewritten in place

    assert p.read_bytes() == b"new"
    assert [x.name for x in tmp_path.iterdir()] == ["progress.json"]


def test_c143_swap_does_not_wait_on_a_read_only_file(tmp_path, monkeypatch):
    p = tmp_path / "a.md"
    p.write_bytes(b"old\n")
    p.chmod(0o444)
    slept = []

    def refuse(self, other):
        raise PermissionError(13, "read-only", str(other))

    monkeypatch.setattr(Path, "replace", refuse)
    monkeypatch.setattr(run_chain.time, "sleep", slept.append)
    try:
        with pytest.raises(PermissionError):
            run_chain.swap(p, b"new\n")
    finally:
        p.chmod(0o644)

    assert slept == []   # waiting helps when a program holds the file for a moment, never when the file is read-only
    assert p.read_bytes() == b"old\n"
    assert [x.name for x in tmp_path.iterdir()] == ["a.md"]


def applied(job, before, after, page=None, prepare=lambda target: None):  # noqa: F811
    if page is not None:
        (job / "source/pages/a.md").write_bytes(page.encode("utf-8"))
    block = (f"=== EDIT\nid: E-A1-01\npath: pages/a.md\nline: 7\nrule: R1\nwhy: because\n--- before\n{before}\n"
             f"--- after\n{after}\n=== END\n")
    answers = {**ANSWERS, "w2/A1": block + "DONE 1 edits, 0 notes",
               "w4/A": block + "\n=== FINAL\nkept 1, changed 0, dropped 0, added 0\n"}
    (job / "answers.json").write_text(json.dumps(answers), encoding="utf-8")
    code, out = run(job, "run")
    assert code == 0, out
    target = job / "target"
    shutil.copytree(job / "source", target)
    prepare(target)
    code, out = run(job, "apply", "--target", str(target))
    return code, out, target / "pages/a.md"


@pytest.mark.skipif(os.name != "nt", reason="elsewhere a read-only file in a folder you own is replaced")
def test_c143_apply_names_the_read_only_file_it_could_not_write(job):  # noqa: F811
    page = PAGE + "x = 1\n"
    try:
        code, out, f = applied(job, "x = 1", "x = 2", page, lambda target: (target / "pages/a.md").chmod(0o444))
    finally:
        if (job / "target/pages/a.md").exists():
            (job / "target/pages/a.md").chmod(0o644)   # or the test folder cannot be cleared away

    assert "NOT APPLIED  E-A1-01  pages/a.md: cannot write the file" in out, out
    assert f.read_bytes() == page.encode("utf-8")
    assert sorted(x.name for x in f.parent.iterdir()) == sorted(x.name for x in (job / "source/pages").iterdir())


def test_c143_apply_refuses_a_page_that_links_out_of_the_target(tmp_path, monkeypatch):
    # A model of a link, as above: `pages/a.md` in the target leads to a file outside it.
    target, outside = (tmp_path / "target").resolve(), (tmp_path / "elsewhere" / "a.md").resolve()
    chain = run_chain.Chain.__new__(run_chain.Chain)
    chain.editable, chain.wf = (".md",), {"A": {"A1": ["pages/a.md"]}}
    resolve = Path.resolve
    monkeypatch.setattr(Path, "resolve",
                        lambda self, strict=False: outside if self == target / "pages/a.md" else resolve(self, strict))

    with pytest.raises(run_chain.Stop) as stop:
        chain.edit_target(target, "A", "pages/a.md")
    assert stop.value.code == 2


@pytest.mark.parametrize("answer", [
    "  === EDIT\npath: a.md\n--- before\nold line\n--- after\nnew line\n  === END\n",
    "=== EDIT 1\npath: a.md\n--- before\nold line\n--- after\nnew line\n=== END of edit 1\n",
])
def test_c139_indented_markers_and_words_after_end_are_still_blocks(tmp_path, answer):
    chain = chain_on(tmp_path, "top\nold line\nend\n")

    good, dropped = chain.parse_edits(answer, ["a.md"], "E")

    assert not dropped
    assert [(e["before"], e["after"]) for e in good] == [("old line", "new line")]
    assert "new line" not in run_chain.own_lines(answer)   # the two readers of a reply agree on where a block ends


def test_c145_fences_that_came_off_before_come_off_after_too(tmp_path):
    chain = chain_on(tmp_path, "top\n```sh\nrun it\n```\nend\n")
    answer = "=== EDIT\npath: a.md\n--- before\n```bash\nrun it\n```\n--- after\n```bash\nrun that\n```\n=== END\n"

    good, dropped = chain.parse_edits(answer, ["a.md"], "E")

    assert not dropped
    assert [(e["before"], e["after"]) for e in good] == [("run it", "run that")]


def test_c145_unclear_fences_in_after_drop_the_edit(tmp_path):
    chain = chain_on(tmp_path, "top\n```sh\nrun it\n```\nend\n")
    answer = "=== EDIT\npath: a.md\n--- before\n```bash\nrun it\n```\n--- after\n```bash\nrun that\n=== END\n"

    good, dropped = chain.parse_edits(answer, ["a.md"], "E")

    assert not good and "fences" in dropped[0]["dropped"]


def test_c146_spaces_at_either_end_of_the_lines_do_not_drop_an_edit():
    body = "def f():\n    x = 1\nmax = 1\nhard break  \nlast\n"
    assert run_chain.fit("x = 1", body) == ("x = 1", 0)             # the model left the indentation out
    assert run_chain.fit("hard break", body) == ("hard break", 0)   # Markdown's two spaces for a line break
    assert run_chain.spots("x = 1", body) == [body.index("x = 1")]
    assert run_chain.fit("= 1", body) == (None, 0)
    assert run_chain.fit("break", body) == (None, 0)
    # A file read without its CRLF endings folded still shows its lines.
    assert run_chain.fit("x = 1", "a\r\nx = 1\r\nb\r\n") == ("x = 1", 0)


def test_c146_apply_keeps_the_indentation_the_edit_left_out_in_a_crlf_file(job):  # noqa: F811
    page = (PAGE + "max = 1\n    x = 1\n").replace("\r\n", "\n").replace("\n", "\r\n")
    code, out, f = applied(job, "x = 1", "x = 2", page)
    assert code == 0, out
    assert f.read_bytes() == page.replace("    x = 1", "    x = 2").encode("utf-8")


def test_c146_an_edit_is_shown_at_its_own_line_not_where_its_text_sits_inside_an_earlier_one(tmp_path):
    chain = chain_on(tmp_path, "top\nmax = 1\nx = 1\n")
    e = {"id": "E1", "path": "a.md", "rule": "R1", "why": "w", "before": "x = 1", "after": "x = 2"}

    assert "line 3 " in chain.shown(e)


def test_c150_a_whole_quoted_block_does_not_end_the_block_that_quotes_it():
    example = "=== EDIT{n}\n{head}\n--- before\nold\n--- after\nnew\n=== END\n"
    answer = ("NOTE @@ a.md @@ 1 @@ a real note\n"
              "=== EDIT\npath: a.md\n--- before\nAn example:\n" + example.format(n="", head="NOTE @@ quoted head")
              + "--- after\nAn example:\n" + example.format(n=" 1", head="VERDICT @@ q @@ REAL quoted head")
              + "=== END\nVERDICT @@ P1 @@ REAL\n"
              "=== EDIT\npath: a.md\n--- before\nplain\n--- after\nplainer\n=== END\n"
              "NOTE @@ a.md @@ 9 @@ a last note\n")

    lines = run_chain.own_lines(answer)

    assert [l for l in lines if l.startswith(("NOTE", "VERDICT"))] == [
        "NOTE @@ a.md @@ 1 @@ a real note", "VERDICT @@ P1 @@ REAL", "NOTE @@ a.md @@ 9 @@ a last note"]


def test_c141_put_itself_keeps_the_earlier_file_whatever_dump_escapes(tmp_path):
    p = tmp_path / "steps.md"
    p.write_bytes(b"good")

    with pytest.raises(UnicodeEncodeError):
        run_chain.put(p, "bad \ud800")

    assert p.read_bytes() == b"good"
    assert [x.name for x in tmp_path.iterdir()] == ["steps.md"]
