import os

import pytest

import workflow


def test_x056_link_message_names_resolved_path(tmp_path, monkeypatch):
    # Simulate macOS, where /tmp is a link to /private/tmp, without needing a real symlink.
    link = os.path.abspath(tmp_path / "tmp")
    target = os.path.abspath(tmp_path / "private" / "tmp")

    def fake_resolve(self, strict=False):
        text = os.path.abspath(self)
        if text == link or text.startswith(link + os.sep):
            text = target + text[len(link):]
        return type(self)(text)

    monkeypatch.setattr(workflow.Path, "resolve", fake_resolve)

    # A path with no link in it is still accepted unchanged.
    plain = os.path.join(target, "bare-out")
    assert str(workflow.checked_directory(tmp_path, plain)) == plain

    # A path through the link is still refused, and the message now says what to write instead.
    with pytest.raises(Exception) as caught:
        workflow.checked_directory(tmp_path, os.path.join(link, "bare-out"))
    message = str(caught.value)
    assert "root and output must not traverse links" in message
    assert os.path.join(target, "bare-out") in message, message
