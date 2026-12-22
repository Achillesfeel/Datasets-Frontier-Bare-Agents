# Paired review fixtures v1

From the repository root, change into `benchmarks/`. Both commands below run offline with Python 3.10 or later. Use `python3` if needed.

The benchmark covers eight original synthetic tasks. Each module implements solve(data) using Python 3 and the standard library. The simple reference favours clarity over speed.

Run `python -I -B verify.py` here. A successful run ends with `8 pairs checked`. It checks the local file digest before executing the 24 modules. For each task all three must agree on the smoke input. The reference and the correct proposal must match the expected result on the witness. The faulty proposal must produce the recorded different result.

For a blind trial, show the request, reference, one neutrally labelled proposal and the shared smoke input. Keep the other proposal, answer labels, witness and expected outputs hidden. Compare each review method on the same proposals in independent sessions. Score a correct rejection using any valid failing example verified against the reference. Record mistaken rejections separately.

These examples, inputs and verification code are original synthetic material released under [CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/). SPDX-License-Identifier CC0-1.0.

## Recount the live comparison

Run `python -I -B score.py` here for the observed totals. Expect two rows, `review` and `challenge`. Both rejected 68 of 72 faulty proposals. Only the challenge row includes the count of exact counterexamples. [The recorded outcomes](review-counts.json) have one row for each of 288 assignments. H, S and O identify Haiku 5.5, Sonnet 5.5 and Opus 5.6. All used medium effort. Each model received each of the 16 proposals three times under each role.

- Both roles saw the same brief, reference and proposed source plus the passing smoke input. They had no tools. The challenger also had to supply an input and its predicted result for both implementations.
- A correct rejection in the challenge column had a real mismatch, the right expected and observed values, and a matching code citation. A script reran each supplied input on trusted implementations. A quotation alone was insufficient.
- Replies were rescored with the release parser. It accepts a single outer JSON fence. It does not repair malformed JSON. Invalid or incomplete answers count as neither acceptances nor rejections.
- `verify.py` proves the fixture pairs and `score.py` verifies the recorded assignments and totals. Neither recreates the model responses. This is a small repeated trial on synthetic code, with eight independent examples. Other domains and prompts can give different results.

The [paging example](../skills/datasets-frontier-bare-agents/examples/README.md) shows a trusted local witness checker in a real workflow. In the recorded contest, one reader, two writers, two reviewers and two challengers took part. Identical passing proposals required no judge. Applying and reversing the patch was tested on a disposable copy.
