"""The video router's pure helpers: what a stored clip reports, and how submitted
pictures and voices are read. Nothing here reaches ComfyUI."""

import base64
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from open_webui.routers import videos


class FakeUser:
    id = "user-1"
    role = "admin"


def fake_request():
    return SimpleNamespace(
        app=SimpleNamespace(url_path_for=lambda name, id: f"/files/{id}/content")
    )


def stored_video(file_id, created_at, **generation):
    """A file row as the history reads it: the generation settings sit in meta.data."""
    return SimpleNamespace(
        id=file_id,
        filename=f"{file_id}.mp4",
        created_at=created_at,
        meta={"content_type": "video/mp4", "data": {"prompt": "a clip", **generation}},
    )


@pytest.mark.parametrize(
    "mode, first, last, references, expected",
    [
        ("text", False, False, 0, "text"),
        ("text", True, False, 0, "image"),
        ("text", True, True, 0, "first-last"),
        ("reference", False, False, 3, "reference"),
        # Either sign of reference mode is enough.
        ("reference", False, False, 0, "reference"),
        ("text", False, False, 2, "reference"),
        # A clip stored before the flags existed.
        (None, None, None, None, "text"),
    ],
)
def test_the_mode_of_a_clip_follows_the_frames_it_used(
    mode, first, last, references, expected
):
    assert videos._derive_mode(mode, first, last, references) == expected


def test_history_reports_the_same_mode_a_finished_job_does(monkeypatch):
    """The form stores only "text" or "reference"; the frames are flags beside it."""
    rows = [
        stored_video("v-first", 4, mode="text", has_first_frame=True),
        stored_video(
            "v-first-last", 3, mode="text", has_first_frame=True, has_last_frame=True
        ),
        stored_video("v-reference", 2, mode="reference", reference_image_count=2),
        stored_video("v-text", 1, mode="text"),
        stored_video("v-old", 0),
    ]
    monkeypatch.setattr(
        videos, "Files", SimpleNamespace(get_files_by_user_id=lambda user_id: rows)
    )
    items = videos._get_video_history_items(fake_request(), FakeUser(), 50)
    assert [(item["id"], item["mode"]) for item in items] == [
        ("v-first", "image"),
        ("v-first-last", "first-last"),
        ("v-reference", "reference"),
        ("v-text", "text"),
        ("v-old", "text"),
    ]
    # The flags the studio also reads are unchanged.
    assert items[0]["has_first_frame"] is True and items[0]["has_last_frame"] is False
    assert items[2]["reference_image_count"] == 2


def data_url(content_type, payload=b"bytes", marker=";base64"):
    return f"data:{content_type}{marker}," + base64.b64encode(payload).decode()


def rejected(call, *args):
    """The HTTP error a helper answers bad input with."""
    with pytest.raises(HTTPException) as raised:
        call(*args)
    assert raised.value.status_code == 400
    return raised.value.detail


def test_a_frame_data_url_becomes_bytes_a_role_filename_and_its_type():
    assert videos._load_frame_data_url(data_url("image/png", b"png"), "First frame") == (
        b"png",
        "first-frame.png",
        "image/png",
    )
    data, filename, content_type = videos._load_frame_data_url(
        data_url("IMAGE/JPEG", b"jpg"), "Reference image 2"
    )
    assert (data, content_type) == (b"jpg", "image/jpeg")
    assert filename.startswith("reference-image-2.")


@pytest.mark.parametrize(
    "value",
    [
        data_url("image/gif"),
        data_url("video/mp4"),
        data_url("image/png", marker=""),
        data_url("image/png", marker=";utf8"),
        "data:image/png;base64,not base64 at all!",
        "data:image/png;base64",
        "just some text",
    ],
)
def test_a_frame_that_is_not_a_base64_picture_is_refused(value):
    assert rejected(videos._load_frame_data_url, value, "First frame") == (
        "First frame must be a base64 PNG, JPEG, or WebP image"
    )


def test_an_oversized_frame_is_refused_before_and_after_decoding():
    too_long = "data:image/png;base64," + "A" * 36_000_000
    assert rejected(videos._load_frame_data_url, too_long, "Last frame") == (
        "Last frame must be no larger than 25 MB"
    )
    too_big = data_url("image/png", b"\0" * (25 * 1024 * 1024 + 1))
    assert rejected(videos._load_frame_data_url, too_big, "Last frame") == (
        "Last frame must be no larger than 25 MB"
    )


def test_an_empty_frame_is_refused_with_the_size_message():
    """Pinned as it is: the wording is odd for an empty picture, and a change to it
    should be a deliberate one."""
    assert rejected(
        videos._load_frame_data_url, "data:image/png;base64,", "First frame"
    ) == "First frame must be no larger than 25 MB"


@pytest.mark.parametrize(
    "content_type, extension",
    [
        ("audio/wav", ".wav"),
        ("audio/mpeg", ".mp3"),
        ("audio/mp3", ".mp3"),
        ("audio/mp4", ".m4a"),
        ("audio/m4a", ".m4a"),
        ("audio/x-m4a", ".m4a"),
    ],
)
def test_a_voice_is_named_with_the_extension_its_decoder_needs(content_type, extension):
    """LoadAudio reads by extension, so the name has to match the declared type."""
    assert videos._load_audio_data_url(data_url(content_type, b"sound"), 2) == (
        b"sound",
        f"voice-2{extension}",
        content_type,
    )


@pytest.mark.parametrize(
    "value",
    [
        data_url("video/webm"),
        data_url("image/png"),
        data_url("audio/wav", marker=""),
        "data:audio/wav;base64,***",
        "no comma",
    ],
)
def test_a_voice_that_is_not_base64_audio_is_refused(value):
    assert rejected(videos._load_audio_data_url, value, 1) == (
        "Voice reference must be a base64 WAV, MP3, M4A, OGG, FLAC, or WebM file"
    )


