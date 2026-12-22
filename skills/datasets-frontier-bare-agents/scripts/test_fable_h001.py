"""H001: a usage-limit message with no word between 'your' and 'limit' must count as a limit. No claude call."""
import json

import bare


def test_h001_hit_your_limit_without_word():
    text = "You've hit your limit \u00b7 resets 3pm (Europe/Berlin)"
    # on stderr
    assert bare.limit_hit(text, "")
    # in the CLI's error result on stdout
    out = json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": text})
    assert bare.limit_hit("", out)
    # the wording that already matched still does
    assert bare.limit_hit("You've hit your session limit \u00b7 resets 3pm", "")
    # an ordinary failure is still not a limit
    plain = json.dumps({"type": "result", "is_error": True, "result": "file not found"})
    assert not bare.limit_hit("boom", plain)
