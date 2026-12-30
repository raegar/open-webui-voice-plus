"""The video router's pure helpers: what a stored clip reports, and how submitted
pictures and voices are read. Nothing here reaches ComfyUI."""

import base64
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from open_webui.internal.db import get_db
from open_webui.models.files import File, FileForm, Files
from open_webui.routers import videos


class FakeUser:
    id = "user-1"
    role = "admin"


def fake_request():
    return SimpleNamespace(
        app=SimpleNamespace(url_path_for=lambda name, id: f"/files/{id}/content")
    )


def video_meta(**generation):
    """A generated clip's file metadata: the generation settings sit in meta.data."""
    return {"content_type": "video/mp4", "data": {"prompt": "a clip", **generation}}


def stored_video(file_id, created_at, **generation):
    """A file row as the history reads it: (id, filename, meta, created_at)."""
    return (file_id, f"{file_id}.mp4", video_meta(**generation), created_at)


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
    monkeypatch.setattr(videos, "_iter_user_file_rows", lambda user_id: iter(rows))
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


def test_a_history_entry_carries_everything_the_studio_shows():
    meta = video_meta(
        mode="reference",
        aspect_ratio="9:16",
        megapixels=0.4,
        duration=10,
        seed=1234567890123,
        style="handheld",
        pov_subject="Alex",
        generation_seconds=71.5,
        chat_id="chat-1",
        reference_image_count=2,
    )
    item = videos._history_item("v-1", "clip.mp4", meta, 1700000000, lambda i: f"/files/{i}")
    assert item == {
        "id": "v-1",
        "url": "/files/v-1",
        "filename": "clip.mp4",
        "content_type": "video/mp4",
        "prompt": "a clip",
        "mode": "reference",
        "aspect_ratio": "9:16",
        "megapixels": 0.4,
        "duration": 10,
        # A string: the seed can be larger than a browser number holds exactly.
        "seed": "1234567890123",
        "style": "handheld",
        "pov_subject": "Alex",
        "generation_seconds": 71.5,
        "chat_id": "chat-1",
        "has_first_frame": False,
        "has_last_frame": False,
        "reference_image_count": 2,
        "created_at": 1700000000,
    }


def test_a_clip_with_nothing_recorded_gets_the_defaults():
    item = videos._history_item("v-1", "clip.mp4", video_meta(), None, lambda i: "/u")
    assert (item["mode"], item["aspect_ratio"], item["megapixels"], item["duration"]) == (
        "text",
        "16:9",
        0.2,
        3,
    )
    assert (item["seed"], item["style"], item["pov_subject"]) == ("", "default", "")
    assert item["generation_seconds"] is None and item["chat_id"] is None


@pytest.mark.parametrize(
    "meta",
    [
        None,
        "not a dict",
        {},
        {"content_type": "image/png", "data": {"prompt": "a portrait"}},
        {"content_type": "video/mp4"},
        {"content_type": "video/mp4", "data": {"prompt": "   "}},
        {"content_type": "video/mp4", "data": "not a dict"},
        {"content_type": 7, "data": {"prompt": "a clip"}},
    ],
)
def test_a_file_that_is_not_a_generated_video_is_left_out(meta):
    def never(file_id):
        raise AssertionError("no address is built for a file that is left out")

    assert videos._history_item("f-1", "file", meta, 1, never) is None


def test_the_type_recorded_with_the_generation_counts_too():
    meta = {"data": {"prompt": "a clip", "content_type": "video/webm"}}
    item = videos._history_item("v-1", "clip.webm", meta, 1, lambda i: "/u")
    assert item["content_type"] == "video/webm"


def test_a_chat_only_sees_its_own_clips():
    meta = video_meta(chat_id="chat-1")
    assert videos._history_item("v-1", "c.mp4", meta, 1, lambda i: "/u", "chat-1")
    assert videos._history_item("v-1", "c.mp4", meta, 1, lambda i: "/u", "chat-2") is None
    assert videos._history_item("v-1", "c.mp4", video_meta(), 1, lambda i: "/u", "chat-1") is None


