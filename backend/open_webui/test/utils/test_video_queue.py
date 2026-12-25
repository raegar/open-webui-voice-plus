"""The generation queue must run one job at a time, in submission order.

There is a single ComfyUI behind the studio, so overlap is the failure that matters:
before the queue existed a second submission raced the first and usually died against
the request timeout while it sat behind the other one in ComfyUI's own queue.

Each test drives its own event loop rather than using pytest-asyncio, which is not
installed in the runtime image.
"""

import asyncio
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from open_webui.routers import videos


@pytest.fixture(autouse=True)
def clean_queue_state():
    """Give each test an empty job table, a fresh queue, and no worker.

    The queue is replaced rather than drained because an asyncio.Queue binds to the
    loop that first uses it, and every test runs on a loop of its own.
    """
    videos.VIDEO_GENERATION_JOBS.clear()
    videos.VIDEO_GENERATION_QUEUE = asyncio.Queue()
    videos.VIDEO_GENERATION_WORKER = None
    yield
    videos.VIDEO_GENERATION_JOBS.clear()
    videos.VIDEO_GENERATION_WORKER = None


class FakeUser:
    id = "user-1"


def submit(job_id, prompt="a clip"):
    """Put a job on the table exactly as the create endpoint does, minus HTTP."""
    now = time.time()
    videos.VIDEO_GENERATION_JOBS[job_id] = {
        "user_id": FakeUser.id,
        "status": "queued",
        "created_at": now,
        "updated_at": now,
        "result": None,
        "error": None,
        "label": prompt,
        "request": object(),
        "form_data": object(),
        "user": FakeUser(),
    }


def drain(job_ids, timeout=5.0):
    """Enqueue the ids, run the worker, and return once none of them are active."""

    async def _run():
        videos._ensure_video_generation_worker()
        for job_id in job_ids:
            await videos.VIDEO_GENERATION_QUEUE.put(job_id)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if all(
                videos.VIDEO_GENERATION_JOBS[j]["status"]
                not in videos.VIDEO_JOB_ACTIVE_STATES
                for j in job_ids
            ):
                break
            await asyncio.sleep(0.01)
        else:
            raise AssertionError("queue did not drain")
        worker = videos.VIDEO_GENERATION_WORKER
        if worker is not None and not worker.done():
            worker.cancel()
            try:
                await worker
            except asyncio.CancelledError:
                pass

    asyncio.run(_run())


def stub_generation(monkeypatch, fake_generate):
    monkeypatch.setattr(videos, "video_generations", fake_generate)
    # Resolving a regeneration prompt reaches the database, which these tests do not have.
    monkeypatch.setattr(videos, "_resolve_regeneration_prompt", lambda *a, **k: None)


def test_jobs_run_one_at_a_time_in_order(monkeypatch):
    spans = []
    live = 0

    async def fake_generate(request, form_data, metadata=None, user=None):
        nonlocal live
        live += 1
        # The whole point of the queue: never two generations in flight at once.
        assert live == 1, "two generations overlapped"
        start = time.monotonic()
        await asyncio.sleep(0.05)
        live -= 1
        spans.append((start, time.monotonic()))
        return [{"url": "/x.mp4"}]

    stub_generation(monkeypatch, fake_generate)

    ids = ["job-a", "job-b", "job-c"]
    for job_id in ids:
        submit(job_id)

    drain(ids)

    assert [videos.VIDEO_GENERATION_JOBS[j]["status"] for j in ids] == ["completed"] * 3
    assert len(spans) == 3
    for earlier, later in zip(spans, spans[1:]):
        assert earlier[1] <= later[0], "generation spans overlapped"


def test_queue_positions_count_jobs_ahead():
    submit("job-a")
    submit("job-b")
    submit("job-c")
    # Nothing running yet, so position is simply submission order.
    assert videos._jobs_ahead("job-a") == 0
    assert videos._jobs_ahead("job-b") == 1
    assert videos._jobs_ahead("job-c") == 2

    videos.VIDEO_GENERATION_JOBS["job-a"]["status"] = "running"
    assert videos._jobs_ahead("job-a") == 0
    assert videos._jobs_ahead("job-b") == 1

    # A finished job stops counting against the ones behind it.
    videos.VIDEO_GENERATION_JOBS["job-a"]["status"] = "completed"
    assert videos._jobs_ahead("job-a") is None
    assert videos._jobs_ahead("job-b") == 0
    assert videos._jobs_ahead("job-c") == 1


