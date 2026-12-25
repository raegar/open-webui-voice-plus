"""What a scheduled job's fields may hold, and which days a schedule covers.

Kept free of Open WebUI imports so it can be tested on its own.
"""

KEYWORDS = {
    "daily": frozenset(range(7)),
    "weekdays": frozenset(range(5)),
    "weekends": frozenset({5, 6}),
}

TITLE_MAX = 500
PROMPT_MAX = 100_000
ID_MAX = 500

SCHEDULE_HELP = "Choose daily, weekdays, weekends or at least one day"


def parse_schedule(text: str) -> frozenset[int]:
    """The weekdays (Monday is 0) a schedule covers. ValueError if it is not one
    of the three words or a comma-separated list of day numbers 0 to 6."""
    if not isinstance(text, str):
        raise ValueError(SCHEDULE_HELP)
    schedule = text.strip().lower()
    if schedule in KEYWORDS:
        return KEYWORDS[schedule]
    days = set()
    for item in schedule.split(","):
        item = item.strip()
        if len(item) != 1 or item not in "0123456":
            raise ValueError(SCHEDULE_HELP)
        days.add(int(item))
    return frozenset(days)


def canonical_schedule(text: str) -> str:
    """The one spelling a schedule is stored in: the word as it is, or the day
    numbers sorted, without repeats or spaces."""
    days = parse_schedule(text)
    schedule = text.strip().lower()
    if schedule in KEYWORDS:
        return schedule
    return ",".join(str(day) for day in sorted(days))


def runs_on(schedule: str, weekday: int) -> bool:
    """Whether a stored schedule fires on this weekday.

    Deliberately as forgiving as it has always been (a day number outside 0-6
    is ignored rather than refused), so no job saved before the form was
    checked changes the days it fires on.
    """
    schedule = schedule.lower().strip()
    if schedule == "daily":
        return True
    if schedule == "weekdays":
        return weekday < 5
    if schedule == "weekends":
        return weekday >= 5
    try:
        return weekday in {int(d.strip()) for d in schedule.split(",")}
    except ValueError:
        return False


def _whole_number(value, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def clean_job_fields(fields: dict) -> dict:
    """Return a job's fields tidied for saving, or raise ValueError with a
    sentence the page can show as it is."""
    title = fields.get("title")
    title = title.strip() if isinstance(title, str) else ""
    if not title:
        raise ValueError("Give the job a title")
    if len(title) > TITLE_MAX:
        raise ValueError(f"The title is too long ({TITLE_MAX} characters at most)")

    prompt = fields.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("Write the message the job should send")
    if len(prompt) > PROMPT_MAX:
        raise ValueError(f"The message is too long ({PROMPT_MAX:,} characters at most)")

    for key, what in (("chat_id", "chat"), ("model_id", "model")):
        value = fields.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > ID_MAX:
            raise ValueError(f"Choose a {what}")

    if not _whole_number(fields.get("hour"), 0, 23):
        raise ValueError("The hour must be a whole number from 0 to 23")
    if not _whole_number(fields.get("minute"), 0, 59):
        raise ValueError("The minute must be a whole number from 0 to 59")

    # The prompt is stored exactly as written: it is what the model is sent.
    return {**fields, "title": title, "schedule": canonical_schedule(fields.get("schedule"))}