def test_history_stops_reading_once_it_has_enough(monkeypatch):
    def rows(user_id):
        yield stored_video("v-3", 3)
        yield ("f-1", "notes.txt", {"content_type": "text/plain"}, 2)
        yield stored_video("v-2", 2)
        raise AssertionError("read past the clips that were asked for")

    monkeypatch.setattr(videos, "_iter_user_file_rows", rows)
    items = videos._get_video_history_items(fake_request(), FakeUser(), 2)
    assert [(item["id"], item["url"]) for item in items] == [
        ("v-3", "/files/v-3/content"),
        ("v-2", "/files/v-2/content"),
    ]


def old_history(request, user, limit, chat_id=None):
    """The history as it was before it stopped loading whole file rows."""
    files = sorted(
        Files.get_files_by_user_id(user.id),
        key=lambda item: (item.created_at or 0, item.id),
        reverse=True,
    )
    items = []
    for file_item in files:
        item = videos._history_item(
            file_item.id,
            file_item.filename,
            file_item.meta,
            file_item.created_at,
            lambda file_id: str(request.app.url_path_for("get_file_content_by_id", id=file_id)),
            chat_id,
        )
        if item is not None:
            items.append(item)
        if len(items) >= limit:
            break
    return items


@pytest.fixture
def user_with_files():
    """A fresh user with clips and other files, several sharing one timestamp."""
    user = SimpleNamespace(id=f"user-{uuid4()}", role="admin")
    metas = [
        video_meta(chat_id="chat-1", seed=1),
        {"content_type": "text/plain", "name": "notes.txt"},
        video_meta(chat_id="chat-2", seed=2, has_first_frame=True),
        {"content_type": "image/png", "data": {"gm_portrait": {"name": "Marek"}}},
        video_meta(chat_id="chat-1", seed=3, mode="reference", reference_image_count=1),
        video_meta(seed=4),
        video_meta(chat_id="chat-1", seed=5),
    ]
    ids = []
    for index, meta in enumerate(metas):
        file_id = f"{index}-{uuid4()}"
        Files.insert_new_file(
            user.id,
            FileForm(
                id=file_id,
                filename=f"file-{index}",
                path=f"/nowhere/{file_id}",
                data={"content": "extracted text the history has no use for"},
                meta=meta,
            ),
        )
        ids.append(file_id)
    # Three distinct times, each shared, so pages end in the middle of a second.
    times = [300, 300, 300, 200, 200, 100, 100]
    with get_db() as db:
        for file_id, created_at in zip(ids, times):
            db.query(File).filter_by(id=file_id).update({"created_at": created_at})
        db.commit()
    yield user
    with get_db() as db:
        db.query(File).filter(File.id.in_(ids)).delete(synchronize_session=False)
        db.commit()


@pytest.mark.parametrize("page_size", [1, 2, 3, 200])
def test_history_from_the_database_matches_the_old_full_read(
    monkeypatch, user_with_files, page_size
):
    """Same clips, same order, whatever the page size and wherever a page ends."""
    monkeypatch.setattr(videos, "HISTORY_PAGE_SIZE", page_size)
    user = user_with_files
    request = fake_request()
    everything = old_history(request, user, 50)
    assert len(everything) == 5
    cases = [(50, None), (1, None), (3, None), (50, "chat-1"), (1, "chat-2"), (5, "no-chat")]
    for limit, chat_id in cases:
        assert videos._get_video_history_items(request, user, limit, chat_id) == old_history(
            request, user, limit, chat_id
        )


def test_a_search_that_finds_nothing_reads_the_files_in_two_queries(
    monkeypatch, user_with_files
):
    """Every query sorts all the user's files, so the count must not grow with them."""
    monkeypatch.setattr(videos, "HISTORY_PAGE_SIZE", 2)
    opened = []
    real_get_db = videos.get_db

    def counting_get_db():
        opened.append(1)
        return real_get_db()

    monkeypatch.setattr(videos, "get_db", counting_get_db)
    assert len(list(videos._iter_user_file_rows(user_with_files.id))) == 7
    assert len(opened) == 2


def test_reading_the_users_files_never_touches_another_users(user_with_files):
    rows = list(videos._iter_user_file_rows(user_with_files.id))
    assert len(rows) == 7
    assert [created_at for _, _, _, created_at in rows] == [300, 300, 300, 200, 200, 100, 100]
    # Newest first, and by id within one second, as the old sort did.
    same_second = [file_id for file_id, _, _, created_at in rows if created_at == 300]
    assert same_second == sorted(same_second, reverse=True)
    assert list(videos._iter_user_file_rows(f"user-{uuid4()}")) == []


