"""The Memories browser's routes. Every store here is a temporary file."""

import asyncio
import sqlite3

import pytest
from fastapi import HTTPException

from open_webui.routers import memory_browser


def refusal(error):
    """The HTTP answer _run gives when the store call raises `error`."""

    def fails():
        raise error

    with pytest.raises(HTTPException) as caught:
        asyncio.run(memory_browser._run(fails))
    return caught.value


@pytest.mark.parametrize(
    "error, status",
    [
        (FileNotFoundError("No memory database at /nowhere.db"), 503),
        (ValueError("Choose a date range to delete"), 400),
        (sqlite3.OperationalError("database is locked"), 503),
        (sqlite3.DatabaseError("file is not a database"), 500),
        (PermissionError(13, "Permission denied"), 503),
        (KeyError("total"), 500),
    ],
)
def test_every_store_error_becomes_an_answer_with_a_sentence(error, status):
    answer = refusal(error)
    assert answer.status_code == status
    assert isinstance(answer.detail, str) and answer.detail.strip()


def test_the_sentence_says_what_went_wrong():
    assert refusal(FileNotFoundError("No memory database at /nowhere.db")).detail == (
        "No memory database at /nowhere.db"
    )
    assert refusal(ValueError("Choose a date range to delete")).detail == (
        "Choose a date range to delete"
    )
    assert "database is locked" in refusal(sqlite3.OperationalError("database is locked")).detail
    assert "KeyError" in refusal(KeyError("total")).detail


def test_a_result_is_passed_through():
    assert asyncio.run(memory_browser._run(lambda a, b=0: a + b, 2, b=3)) == 5
