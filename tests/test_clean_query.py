"""Regression tests for clean_query's expanded_queries parsing."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "customnerd-backend"))

from clean_query import clean_query


def test_expanded_queries_as_a_string_is_one_query_not_its_characters():
    # A model that returns one query as a bare string instead of a list must not
    # turn into a search per character.
    assert clean_query(['{"expanded_queries": "diabetes treatment"}']) == ["diabetes treatment"]


def test_expanded_queries_list_still_parses():
    assert clean_query(['{"expanded_queries": ["diabetes treatment", "insulin dosing"]}']) == [
        "diabetes treatment",
        "insulin dosing",
    ]


def test_non_string_expanded_queries_entries_are_skipped():
    assert clean_query(['{"expanded_queries": ["diabetes treatment", 123, null, "insulin dosing"]}']) == [
        "diabetes treatment",
        "insulin dosing",
    ]