def test_the_history_route_checks_access_and_passes_its_filters(monkeypatch):
    seen = []
    monkeypatch.setattr(
        videos,
        "_get_video_history_items",
        lambda request, user, limit, chat_id: seen.append((user.id, limit, chat_id)) or ["clip"],
    )
    config = SimpleNamespace(ENABLE_VIDEO_GENERATION=True, USER_PERMISSIONS={})
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=config)))
    assert videos.get_video_history(request, 1, "chat-1", FakeUser()) == ["clip"]
    assert seen == [("user-1", 1, "chat-1")]
    config.ENABLE_VIDEO_GENERATION = False
    with pytest.raises(HTTPException) as raised:
        videos.get_video_history(request, 1, None, FakeUser())
    assert raised.value.status_code == 403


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
    assert videos._load_frame_data_url(
        data_url("IMAGE/JPEG", b"jpg"), "Reference image 2"
    ) == (b"jpg", "reference-image-2.jpg", "image/jpeg")
    assert videos._load_frame_data_url(data_url("image/webp", b"webp"), "Last frame") == (
        b"webp",
        "last-frame.webp",
        "image/webp",
    )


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
        ("audio/x-wav", ".wav"),
        ("audio/mpeg", ".mp3"),
        ("audio/mp3", ".mp3"),
        ("audio/mp4", ".m4a"),
        ("audio/m4a", ".m4a"),
        ("audio/x-m4a", ".m4a"),
        ("audio/ogg", ".ogg"),
        ("audio/flac", ".flac"),
        ("audio/webm", ".webm"),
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


def test_every_accepted_type_has_an_extension_and_every_extension_an_accepted_type():
    assert set(videos.IMAGE_EXTENSION_BY_TYPE) == videos.IMAGE_CONTENT_TYPES
    assert set(videos.AUDIO_EXTENSION_BY_TYPE) == videos.AUDIO_CONTENT_TYPES
    assert set(videos.IMAGE_TYPES_BY_EXTENSION.values()) <= videos.IMAGE_CONTENT_TYPES
    assert set(videos.AUDIO_TYPES_BY_EXTENSION.values()) <= videos.AUDIO_CONTENT_TYPES
    # Reading a file's type and naming an upload of that type agree with each other.
    for table, back in (
        (videos.IMAGE_EXTENSION_BY_TYPE, videos.IMAGE_TYPES_BY_EXTENSION),
        (videos.AUDIO_EXTENSION_BY_TYPE, videos.AUDIO_TYPES_BY_EXTENSION),
    ):
        for extension in table.values():
            assert table[back[extension]] == extension


@pytest.fixture
def library(monkeypatch, tmp_path):
    """Files the caller owns, by id: add(name, recorded_type) stores one."""
    files = {}

    def add(filename, recorded_type=None, owner="user-1", data=b"stored bytes"):
        path = tmp_path / f"{len(files)}-{filename}"
        path.write_bytes(data)
        file_id = f"file-{len(files)}"
        files[file_id] = SimpleNamespace(
            user_id=owner,
            filename=filename,
            path=str(path),
            meta={"content_type": recorded_type} if recorded_type else None,
        )
        return file_id

    monkeypatch.setattr(
        videos, "Files", SimpleNamespace(get_file_by_id=lambda file_id: files.get(file_id))
    )
    monkeypatch.setattr(videos, "Storage", SimpleNamespace(get_file=lambda path: path))
    return add


@pytest.mark.parametrize(
    "filename, recorded_type, expected_type, upload_name",
    [
        # WebM is a video to a general lookup; as a voice it is audio.
        ("voice.webm", "video/webm", "audio/webm", "voice-1.webm"),
        ("Voice.WAV", None, "audio/wav", "voice-1.wav"),
        ("voice.mp3", None, "audio/mpeg", "voice-1.mp3"),
        ("voice.m4a", None, "audio/mp4", "voice-1.m4a"),
        ("voice.ogg", None, "audio/ogg", "voice-1.ogg"),
        ("voice.oga", None, "audio/ogg", "voice-1.ogg"),
        ("voice.flac", None, "audio/flac", "voice-1.flac"),
        # No extension the table knows: the type recorded at upload decides.
        ("recording", "audio/mpeg; codecs=mp3", "audio/mpeg", "voice-1.mp3"),
    ],
)
def test_a_library_voice_is_read_by_its_extension(
    library, filename, recorded_type, expected_type, upload_name
):
    file_id = library(filename, recorded_type)
    assert videos._load_audio_file(FakeUser(), file_id, 1) == (
        b"stored bytes",
        upload_name,
        expected_type,
    )


