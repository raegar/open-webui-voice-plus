"""The video router's pure helpers: what a stored clip reports, and how submitted
pictures and voices are read. Nothing here reaches ComfyUI."""

from types import SimpleNamespace

import pytest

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
