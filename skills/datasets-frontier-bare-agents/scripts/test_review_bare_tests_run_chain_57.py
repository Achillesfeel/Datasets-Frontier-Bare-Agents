"""Offline tests for review item C269: the name pattern test_run_chain.py uses on the shipped scripts.
Run with: python -m pytest -q test_review_bare_tests_run_chain_57.py
"""
import pytest

from test_run_chain import PERSON


@pytest.mark.parametrize("line", [
    '__author__ = "Ada Lovelace"',
    "author = 'Ada'",
    'owner: "Ada"',
    "# Author: Ada",
    "OWNER=Ada",
    "owner = Ada",
])
def test_c269_a_name_in_a_usual_python_form_passes_the_person_check(line):
    assert PERSON.search(line)


@pytest.mark.parametrize("line", [
    "- For the owner: anything an edit cannot do, and anything that needs the owner's yes.",
    'author = ""',
    "the owner decides; coauthors: none",
])
def test_c269_prose_and_empty_values_are_not_taken_for_a_name(line):
    # The name keeps its case rule: with the whole pattern case-blind, run_chain.py's own "the owner: anything" fails.
    assert not PERSON.search(line)
