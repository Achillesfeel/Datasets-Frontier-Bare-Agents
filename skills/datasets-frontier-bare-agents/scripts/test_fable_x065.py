import unicodedata

import workflow


def test_x065_composed_reply_matches_decomposed_file_name():
    listed = unicodedata.normalize("NFD", "caf\u00e9.py")
    composed = unicodedata.normalize("NFC", listed)
    assert listed != composed  # Same name to a reader, different strings.
    files = {listed: b"x = 1\nreturn x\n"}
    reply = dict(
        status="clear",
        input=1,
        expected=1,
        observed=1,
        file=composed,
        line=2,
        quote="return x",
        reason="traced the hardest case",
    )
    # Before the fix this raised ValueError("incomplete challenge evidence").
    assert workflow.evidence(reply, files) is True
