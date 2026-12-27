"""The app deletes its own uploads from ComfyUI's input folder, and nothing else.

Every render used to leave its reference pictures and voices behind in that
folder for good. The folder is reached through COMFYUI_VIDEO_INPUT_DIR; a
temporary folder stands in for it here, and a fake ComfyUI writes uploads into it.
"""

import asyncio
import os
import time

import pytest

from open_webui.utils.videos import uploads
from open_webui.utils.videos.comfyui import ComfyUIVideoClient, ComfyUIVideoError
from open_webui.utils.videos.uploads import InputUploads, is_own_upload

PNG = (b"first frame", "first.png", "image/png")
LAST = (b"last frame", "last.png", "image/png")
VOICE = (b"a voice", "voice.wav", "audio/wav")

DONE = {
    "outputs": {"92": {"images": [{"filename": "clip.mp4", "subfolder": "video", "type": "output"}]}},
    "status": {"completed": True, "status_str": "success"},
}


class Response:
    def __init__(self, payload=None, content=b"", content_type="application/json", status_code=200):
        self.payload = payload
        self.content = content
        self.headers = {"content-type": content_type}
        self.status_code = status_code
        self.text = ""

    def json(self):
        return self.payload


class FakeComfy:
    """Writes each upload into `folder`, as ComfyUI does, and notes which of the
    app's files were there when the workflow was accepted."""

    def __init__(self, folder, history=DONE, refuse_prompt=False):
        self.folder = folder
        self.history = history
        self.refuse_prompt = refuse_prompt
        self.present_at_prompt = None

    def request(self, method, url, **kwargs):
        if url.endswith("/upload/image"):
            name, data, _ = kwargs["files"]["image"]
            (self.folder / name).write_bytes(data)
            return Response({"name": name})
        if url.endswith("/prompt"):
            self.present_at_prompt = own_files(self.folder)
            if self.refuse_prompt:
                return Response({"error": "bad workflow"}, status_code=400)
            return Response({"prompt_id": "p"})
        if "/history/" in url:
            return Response({"p": self.history})
        if "/view?" in url:
            return Response(content=b"video", content_type="video/mp4")
        if url.endswith("/queue"):
            return Response({"queue_running": [], "queue_pending": []})
        raise AssertionError(f"{method} {url}")


async def no_sleep(_):
    return None


def own_files(folder):
    return sorted(p.name for p in folder.iterdir() if p.name.startswith("owui-video-"))


def render(comfy, **kwargs):
    client = ComfyUIVideoClient(
        "http://comfyui:8188", session=comfy, poll_interval=0, sleep=no_sleep
    )
    return asyncio.run(client.generate("prompt", "16:9", 0.2, 3, 7, **kwargs))


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv(uploads.INPUT_DIR_ENV, str(tmp_path))
    uploads._in_use.clear()
    yield tmp_path
    uploads._in_use.clear()


def aged(path, seconds):
    stamp = time.time() - seconds
    os.utime(path, (stamp, stamp))
    return path


def test_a_finished_render_leaves_none_of_its_uploads_behind(folder):
    comfy = FakeComfy(folder)

    render(comfy, first_frame=PNG, last_frame=LAST)

    # Both were there while ComfyUI needed them.
    assert len(comfy.present_at_prompt) == 2
    assert own_files(folder) == []


def test_reference_pictures_and_voices_go_too(folder):
    comfy = FakeComfy(folder)

    render(comfy, reference_images=[PNG, LAST], reference_audios=[VOICE])

    assert len(comfy.present_at_prompt) == 3
    assert own_files(folder) == []


def test_a_render_that_fails_still_cleans_up(folder):
    comfy = FakeComfy(folder, refuse_prompt=True)

    with pytest.raises(ComfyUIVideoError):
        render(comfy, first_frame=PNG)

    assert len(comfy.present_at_prompt) == 1
    assert own_files(folder) == []


