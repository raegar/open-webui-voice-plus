"""The Memories browser's routes. Every store here is a temporary file."""

import asyncio
import sqlite3

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from open_webui.routers import memory_browser
from open_webui.utils.auth import get_admin_user

# The four-memory temporary store the store's own tests use.
from test_memory_store import store  # noqa: F401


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


def test_every_route_is_admin_only():
    # The store has no user ids, so nothing in it can be scoped to the caller.
    assert len(memory_browser.router.routes) == 5
    for route in memory_browser.router.routes:
        assert any(
            dependency.call is get_admin_user for dependency in route.dependant.dependencies
        ), route.path


@pytest.fixture
def client(store, monkeypatch):  # noqa: F811
    """The routes over the temporary store, signed in as an admin, with no chats
    and no character library behind them (the app database is never read)."""
    monkeypatch.setenv("MEMORY_BROWSER_DB", store.path)
    monkeypatch.setattr(memory_browser, "load_owui_sources", lambda: ({}, {}, []))
    app = FastAPI()
    app.include_router(memory_browser.router)
    app.dependency_overrides[get_admin_user] = lambda: object()
    with TestClient(app) as test_client:
        yield test_client


def total(client):
    return client.get("/messages").json()["total"]


def test_summary_links_new_memories_and_counts(client):
    answer = client.get("/summary")
    assert answer.status_code == 200
    body = answer.json()
    assert (body["total"], body["recorded"], body["imported"]) == (4, 3, 1)
    assert body["linked"] == 4
    assert body["unindexed"] == 0
    # Nothing new on the second visit.
    assert client.get("/summary").json()["linked"] == 0


def test_relink_answers_with_the_summary(client):
    client.get("/summary")
    answer = client.post("/characters/relink")
    assert answer.status_code == 200
    assert (answer.json()["linked"], answer.json()["total"]) == (4, 4)


def test_a_missing_store_is_a_503_with_a_sentence(client, monkeypatch, tmp_path):
    monkeypatch.setenv("MEMORY_BROWSER_DB", str(tmp_path / "nowhere.db"))
    for answer in (client.get("/summary"), client.get("/messages")):
        assert answer.status_code == 503
        assert "nowhere.db" in answer.json()["detail"]


def test_a_file_that_is_not_the_store_is_an_answer_not_a_crash(client, monkeypatch, tmp_path):
    # SQLite opens an empty file as a database with no tables.
    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    monkeypatch.setenv("MEMORY_BROWSER_DB", str(empty))
    answer = client.get("/messages")
    assert answer.status_code == 503
    assert "no such table" in answer.json()["detail"]


def test_listing_filters_and_refuses_bad_input_with_a_sentence(client):
    listed = client.get("/messages", params={"q": "harbour", "order": "oldest"})
    assert listed.status_code == 200
    assert [item["message_id"] for item in listed.json()["items"]] == ["m3", "m4"]
    # An empty date is no date.
    assert client.get("/messages", params={"since": "", "until": ""}).json()["total"] == 4

    bad_date = client.get("/messages", params={"since": "nope"})
    assert bad_date.status_code == 400
    assert isinstance(bad_date.json()["detail"], str)

    long_search = client.get("/messages", params={"q": " ".join(["harbour"] * 51)})
    assert long_search.status_code == 400
    assert long_search.json()["detail"] == "Search for at most 50 words at a time"


def test_delete_removes_the_named_memories(client):
    answer = client.post("/delete", json={"ids": ["m1", "missing"]})
    assert answer.status_code == 200
    assert answer.json()["deleted"] == 1
    assert total(client) == 3


def test_delete_refuses_more_than_the_bulk_limit_and_an_empty_list(client):
    too_many = client.post("/delete", json={"ids": [f"x{i}" for i in range(501)]})
    assert too_many.status_code == 422
    assert client.post("/delete", json={"ids": []}).status_code == 422
    assert total(client) == 4


def test_a_range_delete_needs_dates_and_the_count_that_was_confirmed(client):
    no_dates = client.post("/delete-range", json={"expected": 4})
    assert no_dates.status_code == 400
    assert no_dates.json()["detail"] == "Choose a date range to delete"

    # Empty strings, as the page sends for dates left blank, are no dates either.
    blank = client.post("/delete-range", json={"expected": 4, "since": "", "until": ""})
    assert blank.status_code == 400

    wrong_count = client.post(
        "/delete-range", json={"expected": 1, "since": "2026-09-01", "until": "2026-09-01"}
    )
    assert wrong_count.status_code == 400
    assert "2 memories match now, not the 1" in wrong_count.json()["detail"]
    assert total(client) == 4

    done = client.post(
        "/delete-range", json={"expected": 2, "since": "2026-09-01", "until": "2026-09-01"}
    )
    assert done.status_code == 200
    assert done.json()["deleted"] == 2
    assert total(client) == 2
