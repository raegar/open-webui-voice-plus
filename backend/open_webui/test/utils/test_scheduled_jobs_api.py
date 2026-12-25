"""The scheduled-jobs table and its routes, on the test container's own empty
database. The routes are called directly, with the chat lookup faked."""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from open_webui.models.scheduled_jobs import (
    ScheduledJobEnabledForm,
    ScheduledJobForm,
    ScheduledJobs,
)
from open_webui.routers import scheduled_jobs as r
from open_webui.utils import scheduler


def form(**changes):
    fields = {
        "title": "Morning", "chat_id": "c1", "model_id": "m1", "prompt": "Good morning",
        "schedule": "daily", "hour": 7, "minute": 30,
    }
    return ScheduledJobForm(**{**fields, **changes})


@pytest.fixture
def user():
    return SimpleNamespace(id=f"user-{uuid4()}")


@pytest.fixture
def chats(monkeypatch):
    """Chat ids the caller owns; anything else is not found."""
    owned = {"c1"}
    monkeypatch.setattr(
        r,
        "Chats",
        SimpleNamespace(
            get_chat_by_id_and_user_id=lambda chat_id, user_id: (
                SimpleNamespace(id=chat_id) if chat_id in owned else None
            )
        ),
    )
    return owned


# --- the table ---


def test_table_round_trip(user):
    job = ScheduledJobs.create(user.id, form())
    assert job.enabled and job.last_run_at is None
    assert [j.id for j in ScheduledJobs.get_by_user_id(user.id)] == [job.id]
    assert ScheduledJobs.get_by_id(job.id) == job

    updated = ScheduledJobs.update(job.id, form(title="Evening", hour=19))
    assert updated.title == "Evening" and updated.hour == 19 and updated.id == job.id

    ScheduledJobs.set_last_run(job.id)
    assert ScheduledJobs.get_by_id(job.id).last_run_at is not None

    assert ScheduledJobs.delete(job.id) is True
    assert ScheduledJobs.get_by_id(job.id) is None
    assert ScheduledJobs.delete(job.id) is False


def test_due_jobs_match_time_day_and_the_enabled_switch(user):
    # An odd minute nothing else in this database uses.
    weekdays = ScheduledJobs.create(user.id, form(schedule="weekdays", hour=3, minute=17))
    off = ScheduledJobs.create(user.id, form(hour=3, minute=17, enabled=False))
    other_time = ScheduledJobs.create(user.id, form(hour=3, minute=18))
    mine = {weekdays.id, off.id, other_time.id}

    def due(hour, minute, weekday):
        return {j.id for j in ScheduledJobs.get_due_jobs(hour, minute, weekday)} & mine

    assert due(3, 17, 0) == {weekdays.id}
    assert due(3, 17, 5) == set()
    assert due(3, 18, 5) == {other_time.id}
    assert due(4, 17, 0) == set()


def test_set_enabled_changes_nothing_else(user):
    job = ScheduledJobs.create(user.id, form(schedule="0,2"))
    off = ScheduledJobs.set_enabled(job.id, False)
    assert off.enabled is False
    keep = {"enabled", "updated_at"}
    assert off.model_dump(exclude=keep) == job.model_dump(exclude=keep)
    assert ScheduledJobs.set_enabled(job.id, True).enabled is True
    assert ScheduledJobs.set_enabled("no-such-job", True) is None


# --- the routes ---


@pytest.mark.anyio
async def test_create_tidies_and_stores_the_job(user, chats):
    job = await r.create_scheduled_job(form(title="  Morning ", schedule=" 2,0 "), user)
    assert job.title == "Morning" and job.schedule == "0,2" and job.user_id == user.id
    assert [j.id for j in await r.list_scheduled_jobs(user)] == [job.id]


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"hour": 24}, "The hour must be a whole number from 0 to 23"),
        ({"minute": 60}, "The minute must be a whole number from 0 to 59"),
        ({"minute": -1}, "The minute must be a whole number from 0 to 59"),
        ({"title": "  "}, "Give the job a title"),
        ({"schedule": "7"}, "Choose daily, weekdays, weekends or at least one day"),
        ({"schedule": "0,,2"}, "Choose daily, weekdays, weekends or at least one day"),
        ({"chat_id": "not-mine"}, "The chosen chat was not found"),
    ],
)
@pytest.mark.anyio
async def test_create_refuses_with_a_plain_sentence(user, chats, changes, message):
    with pytest.raises(HTTPException) as error:
        await r.create_scheduled_job(form(**changes), user)
    assert error.value.status_code == 400 and error.value.detail == message
    assert await r.list_scheduled_jobs(user) == []