def test_cancelled_job_is_skipped_and_does_not_block(monkeypatch):
    ran = []

    async def fake_generate(request, form_data, metadata=None, user=None):
        ran.append(True)
        return [{"url": "/x.mp4"}]

    stub_generation(monkeypatch, fake_generate)

    submit("job-a")
    submit("job-b")
    # Cancelled before the worker reaches it, exactly as the endpoint leaves it.
    videos.VIDEO_GENERATION_JOBS["job-a"]["status"] = "cancelled"
    videos._release_job_inputs(videos.VIDEO_GENERATION_JOBS["job-a"])

    drain(["job-a", "job-b"])

    assert videos.VIDEO_GENERATION_JOBS["job-a"]["status"] == "cancelled"
    assert videos.VIDEO_GENERATION_JOBS["job-b"]["status"] == "completed"
    # The cancelled one never reached ComfyUI, and the one behind it still ran.
    assert len(ran) == 1


def test_failure_does_not_stop_the_queue(monkeypatch):
    calls = []

    async def fake_generate(request, form_data, metadata=None, user=None):
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError("comfy exploded")
        return [{"url": "/x.mp4"}]

    stub_generation(monkeypatch, fake_generate)

    submit("job-a")
    submit("job-b")
    drain(["job-a", "job-b"])

    assert videos.VIDEO_GENERATION_JOBS["job-a"]["status"] == "failed"
    assert "comfy exploded" in videos.VIDEO_GENERATION_JOBS["job-a"]["error"]
    # The queue keeps going rather than wedging on the first failure.
    assert videos.VIDEO_GENERATION_JOBS["job-b"]["status"] == "completed"


def test_finished_jobs_release_their_payload(monkeypatch):
    async def fake_generate(request, form_data, metadata=None, user=None):
        return [{"url": "/x.mp4"}]

    stub_generation(monkeypatch, fake_generate)

    submit("job-a")
    drain(["job-a"])

    job = videos.VIDEO_GENERATION_JOBS["job-a"]
    # Reference images travel as data URLs and run to tens of megabytes, so a
    # finished job must not keep the submitted payload alive.
    assert "form_data" not in job
    assert "request" not in job
    assert "user" not in job


def run(scenario):
    """Run a test coroutine on its own loop, then stop the worker it started."""

    async def _run():
        try:
            return await scenario()
        finally:
            worker = videos.VIDEO_GENERATION_WORKER
            if worker is not None and not worker.done():
                worker.cancel()
                try:
                    await worker
                except asyncio.CancelledError:
                    pass

    return asyncio.run(_run())


