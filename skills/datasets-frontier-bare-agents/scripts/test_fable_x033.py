import importlib.util
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)


def test_x033_composed_and_decomposed_names_get_distinct_answer_files():
    composed = Path("a") / "caf\u00e9.md"       # e with acute as one code point (NFC)
    decomposed = Path("b") / "cafe\u0301.md"    # e followed by a combining acute (NFD)
    assert composed.stem != decomposed.stem
    names = ro.answer_names([composed, decomposed])
    # macOS treats both spellings as one file name, so the two answers must not share it
    on_disk = {unicodedata.normalize("NFC", n).casefold() for n in names.values()}
    assert len(on_disk) == 2, names
    assert names[composed] == "caf\u00e9.answer.md"
    assert names[decomposed] == "cafe\u0301-2.answer.md"
    # case-only twins stay numbered, and unrelated names stay as they were
    plain = ro.answer_names([Path("a") / "Readme.md", Path("b") / "readme.md", Path("c") / "notes.md"])
    assert list(plain.values()) == ["Readme.answer.md", "readme-2.answer.md", "notes.answer.md"]
