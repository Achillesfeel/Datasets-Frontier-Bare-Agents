import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)

BASE = {"status": "complete", "answer": "done", "evidence": [], "proposed_edits": [],
        "missing_context": [], "uncertainties": []}


def test_h021_blank_answer_is_a_contract_error():
    for blank in ("", "  \n\t"):
        errors = ro.check_contract(dict(BASE, answer=blank), "packet text", [])
        assert errors == ["answer must be a nonblank string"], errors
    # a real answer still passes, and an empty replacement (deletion) is still allowed
    assert ro.check_contract(dict(BASE), "packet text", []) == []
    edit = {"file": "a.py", "start_line": 1, "end_line": 2, "replacement": "", "rationale": "dead code"}
    assert ro.check_contract(dict(BASE, proposed_edits=[edit]), "see a.py here", []) == []
    # a wrong type is still reported once, as a type error only
    errors = ro.check_contract(dict(BASE, answer=None), "packet text", [])
    assert errors == ["field 'answer' must be a string, got NoneType"], errors
