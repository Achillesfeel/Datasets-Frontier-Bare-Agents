import importlib.util
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)


def test_x027_composed_and_decomposed_stems_get_distinct_answers():
    composed = unicodedata.normalize("NFC", "r\u00e9sum\u00e9")
    decomposed = unicodedata.normalize("NFD", composed)
    assert composed != decomposed  # different strings, one file name on APFS or HFS+
    packets = [Path("one") / (composed + ".md"), Path("two") / (decomposed + ".md")]
    names = ro.answer_names(packets)
    assert len(names) == 2
    # What a normalization-insensitive, case-insensitive volume sees: both names must stay distinct.
    on_disk = {unicodedata.normalize("NFC", n).lower() for n in names.values()}
    assert len(on_disk) == 2, f"both packets would write one answer file: {sorted(names.values())}"
    assert all(n.endswith(".answer.md") for n in names.values())
    # A lone packet keeps its plain name.
    assert ro.answer_names([packets[0]])[packets[0]] == composed + ".answer.md"
