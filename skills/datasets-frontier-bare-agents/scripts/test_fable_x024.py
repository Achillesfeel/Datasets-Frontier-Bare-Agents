"""X024: a file name in decomposed Unicode form in the packet must match its composed citation."""
import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)

NFD = "cafe\u0301.py"   # as a macOS file listing writes it
NFC = "caf\u00e9.py"    # as a model usually cites it


def answer(cited):
    return {"status": "complete", "answer": "done",
            "evidence": [{"claim": "it is there", "file": cited, "start_line": 1, "end_line": 2}],
            "proposed_edits": [], "missing_context": [], "uncertainties": []}


def test_x024_decomposed_name_matches_composed_citation():
    assert NFD != NFC
    for in_packet, cited in ((NFD, NFC), (NFC, NFD)):
        packet = f"File: {in_packet}\n1  print('hello')\n2  print('bye')\n"
        assert ro.names_file(packet, cited)
        warnings = []
        assert ro.check_contract(answer(cited), packet, warnings) == []
        assert warnings == []
    packet = f"File: {NFD}\n1  print('hello')\n"
    assert not ro.names_file(packet, "cafe.py")   # a different name is still not matched
    warnings = []
    assert ro.check_contract(answer("other.py"), packet, warnings) == []
    assert warnings == ["evidence cites other.py, which the packet does not name; check it by hand"]