async def settle(*job_ids, timeout=5.0):
    """Wait until none of the jobs is waiting or running."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if all(
            videos.VIDEO_GENERATION_JOBS[j]["status"] not in videos.VIDEO_JOB_ACTIVE_STATES
            for j in job_ids
        ):
            return
        await asyncio.sleep(0.01)
    raise AssertionError("queue did not drain")


async def until(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition was never met")


def test_other_comfyui_work_runs_through_the_queue_and_keeps_its_result():
    async def scenario():
        async def runner():
            return {"file_id": "portrait-1"}

        job_id = await videos.enqueue_comfyui_job("user-1", "portrait", "Portrait: Marek", runner)
        await settle(job_id)
        return job_id

    job = videos.VIDEO_GENERATION_JOBS[run(scenario)]
    assert job["status"] == "completed"
    assert job["result"] == {"file_id": "portrait-1"}
    assert (job["kind"], job["label"], job["user_id"]) == ("portrait", "Portrait: Marek", "user-1")
    # The runner closes over its inputs, so it is dropped with the rest of the payload.
    assert "runner" not in job


def test_a_failing_runner_is_recorded_and_the_next_job_still_runs():
    async def scenario():
        async def broken():
            raise RuntimeError("the portrait model is missing")

        async def fine():
            return {"file_id": "portrait-2"}

        first = await videos.enqueue_comfyui_job("user-1", "portrait", "Portrait: Alex", broken)
        second = await videos.enqueue_comfyui_job("user-1", "portrait", "Portrait: Sam", fine)
        await settle(first, second)
        return first, second

    first, second = run(scenario)
    assert videos.VIDEO_GENERATION_JOBS[first]["status"] == "failed"
    assert videos.VIDEO_GENERATION_JOBS[first]["error"] == "the portrait model is missing"
    assert videos.VIDEO_GENERATION_JOBS[second]["status"] == "completed"


def test_a_portrait_and_a_video_never_share_comfyui(monkeypatch):
    live = 0
    order = []

    async def occupy(name):
        nonlocal live
        live += 1
        assert live == 1, "a portrait and a video overlapped"
        await asyncio.sleep(0.03)
        live -= 1
        order.append(name)

    async def fake_generate(request, form_data, metadata=None, user=None):
        await occupy("video")
        return [{"url": "/x.mp4"}]

    stub_generation(monkeypatch, fake_generate)

    async def scenario():
        async def runner():
            await occupy("portrait")
            return {}

        submit("job-a")
        videos._ensure_video_generation_worker()
        await videos.VIDEO_GENERATION_QUEUE.put("job-a")
        portrait = await videos.enqueue_comfyui_job("user-1", "portrait", "Portrait: Sam", runner)
        submit("job-b")
        await videos.VIDEO_GENERATION_QUEUE.put("job-b")
        await settle("job-a", portrait, "job-b")

    run(scenario)
    assert order == ["video", "portrait", "video"]


def studio_request(enabled=True):
    config = SimpleNamespace(ENABLE_VIDEO_GENERATION=enabled, USER_PERMISSIONS={})
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=config)))


def studio_user(user_id="user-1"):
    return SimpleNamespace(id=user_id, role="admin")


def job_form(job_id=None, **fields):
    return videos.CreateVideoJobForm(job_id=job_id or uuid4(), prompt="  a clip  ", **fields)


def answered(coroutine):
    """The status and detail of the HTTP error an endpoint raised."""
    with pytest.raises(HTTPException) as raised:
        run(lambda: coroutine)
    return raised.value.status_code, raised.value.detail


def test_the_studio_only_lists_its_own_waiting_and_running_videos():
    async def runner():
        return {}

    submit("mine-queued")
    submit("mine-done")
    videos.VIDEO_GENERATION_JOBS["mine-done"]["status"] = "completed"
    submit("theirs")
    videos.VIDEO_GENERATION_JOBS["theirs"]["user_id"] = "user-2"
    videos.VIDEO_GENERATION_JOBS["portrait"] = {
        **videos.VIDEO_GENERATION_JOBS["mine-queued"],
        "kind": "portrait",
        "runner": runner,
    }
    listed = run(lambda: videos.list_video_generation_jobs(studio_request(), studio_user()))
    # A portrait is ComfyUI work too, but the studio would adopt it as a video.
    assert [job["job_id"] for job in listed] == ["mine-queued"]
    assert "form_data" not in listed[0] and "request" not in listed[0]


def test_submitting_stores_the_job_and_runs_it(monkeypatch):
    seen = []

    async def fake_generate(request, form_data, metadata=None, user=None):
        seen.append((form_data.prompt, type(form_data).__name__, user.id))
        return [{"url": "/x.mp4"}]

    stub_generation(monkeypatch, fake_generate)
    form = job_form()

    async def scenario():
        created = await videos.create_video_generation_job(studio_request(), form, studio_user())
        await settle(str(form.job_id))
        return created

    created = run(scenario)
    assert (created["job_id"], created["status"], created["position"]) == (
        str(form.job_id),
        "queued",
        0,
    )
    assert created["label"] == "a clip"
    # The job id is the browser's bookkeeping, not part of what is generated.
    assert seen == [("  a clip  ", "CreateVideoForm", "user-1")]
    assert videos.VIDEO_GENERATION_JOBS[str(form.job_id)]["result"] == [{"url": "/x.mp4"}]


def test_submitting_the_same_job_id_twice_queues_it_once(monkeypatch):
    """The studio repeats a submission whose answer it never received."""
    calls = []
    release = None

    async def fake_generate(request, form_data, metadata=None, user=None):
        calls.append(True)
        await release.wait()
        return [{"url": "/x.mp4"}]

    stub_generation(monkeypatch, fake_generate)
    form = job_form()

    async def scenario():
        nonlocal release
        release = asyncio.Event()
        first = await videos.create_video_generation_job(studio_request(), form, studio_user())
        again = await videos.create_video_generation_job(studio_request(), form, studio_user())
        await until(lambda: calls)
        while_running = await videos.create_video_generation_job(
            studio_request(), form, studio_user()
        )
        release.set()
        await settle(str(form.job_id))
        return first, again, while_running

    first, again, while_running = run(scenario)
    assert first["job_id"] == again["job_id"] == while_running["job_id"]
    assert while_running["status"] == "running"
    assert len(calls) == 1
    assert list(videos.VIDEO_GENERATION_JOBS) == [str(form.job_id)]


def test_a_bad_reference_is_refused_before_anything_is_queued(monkeypatch):
    def refuse(form_data, user):
        raise HTTPException(status_code=400, detail="Reference image 1 could not be found")

    monkeypatch.setattr(videos, "_check_reference_files", refuse)
    status = answered(
        videos.create_video_generation_job(studio_request(), job_form(), studio_user())
    )
    assert status == (400, "Reference image 1 could not be found")
    assert videos.VIDEO_GENERATION_JOBS == {}
    assert videos.VIDEO_GENERATION_QUEUE.empty()


def test_another_users_job_does_not_exist_as_far_as_the_caller_can_tell():
    job_id = uuid4()
    submit(str(job_id))
    stranger = studio_user("user-2")
    not_found = (404, "Video generation job not found")
    assert answered(videos.get_video_generation_job(studio_request(), job_id, stranger)) == not_found
    assert (
        answered(videos.cancel_video_generation_job(studio_request(), job_id, stranger))
        == not_found
    )
    assert (
        answered(
            videos.create_video_generation_job(studio_request(), job_form(job_id), stranger)
        )
        == not_found
    )
    assert answered(videos.get_video_generation_job(studio_request(), uuid4(), studio_user())) == (
        not_found
    )
    # The owner is untouched by all of that.
    assert videos.VIDEO_GENERATION_JOBS[str(job_id)]["status"] == "queued"
    owned = run(lambda: videos.get_video_generation_job(studio_request(), job_id, studio_user()))
    assert owned["job_id"] == str(job_id)


def test_cancelling_a_waiting_job_drops_its_payload():
    job_id = uuid4()
    submit(str(job_id))
    cancelled = run(
        lambda: videos.cancel_video_generation_job(studio_request(), job_id, studio_user())
    )
    assert (cancelled["status"], cancelled["position"]) == ("cancelled", None)
    job = videos.VIDEO_GENERATION_JOBS[str(job_id)]
    assert "form_data" not in job and "request" not in job and "user" not in job


def test_a_job_that_is_no_longer_waiting_cannot_be_cancelled():
    for status in ("running", "completed", "failed", "cancelled"):
        job_id = uuid4()
        submit(str(job_id))
        videos.VIDEO_GENERATION_JOBS[str(job_id)]["status"] = status
        assert answered(
            videos.cancel_video_generation_job(studio_request(), job_id, studio_user())
        ) == (409, "Only a generation that is still waiting can be cancelled.")
        assert videos.VIDEO_GENERATION_JOBS[str(job_id)]["status"] == status


def test_the_job_routes_are_closed_when_video_generation_is_off():
    closed = studio_request(enabled=False)
    assert answered(videos.list_video_generation_jobs(closed, studio_user()))[0] == 403
    assert answered(videos.create_video_generation_job(closed, job_form(), studio_user()))[0] == 403
    assert answered(videos.get_video_generation_job(closed, uuid4(), studio_user()))[0] == 403
    assert answered(videos.cancel_video_generation_job(closed, uuid4(), studio_user()))[0] == 403
    assert videos.VIDEO_GENERATION_JOBS == {}
