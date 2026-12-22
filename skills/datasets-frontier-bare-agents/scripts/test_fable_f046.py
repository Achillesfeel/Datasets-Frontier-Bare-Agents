import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_oneshot as ro  # noqa: E402


def test_f046_cited_files_match_whole_paths_and_rationale_is_nonblank():
    def check(file, rationale="remove the unused line", packet="FILE src/inside.py\n1  x = 1\n"):
        edit = {"file": file, "start_line": 1, "end_line": 1, "replacement": "", "rationale": rationale}
        proof = {"file": file, "start_line": 1, "end_line": 1, "claim": "x is unused"}
        obj = {"status": "complete", "answer": "done", "evidence": [proof], "proposed_edits": [edit],
               "missing_context": [], "uncertainties": []}
        warnings = []
        return ro.check_contract(obj, packet, warnings), warnings

    # A piece of a word or path is not a file the packet names: a warning for each citation, never an error.
    for file in ("e", "py", "src", "side", "not/in/packet.py"):
        errors, warnings = check(file)
        assert errors == []
        assert len(warnings) == 2, file
        assert all(f"cites {file}, which the packet does not name" in w for w in warnings)

    # The real path is recognised in the usual ways a packet writes it.
    for packet in ("FILE src/inside.py\n1  x = 1\n", "src/inside.py:1: x = 1", "See `src/inside.py`.",
                   "The fault is in src/inside.py.", "--- a/src/inside.py\n", "./src/inside.py\n"):
        assert check("src/inside.py", packet=packet) == ([], []), packet

    # A blank rationale is an error wherever the file is.
    for file in ("src/inside.py", "not/in/packet.py"):
        for rationale in ("", "   "):
            assert check(file, rationale)[0] == ["proposed_edits[0].rationale must be a nonblank string"]
