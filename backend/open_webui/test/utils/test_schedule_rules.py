import pytest

from open_webui.utils.schedule_rules import (
    SCHEDULE_HELP,
    canonical_schedule,
    clean_job_fields,
    parse_schedule,
    runs_on,
)


def job(**changes):
    fields = {
        "title": "Morning", "chat_id": "c1", "model_id": "m1", "prompt": "Good morning",
        "schedule": "daily", "hour": 7, "minute": 30, "enabled": True,
    }
    return {**fields, **changes}


def test_parse_schedule_words_and_day_lists():
    assert parse_schedule("daily") == frozenset(range(7))
    assert parse_schedule("weekdays") == frozenset(range(5))
    assert parse_schedule("WEEKENDS ") == frozenset({5, 6})
    assert parse_schedule("0,2,4") == frozenset({0, 2, 4})
    assert parse_schedule(" 0 , 2 ") == frozenset({0, 2})


@pytest.mark.parametrize("bad", ["", " ", "7", "-1", "0,,2", "0,", "mon", "mon,wed", "1.5", "12", None, 3])
def test_parse_schedule_refuses_anything_else(bad):
    with pytest.raises(ValueError, match=SCHEDULE_HELP):
        parse_schedule(bad)


def test_canonical_schedule_is_one_spelling():
    assert canonical_schedule(" Weekdays ") == "weekdays"
    assert canonical_schedule("4,0,2,0") == "0,2,4"
    assert canonical_schedule("0, 2,4") == "0,2,4"
    # A day list stays a day list, so the editor reopens it the way it was saved.
    assert canonical_schedule("0,1,2,3,4") == "0,1,2,3,4"


def test_runs_on_matches_the_days():
    assert all(runs_on("daily", day) for day in range(7))
    assert runs_on("weekdays", 4) and not runs_on("weekdays", 5)
    assert runs_on("weekends", 6) and not runs_on("weekends", 0)
    assert runs_on("0,2,4", 2) and not runs_on("0,2,4", 3)
    assert runs_on(" Daily ", 3)


def test_runs_on_is_as_forgiving_as_it_always_was():
    # Rows saved before the form was checked keep firing on the same days.
    assert runs_on("0, 7", 0) and not runs_on("0, 7", 1)
    assert not runs_on("junk", 0)
    assert not runs_on("0,,2", 0)
    assert not runs_on("", 0)


def test_clean_job_fields_tidies_title_and_schedule_only():
    cleaned = clean_job_fields(job(title="  Morning  ", schedule=" 2,0 ", prompt="  Hi there \n"))
    assert cleaned["title"] == "Morning" and cleaned["schedule"] == "0,2"
    assert cleaned["prompt"] == "  Hi there \n"
    assert cleaned == job(title="Morning", schedule="0,2", prompt="  Hi there \n")
    assert clean_job_fields(job(hour=0, minute=0)) == job(hour=0, minute=0)
    assert clean_job_fields(job(hour=23, minute=59)) == job(hour=23, minute=59)


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"title": "   "}, "Give the job a title"),
        ({"title": "x" * 501}, "The title is too long (500 characters at most)"),
        ({"prompt": " \n "}, "Write the message the job should send"),
        ({"prompt": "x" * 100_001}, "The message is too long (100,000 characters at most)"),
        ({"chat_id": ""}, "Choose a chat"),
        ({"model_id": " "}, "Choose a model"),
        ({"hour": 24}, "The hour must be a whole number from 0 to 23"),
        ({"hour": -1}, "The hour must be a whole number from 0 to 23"),
        ({"hour": None}, "The hour must be a whole number from 0 to 23"),
        ({"minute": 60}, "The minute must be a whole number from 0 to 59"),
        ({"minute": -1}, "The minute must be a whole number from 0 to 59"),
        ({"schedule": "7"}, SCHEDULE_HELP),
        ({"schedule": "0,,2"}, SCHEDULE_HELP),
        ({"schedule": ""}, SCHEDULE_HELP),
    ],
)
def test_clean_job_fields_says_what_is_wrong(changes, message):
    with pytest.raises(ValueError) as error:
        clean_job_fields(job(**changes))
    assert str(error.value) == message
