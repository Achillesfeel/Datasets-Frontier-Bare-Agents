"""Review slice bare-code-score-04: benchmarks/score.py recounts. Offline, no model."""
from itertools import product
import json
from pathlib import Path
import runpy
import shutil

SCORE = Path(__file__).resolve().parents[3] / "benchmarks" / "score.py"


def _rows(cases):
    return [
        {"case": case, "stage": stage, "model": model, "label": label, "rep": rep,
         "valid": True, "correct": True, "alive": label == "good",
         "exact_proof": False, "trace": False}
        for case, stage, model, label, rep in product(
            cases, ("review", "challenge"), ("H", "S", "O"), ("good", "bad"), range(1, 4))
    ]


def _score(tmp_path, capsys, cases, rows):
    # score.py reads its inputs from its own folder, so run a copy beside made-up inputs.
    script = tmp_path / "score.py"
    shutil.copyfile(SCORE, script)
    (tmp_path / "pairs.json").write_text(json.dumps([{"id": c} for c in cases]), encoding="utf-8")
    (tmp_path / "review-counts.json").write_text(json.dumps(rows), encoding="utf-8")
    runpy.run_path(str(script))["main"]()
    out = {}
    for line in capsys.readouterr().out.splitlines():
        stage, _, report = line.partition(" ")
        if stage in ("review", "challenge"):
            out[stage] = json.loads(report)
    return out


def test_c033_ninth_complete_pair_is_scored_not_called_incomplete(tmp_path, capsys):
    cases = [f"case{i}" for i in range(9)]
    rows = _rows(cases)
    print("PROOF_REACHED_C033", flush=True)
    out = _score(tmp_path, capsys, cases, rows)
    # 9 cases x 3 models x 3 repeats for each label.
    assert out["review"]["each_label"] == 81
    assert out["challenge"]["accepted_good"] == 81


def test_c033_missing_row_is_still_refused(tmp_path, capsys):
    cases = [f"case{i}" for i in range(9)]
    try:
        _score(tmp_path, capsys, cases, _rows(cases)[:-1])
    except ValueError as error:
        assert "Incomplete or repeated" in str(error)
    else:
        raise AssertionError("a missing assignment was scored")


def test_c034_invalid_row_that_reads_alive_is_not_counted_as_an_accept(tmp_path, capsys):
    cases = [f"case{i}" for i in range(8)]
    rows = _rows(cases)
    for label in ("good", "bad"):
        row = next(r for r in rows if r["stage"] == "review" and r["label"] == label)
        row.update(valid=False, correct=False, alive=True)
    out = _score(tmp_path, capsys, cases, rows)
    print("PROOF_REACHED_C034", flush=True)
    review = out["review"]
    assert review["invalid"] == 2
    assert review["accepted_good"] == 71
    assert review["accepted_bad"] == 0
    assert (review["accepted_good"] + review["accepted_bad"] + review["rejected_bad"]
            + review["invalid"]) == 2 * review["each_label"]