@pytest.mark.parametrize(
    "filename, recorded_type",
    [("clip.mp4", "video/mp4"), ("photo.png", "image/png"), ("notes", None), ("notes.txt", None)],
)
def test_a_library_file_that_is_not_audio_cannot_be_a_voice(library, filename, recorded_type):
    file_id = library(filename, recorded_type)
    assert rejected(videos._load_audio_file, FakeUser(), file_id, 1) == (
        "Voice reference must be a WAV, MP3, M4A, OGG, FLAC, or WebM file"
    )


@pytest.mark.parametrize(
    "filename, recorded_type, expected_type, upload_name",
    [
        ("photo.webp", None, "image/webp", "reference-image-1.webp"),
        ("photo.PNG", None, "image/png", "reference-image-1.png"),
        ("photo.jpeg", None, "image/jpeg", "reference-image-1.jpg"),
        ("photo.jpg", "image/png", "image/jpeg", "reference-image-1.jpg"),
        ("pasted", "image/jpg", "image/jpeg", "reference-image-1.jpg"),
    ],
)
def test_a_library_picture_is_read_by_its_extension(
    library, filename, recorded_type, expected_type, upload_name
):
    file_id = library(filename, recorded_type)
    assert videos._load_frame_file(FakeUser(), file_id, "Reference image 1") == (
        b"stored bytes",
        upload_name,
        expected_type,
    )


@pytest.mark.parametrize(
    "filename, recorded_type",
    [("clip.webm", "video/webm"), ("voice.mp3", "audio/mpeg"), ("unknown", None)],
)
def test_a_library_file_that_is_not_a_picture_cannot_be_a_frame(library, filename, recorded_type):
    file_id = library(filename, recorded_type)
    assert rejected(videos._load_frame_file, FakeUser(), file_id, "Reference image 1") == (
        "Reference image 1 must be a PNG, JPEG, or WebP image"
    )


def test_a_library_file_must_be_the_callers_and_readable(library, monkeypatch):
    theirs = library("photo.png", owner="user-2")
    assert rejected(videos._load_frame_file, FakeUser(), theirs, "Reference image 1") == (
        "Reference image 1 could not be found"
    )
    assert rejected(videos._load_audio_file, FakeUser(), "no-such-file", 2) == (
        "Voice reference 2 could not be found"
    )
    mine = library("photo.png")

    def missing(path):
        raise FileNotFoundError(path)

    monkeypatch.setattr(videos, "Storage", SimpleNamespace(get_file=missing))
    assert rejected(videos._load_frame_file, FakeUser(), mine, "Reference image 1") == (
        "Reference image 1 could not be read"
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
        "stopping": False,
    }
    waiting = videos._public_video_job("job-b", job_table["job-b"])
    assert (waiting["position"], waiting["started_at"], waiting["label"]) == (1, None, None)


def test_a_high_quality_render_is_allowed_three_times_as_long():
    assert videos._render_timeout(2400, 0.2) == 2400
    assert videos._render_timeout(2400, 0.4) == 2400
    assert videos._render_timeout(2400, 0.8) == 7200


def test_the_request_takes_the_three_quality_levels_and_no_other():
    for megapixels in (0.2, 0.4, 0.8):
        form = videos.CreateVideoForm(prompt="a clip", megapixels=megapixels)
        assert form.megapixels == megapixels
    with pytest.raises(ValueError):
        videos.CreateVideoForm(prompt="a clip", megapixels=0.6)
    # Left out, a request still renders at the level it always did.
    assert videos.CreateVideoForm(prompt="a clip").megapixels == 0.2


def test_the_request_takes_eight_or_twelve_steps_and_defaults_to_twelve():
    assert videos.CreateVideoForm(prompt="a clip").steps == 12
    assert videos.CreateVideoForm(prompt="a clip", steps=8).steps == 8
    with pytest.raises(ValueError):
        videos.CreateVideoForm(prompt="a clip", steps=10)


def test_sparse_attention_is_off_unless_the_request_asks_for_it():
    assert videos.CreateVideoForm(prompt="a clip").sparse_attention is False
    assert videos.CreateVideoForm(prompt="a clip", sparse_attention=True).sparse_attention
