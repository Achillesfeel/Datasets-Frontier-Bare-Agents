import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_oneshot as ro  # noqa: E402


def test_f055_earlier_run_files_are_never_packets(tmp_path):
    first = tmp_path / "b.md"
    first.write_text("packet b", encoding="utf-8")
    answers = tmp_path / "answers"
    answers.mkdir()
    for name in ("b.answer.md", "b.recovered.json", "probes.jsonl", "results.jsonl"):
        (answers / name).write_text("{}\n", encoding="utf-8")

    # A plain rerun, with the default glob and with recursive ones, sends only the source packet.
    for glob in ("*.md", "**/*.md", "**/*"):
        assert ro.packet_list(None, str(tmp_path), glob) == [first]

    # A new packet that sorts first moves the default output folder; the old answers are still not packets.
    new = tmp_path / "a" / "z.md"
    new.parent.mkdir()
    new.write_text("packet z", encoding="utf-8")
    for out_dir in (None, str(tmp_path / "elsewhere")):
        assert ro.packet_list(None, str(tmp_path), "**/*.md", out_dir) == [new, first]

    # Answers asked for on their own are still sent.
    assert ro.packet_list(None, str(answers), "*.md") == [answers / "b.answer.md"]

    # A file that only shares a log's name, outside a run's folder, is still a packet.
    log = tmp_path / "a" / "results.jsonl"
    log.write_text("{}\n", encoding="utf-8")
    assert ro.packet_list(None, str(tmp_path), "**/*") == [log, new, first]
