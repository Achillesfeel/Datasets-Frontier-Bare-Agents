import pytest

import run_oneshot


@pytest.mark.parametrize("leftover, pattern", [
    ("probes.jsonl", "**/*"),
    ("old.answer.md", "**/*.md"),
    ("old.recovered.json", "**/*"),
])
def test_default_out_dir_leftovers_are_not_packets(tmp_path, leftover, pattern):
    first = tmp_path / "0" / "z.answer.md"   # a packet whose name looks like an output
    second = tmp_path / "a" / "c.md"
    old = tmp_path / "0" / "answers" / leftover   # an interrupted run: not both logs yet
    for path in (first, second, old):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("text\n", encoding="utf-8")

    packets = run_oneshot.packet_list(None, str(tmp_path), pattern)

    assert packets == [first, second]
    # launch() derives its default out dir from the first packet
    assert packets[0].parent / "answers" == old.parent