@pytest.mark.anyio
async def test_update_checks_the_chat_only_when_it_changes(user, chats):
    job = await r.create_scheduled_job(form(), user)
    chats.clear()  # the job's chat has since been deleted

    updated = await r.update_scheduled_job(job.id, form(title="Renamed", enabled=False), user)
    assert updated.title == "Renamed" and updated.enabled is False

    with pytest.raises(HTTPException) as error:
        await r.update_scheduled_job(job.id, form(chat_id="not-mine"), user)
    assert error.value.status_code == 400
    assert ScheduledJobs.get_by_id(job.id).chat_id == "c1"

    with pytest.raises(HTTPException) as error:
        await r.update_scheduled_job(job.id, form(hour=99), user)
    assert error.value.status_code == 400
    assert ScheduledJobs.get_by_id(job.id).hour == 7


@pytest.mark.anyio
async def test_another_users_job_is_not_found(user, chats):
    job = await r.create_scheduled_job(form(), user)
    stranger = SimpleNamespace(id=f"user-{uuid4()}")
    request = SimpleNamespace(app=SimpleNamespace())
    calls = [
        r.get_scheduled_job(job.id, stranger),
        r.update_scheduled_job(job.id, form(), stranger),
        r.delete_scheduled_job(job.id, stranger),
        r.run_scheduled_job_now(request, job.id, stranger),
        r.set_scheduled_job_enabled(job.id, ScheduledJobEnabledForm(enabled=False), stranger),
    ]
    for call in calls:
        with pytest.raises(HTTPException) as error:
            await call
        assert error.value.status_code == 404
    assert ScheduledJobs.get_by_id(job.id) == job


@pytest.mark.anyio
async def test_a_job_saved_before_the_checks_can_still_be_switched_off(user, chats):
    # Straight into the table, as rows written before the form was checked were.
    job = ScheduledJobs.create(user.id, form(hour=24, schedule="0, 7"))
    with pytest.raises(HTTPException):
        await r.update_scheduled_job(job.id, form(hour=24, schedule="0, 7", enabled=False), user)
    off = await r.set_scheduled_job_enabled(job.id, ScheduledJobEnabledForm(enabled=False), user)
    assert off.enabled is False and off.hour == 24 and off.schedule == "0, 7"


@pytest.mark.anyio
async def test_run_now_refuses_while_the_job_is_running(user, chats, monkeypatch):
    job = await r.create_scheduled_job(form(), user)
    release, started = asyncio.Event(), []

    async def slow_run(app, running_job):
        started.append(running_job.id)
        await release.wait()

    monkeypatch.setattr(scheduler, "run_scheduled_job", slow_run)
    request = SimpleNamespace(app=SimpleNamespace())

    assert await r.run_scheduled_job_now(request, job.id, user) == {
        "ok": True, "message": "Job triggered",
    }
    with pytest.raises(HTTPException) as error:
        await r.run_scheduled_job_now(request, job.id, user)
    assert error.value.status_code == 409 and error.value.detail == "This job is already running"

    release.set()
    await asyncio.gather(*scheduler._tasks)
    await asyncio.sleep(0)  # let the done callbacks run
    assert started == [job.id]
    assert job.id not in scheduler._running and not scheduler._tasks

    release.clear()
    assert (await r.run_scheduled_job_now(request, job.id, user))["ok"] is True
    release.set()
    await asyncio.gather(*scheduler._tasks)