def test_an_empty_or_oversized_voice_is_refused():
    assert rejected(videos._load_audio_data_url, "data:audio/wav;base64,", 1) == (
        "Voice reference must be under 25 MB"
    )
    too_long = "data:audio/wav;base64," + "A" * 36_000_000
    assert rejected(videos._load_audio_data_url, too_long, 1) == (
        "Voice reference must be under 25 MB"
    )


def form(**fields):
    return videos.CreateVideoForm(prompt="a clip", **fields)


def test_reference_slots_come_from_whichever_field_was_sent():
    assert videos._reference_image_sources(form()) == []
    new_style = form(reference_images=[{"file_id": "f-1"}, {"data_url": "data:x"}])
    assert [(s.file_id, s.data_url) for s in videos._reference_image_sources(new_style)] == [
        ("f-1", None),
        (None, "data:x"),
    ]
    # The older field is still accepted, and keeps its order.
    legacy = form(reference_image_data_urls=["data:a", "data:b"])
    assert [(s.file_id, s.data_url) for s in videos._reference_image_sources(legacy)] == [
        (None, "data:a"),
        (None, "data:b"),
    ]


def test_reference_slots_must_be_sent_one_way_and_hold_exactly_one_picture():
    both_fields = form(
        reference_images=[{"file_id": "f-1"}], reference_image_data_urls=["data:a"]
    )
    assert rejected(videos._reference_image_sources, both_fields) == (
        "Send reference_images or reference_image_data_urls, not both"
    )
    both_sources = form(
        reference_images=[{"file_id": "f-1"}, {"file_id": "f-2", "data_url": "data:a"}]
    )
    assert rejected(videos._reference_image_sources, both_sources) == (
        "Reference image 2 needs a file id or an image, not both"
    )
    neither = form(reference_images=[{}])
    assert rejected(videos._reference_image_sources, neither) == (
        "Reference image 1 needs a file id or an image, not both"
    )


def test_reference_files_must_exist_and_belong_to_the_caller(monkeypatch):
    files = {
        "mine": SimpleNamespace(user_id="user-1"),
        "theirs": SimpleNamespace(user_id="user-2"),
    }
    monkeypatch.setattr(
        videos, "Files", SimpleNamespace(get_file_by_id=lambda file_id: files.get(file_id))
    )
    user = FakeUser()
    videos._check_reference_files(
        form(reference_images=[{"file_id": "mine"}], reference_audio_file_ids=["mine"]),
        user,
    )
    assert rejected(
        videos._check_reference_files,
        form(reference_images=[{"file_id": "mine"}, {"file_id": "theirs"}]),
        user,
    ) == "Reference image 2 could not be found"
    assert rejected(
        videos._check_reference_files, form(reference_audio_file_ids=["gone"]), user
    ) == "Voice reference 1 could not be found"


def test_at_most_three_voices_across_uploads_and_library_files(monkeypatch):
    monkeypatch.setattr(
        videos,
        "Files",
        SimpleNamespace(get_file_by_id=lambda file_id: SimpleNamespace(user_id="user-1")),
    )
    four = form(
        reference_audio_data_urls=["data:a", "data:b"],
        reference_audio_file_ids=["f-1", "f-2"],
    )
    assert rejected(videos._check_reference_files, four, FakeUser()) == (
        "At most 3 voice references"
    )
    three = form(reference_audio_data_urls=["data:a"], reference_audio_file_ids=["f-1", "f-2"])
    videos._check_reference_files(three, FakeUser())


@pytest.fixture
def job_table():
    videos.VIDEO_GENERATION_JOBS.clear()
    yield videos.VIDEO_GENERATION_JOBS
    videos.VIDEO_GENERATION_JOBS.clear()


def test_only_finished_jobs_older_than_a_day_are_forgotten(job_table):
    now = time.time()
    day = 24 * 60 * 60
    job_table["old-done"] = {"status": "completed", "updated_at": now - day - 60}
    job_table["old-failed"] = {"status": "failed", "updated_at": now - day - 60}
    job_table["old-cancelled"] = {"status": "cancelled", "updated_at": now - day - 60}
    # A long render is still wanted however old it is.
    job_table["old-running"] = {"status": "running", "updated_at": now - day - 60}
    job_table["old-queued"] = {"status": "queued", "updated_at": now - day - 60}
    job_table["fresh-done"] = {"status": "completed", "updated_at": now - 60}
    videos._prune_video_jobs()
    assert list(job_table) == ["old-running", "old-queued", "fresh-done"]


def test_a_job_is_reported_without_its_payload(job_table):
    job_table["job-a"] = {
        "user_id": "user-1",
        "status": "running",
        "created_at": 10.0,
        "updated_at": 12.0,
        "started_at": 11.0,
        "result": None,
        "error": None,
        "label": "a clip",
        "request": object(),
        "form_data": object(),
        "user": object(),
    }
    job_table["job-b"] = {
        "user_id": "user-1",
        "status": "queued",
        "created_at": 13.0,
        "updated_at": 13.0,
        "result": None,
        "error": None,
    }
    assert videos._public_video_job("job-a", job_table["job-a"]) == {
        "job_id": "job-a",
        "status": "running",
        "created_at": 10.0,
        "updated_at": 12.0,
        "result": None,
        "error": None,
        "position": 0,
        "started_at": 11.0,
        "label": "a clip",
    }
    waiting = videos._public_video_job("job-b", job_table["job-b"])
    assert (waiting["position"], waiting["started_at"], waiting["label"]) == (1, None, None)