def test_files_the_app_did_not_upload_are_never_touched(folder):
    mine = [
        folder / "holiday.png",
        folder / "owui-video-notes.txt",
        folder / "owui-video-0123.png",
    ]
    for path in mine:
        path.write_bytes(b"keep")
        # Old enough to count as a leftover, but not one of the app's names.
        aged(path, 86400)
    subfolder = folder / "owui-video-00000000000000000000000000000000"
    subfolder.mkdir()
    (subfolder / "inside.png").write_bytes(b"keep")
    aged(subfolder, 86400)

    render(FakeComfy(folder), first_frame=PNG)

    assert all(path.read_bytes() == b"keep" for path in mine)
    assert (subfolder / "inside.png").exists()


def test_leftovers_of_renders_that_never_finished_are_cleared(folder):
    old_style = folder / ("owui-video-" + "a" * 32 + "-portrait.png")
    new_style = folder / ("owui-video-" + "b" * 32 + ".wav")
    recent = folder / ("owui-video-" + "c" * 32 + ".png")
    for path in (old_style, new_style, recent):
        path.write_bytes(b"left behind")
    aged(old_style, 3 * 86400)
    aged(new_style, uploads.STALE_AFTER_SECONDS + 60)
    # Too new to be sure nobody is using it.
    aged(recent, uploads.STALE_AFTER_SECONDS - 60)

    render(FakeComfy(folder), first_frame=PNG)

    assert own_files(folder) == [recent.name]


def test_a_file_two_renders_share_stays_until_the_second_is_over(folder):
    name = "owui-video-" + "d" * 32 + ".png"

    async def scenario():
        async with InputUploads() as first:
            first.keep(name)
            (folder / name).write_bytes(b"shared")
            async with InputUploads() as second:
                second.keep(name)
            after_second = (folder / name).exists()
        return after_second, (folder / name).exists()

    assert asyncio.run(scenario()) == (True, False)


def test_a_file_in_use_is_not_taken_for_a_leftover(folder):
    name = "owui-video-" + "e" * 32 + ".png"

    async def scenario():
        async with InputUploads() as long_render:
            long_render.keep(name)
            (folder / name).write_bytes(b"old")
            aged(folder / name, 86400)
            async with InputUploads():
                pass
            return (folder / name).exists()

    assert asyncio.run(scenario()) is True
    assert own_files(folder) == []


def test_nothing_is_deleted_when_the_folder_is_not_configured(tmp_path, monkeypatch):
    monkeypatch.delenv(uploads.INPUT_DIR_ENV, raising=False)
    comfy = FakeComfy(tmp_path)

    render(comfy, first_frame=PNG)

    assert len(own_files(tmp_path)) == 1
    assert uploads._in_use == {}


def test_a_folder_that_is_not_there_costs_the_render_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv(uploads.INPUT_DIR_ENV, str(tmp_path / "missing"))

    data, filename, content_type = render(FakeComfy(tmp_path), first_frame=PNG)

    assert (data, content_type) == (b"video", "video/mp4")


def test_a_delete_that_fails_costs_the_render_nothing(folder, monkeypatch):
    def refuse(self, *args, **kwargs):
        raise PermissionError("in use by another program")

    monkeypatch.setattr(uploads.Path, "unlink", refuse)

    data, _, _ = render(FakeComfy(folder), first_frame=PNG)

    assert data == b"video"
    assert len(own_files(folder)) == 1


@pytest.mark.parametrize(
    "name, own",
    [
        ("owui-video-" + "0" * 32 + ".png", True),
        ("owui-video-" + "f" * 32 + ".wav", True),
        ("owui-video-" + "0" * 32 + "-portrait.png", True),
        ("owui-video-" + "0" * 32 + " (1).png", True),
        ("owui-video-" + "0" * 31 + ".png", False),
        ("owui-video-" + "G" * 32 + ".png", False),
        ("owui-video-scene.png", False),
        ("holiday.png", False),
        ("../owui-video-" + "0" * 32 + ".png", False),
        ("sub/owui-video-" + "0" * 32 + ".png", False),
        ("owui-video-" + "0" * 32 + "/x.png", False),
        ("owui-video-" + "0" * 32 + "\\x.png", False),
        ("", False),
        (None, False),
    ],
)
def test_only_the_apps_own_names_count(name, own):
    assert is_own_upload(name) is own
