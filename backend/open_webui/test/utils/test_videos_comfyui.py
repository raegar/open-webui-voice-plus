import asyncio
import re

import pytest

from open_webui.utils.videos.comfyui import (
    MOTION_LORA_NAME,
    MOTION_LORAS,
    RESOLUTIONS,
    TURBO_LORA_NAME,
    ComfyUIVideoClient,
    build_minimax_h3_reference_workflow,
    build_minimax_h3_workflow,
    find_video_output,
)


class FakeResponse:
    def __init__(self, payload=None, content=b"", content_type="application/json"):
        self.payload = payload or {}
        self.content = content
        self.headers = {"content-type": content_type}
        self.status_code = 200
        self.text = ""

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self):
        self.calls = []
        self.history_calls = 0
        self.workflow = None

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if url.endswith("/upload/image"):
            upload_name = kwargs["files"]["image"][0]
            return FakeResponse({"name": upload_name})
        if url.endswith("/prompt"):
            self.workflow = kwargs["json"]["prompt"]
            return FakeResponse({"prompt_id": "prompt-1"})
        if "/history/" in url:
            self.history_calls += 1
            if self.history_calls == 1:
                return FakeResponse({"prompt-1": {"outputs": {}, "status": {}}})
            return FakeResponse(
                {
                    "prompt-1": {
                        "outputs": {
                            "92": {
                                "images": [
                                    {
                                        "filename": "MiniMax_H3_00001_.mp4",
                                        "subfolder": "video",
                                        "type": "output",
                                    }
                                ]
                            }
                        },
                        "status": {"completed": True, "status_str": "success"},
                    }
                }
            )
        if "/view?" in url:
            return FakeResponse(content=b"video", content_type="video/mp4")
        raise AssertionError(url)


def test_build_workflow_maps_supported_options():
    workflow = build_minimax_h3_workflow("prompt", "9:16", 0.4, 10, 42)
    inputs = workflow["105:104"]["inputs"]
    assert (inputs["width"], inputs["height"]) == (480, 864)
    assert workflow["105:111"]["inputs"]["value"] == 10.0
    assert workflow["105:15"]["inputs"]["noise_seed"] == 42
    assert "114" not in workflow


def test_build_workflow_wires_first_and_last_frames():
    workflow = build_minimax_h3_workflow(
        "prompt", "16:9", 0.2, 5, 42, "first.png", "last.png"
    )
    inputs = workflow["105:104"]["inputs"]
    assert workflow["114"]["inputs"]["image"] == "first.png"
    assert workflow["115"]["inputs"]["image"] == "last.png"
    assert inputs["first_frame"] == ["114", 0]
    assert inputs["last_frame"] == ["115", 0]


@pytest.mark.parametrize(
    "aspect_ratio, size",
    [("16:9", (1184, 672)), ("9:16", (672, 1184)), ("1:1", (896, 896))],
)
def test_the_high_quality_level_renders_at_about_0_8_megapixels(aspect_ratio, size):
    text = build_minimax_h3_workflow("prompt", aspect_ratio, 0.8, 10, 42)
    reference = build_minimax_h3_reference_workflow(
        "prompt", aspect_ratio, 0.8, 10, 42, ["person.png"]
    )
    for inputs in (text["105:104"]["inputs"], reference["136"]["inputs"]):
        assert (inputs["width"], inputs["height"]) == size


def test_every_resolution_fits_the_model_and_its_label():
    for (aspect_ratio, megapixels), (width, height) in RESOLUTIONS.items():
        # MiniMaxH3ImageToVideo takes width and height in steps of 32.
        assert width % 32 == 0 and height % 32 == 0
        assert abs(width * height / 1_000_000 - megapixels) < 0.03
        wide, tall = (int(part) for part in aspect_ratio.split(":"))
        assert abs(width / height - wide / tall) < 0.06


def test_the_earlier_quality_levels_are_unchanged():
    assert {key: RESOLUTIONS[key] for key in RESOLUTIONS if key[1] != 0.8} == {
        ("16:9", 0.2): (608, 352),
        ("16:9", 0.4): (864, 480),
        ("9:16", 0.2): (352, 608),
        ("9:16", 0.4): (480, 864),
        ("1:1", 0.2): (448, 448),
        ("1:1", 0.4): (640, 640),
    }


def test_build_reference_workflow_wires_ordered_images():
    workflow = build_minimax_h3_reference_workflow(
        "prompt", "16:9", 0.4, 10, 42, ["person.png", "location.webp"]
    )
    inputs = workflow["136"]["inputs"]
    assert workflow["127"]["inputs"]["unet_name"] == (
        "minimax_h3_ref2va_pruned_int8_convrot.safetensors"
    )
    assert workflow["136"]["class_type"] == "MiniMaxH3ReferenceToVideo"
    assert (inputs["width"], inputs["height"]) == (864, 480)
    assert inputs["ref_images.ref_image_0"] == ["ref-image-0", 0]
    assert inputs["ref_images.ref_image_1"] == ["ref-image-1", 0]
    assert workflow["ref-image-0"]["inputs"]["image"] == "person.png"
    assert workflow["ref-image-1"]["inputs"]["image"] == "location.webp"
    assert workflow["129"]["inputs"]["noise_seed"] == 42


def test_build_reference_workflow_requires_one_to_nine_images():
    with pytest.raises(ValueError):
        build_minimax_h3_reference_workflow("prompt", "16:9", 0.2, 5, 42, [])


def test_find_video_output_uses_extension_not_bucket_name():
    entry = {
        "outputs": {
            "92": {
                "images": [
                    {
                        "filename": "clip.mp4",
                        "subfolder": "video",
                        "type": "output",
                    }
                ]
            }
        }
    }
    assert find_video_output(entry)["filename"] == "clip.mp4"


@pytest.mark.anyio
async def test_client_queues_text_workflow_polls_and_downloads_video():
    async def no_sleep(_):
        return None

    session = FakeSession()
    client = ComfyUIVideoClient(
        "http://comfyui:8188",
        session=session,
        poll_interval=0,
        sleep=no_sleep,
    )
    data, filename, content_type = await client.generate(
        "prompt",
        "16:9",
        0.2,
        3,
        7,
    )
    assert data == b"video"
    assert filename == "MiniMax_H3_00001_.mp4"
    assert content_type == "video/mp4"
    assert session.history_calls == 2
    assert "first_frame" not in session.workflow["105:104"]["inputs"]
    assert not any("/upload/image" in call[1] for call in session.calls)


@pytest.mark.anyio
async def test_client_uploads_and_wires_first_and_last_frames():
    async def no_sleep(_):
        return None

    session = FakeSession()
    client = ComfyUIVideoClient(
        "http://comfyui:8188",
        session=session,
        poll_interval=0,
        sleep=no_sleep,
    )
    await client.generate(
        "prompt",
        "16:9",
        0.2,
        5,
        7,
        (b"first", "first.png", "image/png"),
        (b"last", "last.png", "image/png"),
    )
    inputs = session.workflow["105:104"]["inputs"]
    assert inputs["first_frame"][0] == "114"
    assert inputs["last_frame"][0] == "115"
    uploads = [call for call in session.calls if "/upload/image" in call[1]]
    assert len(uploads) == 2
    assert uploads[0][2]["files"]["image"][2] == "image/png"


@pytest.mark.anyio
async def test_client_uploads_and_wires_reference_images():
    async def no_sleep(_):
        return None

    session = FakeSession()
    client = ComfyUIVideoClient(
        "http://comfyui:8188",
        session=session,
        poll_interval=0,
        sleep=no_sleep,
    )
    await client.generate(
        "subject_definitions:\n<Subject 1> comes from <Picture 1>.",
        "9:16",
        0.2,
        5,
        7,
        reference_images=[
            (b"first", "person.png", "image/png"),
            (b"second", "style.webp", "image/webp"),
        ],
    )
    inputs = session.workflow["136"]["inputs"]
    assert inputs["ref_images.ref_image_0"][0] == "ref-image-0"
    assert inputs["ref_images.ref_image_1"][0] == "ref-image-1"
    assert session.workflow["127"]["inputs"]["unet_name"].startswith(
        "minimax_h3_ref2va"
    )
    uploads = [call for call in session.calls if "/upload/image" in call[1]]
    assert len(uploads) == 2


def test_reference_workflow_wires_voice_references():
    """ComfyUI ignores an unknown autogrow key instead of erroring, so the exact
    `ref_audios.ref_audio_N` shape is worth asserting."""
    workflow = build_minimax_h3_reference_workflow(
        "a prompt",
        "16:9",
        0.2,
        5,
        123,
        ["img-a.png", "img-b.png"],
        ["voice-1.wav", "voice-2.mp3"],
    )
    node = workflow["136"]["inputs"]
    assert node["ref_images.ref_image_0"] == ["ref-image-0", 0]
    assert node["ref_images.ref_image_1"] == ["ref-image-1", 0]
    # Each recording on its own key, in order: swapping them would swap the voices.
    assert node["ref_audios.ref_audio_0"] == ["200", 0]
    assert node["ref_audios.ref_audio_1"] == ["201", 0]
    assert [k for k in node if k.startswith("ref_audios.")] == [
        "ref_audios.ref_audio_0",
        "ref_audios.ref_audio_1",
    ]
    assert workflow["200"]["class_type"] == "LoadAudio"
    assert workflow["201"]["class_type"] == "LoadAudio"
    assert workflow["200"]["inputs"]["audio"] == "voice-1.wav"
    assert workflow["201"]["inputs"]["audio"] == "voice-2.mp3"

    audio_nodes = [
        n for n in workflow.values() if n.get("class_type") == "LoadAudio"
    ]
    assert len(audio_nodes) == 2


def test_reference_workflow_rejects_too_many_voices():
    with pytest.raises(ValueError):
        build_minimax_h3_reference_workflow(
            "a prompt", "16:9", 0.2, 5, 1, ["img.png"], ["a.wav", "b.wav", "c.wav", "d.wav"]
        )


def test_reference_workflow_without_voices_has_no_audio_nodes():
    workflow = build_minimax_h3_reference_workflow(
        "a prompt", "16:9", 0.2, 5, 1, ["img.png"]
    )
    assert not [n for n in workflow.values() if n.get("class_type") == "LoadAudio"]
    assert not [k for k in workflow["136"]["inputs"] if k.startswith("ref_audios.")]


def _loras(workflow):
    return [
        n["inputs"]["lora_name"]
        for n in workflow.values()
        if n["class_type"] == "LoraLoaderModelOnly"
    ]


def test_both_loras_off_reproduces_the_known_good_graph():
    """Unticking both must give exactly the pre-LoRA 20-step res_multistep graph."""
    base = build_minimax_h3_workflow("p", "9:16", 0.2, 10, 1)
    ref = build_minimax_h3_reference_workflow("p", "9:16", 0.2, 10, 1, ["a.png"])
    for workflow in (base, ref):
        assert not _loras(workflow)
        assert not [n for n in workflow.values() if n["class_type"] == "MiniMaxH3SigmaShift"]
    assert base["105:17"]["inputs"]["sampler_name"] == "res_multistep"
    assert base["105:9"]["inputs"]["steps"] == 20
    assert ref["123"]["inputs"]["sampler_name"] == "res_multistep"
    assert ref["124"]["inputs"]["steps"] == 20


def test_turbo_only_chains_straight_from_the_unet():
    workflow = build_minimax_h3_workflow("p", "9:16", 0.2, 10, 1, turbo_lora=True)
    assert _loras(workflow) == [TURBO_LORA_NAME]
    # No hmmotion node, so turbo must hang off the UNet itself.
    assert workflow["902"]["inputs"]["model"] == ["105:6", 0]
    assert workflow["903"]["inputs"]["model"] == ["902", 0]
    assert workflow["105:16"]["inputs"]["model"] == ["903", 0]
    assert workflow["105:17"]["inputs"]["sampler_name"] == "euler"
    assert workflow["105:9"]["inputs"]["steps"] == 12


def test_motion_only_chains_straight_from_the_unet():
    workflow = build_minimax_h3_workflow("p", "9:16", 0.2, 10, 1, motion_lora=True)
    assert _loras(workflow) == [MOTION_LORA_NAME]
    assert workflow["901"]["inputs"]["model"] == ["105:6", 0]
    # Turbo absent, so the shift takes the motion LoRA directly.
    assert workflow["903"]["inputs"]["model"] == ["901", 0]
    assert "902" not in workflow


def test_both_loras_chain_in_order_and_retune_the_sampler():
    workflow = build_minimax_h3_workflow(
        "p", "9:16", 0.2, 10, 1, motion_lora=True, turbo_lora=True
    )
    assert _loras(workflow) == [MOTION_LORA_NAME, TURBO_LORA_NAME]
    assert workflow["901"]["inputs"]["model"] == ["105:6", 0]
    assert workflow["902"]["inputs"]["model"] == ["901", 0]
    assert workflow["903"]["inputs"]["model"] == ["902", 0]
    assert workflow["902"]["inputs"]["strength_model"] == 0.5
    assert workflow["903"]["inputs"]["shift_video"] == 6.0
    assert workflow["105:17"]["inputs"]["sampler_name"] == "euler"
    assert workflow["105:9"]["inputs"]["steps"] == 12


def test_sampler_settings_are_identical_across_lora_combinations():
    """Holding these constant is what makes an A/B isolate the LoRA."""
    combos = [(True, False), (False, True), (True, True)]
    seen = set()
    for motion, turbo in combos:
        w = build_minimax_h3_workflow(
            "p", "9:16", 0.2, 10, 1, motion_lora=motion, turbo_lora=turbo
        )
        seen.add((w["105:17"]["inputs"]["sampler_name"], w["105:9"]["inputs"]["steps"]))
    assert seen == {("euler", 12)}


def test_eight_steps_changes_the_step_count_and_nothing_else():
    twelve = build_minimax_h3_workflow("p", "9:16", 0.4, 10, 1, turbo_lora=True)
    eight = build_minimax_h3_workflow("p", "9:16", 0.4, 10, 1, turbo_lora=True, steps=8)
    assert eight["105:9"]["inputs"]["steps"] == 8
    eight["105:9"]["inputs"]["steps"] = 12
    assert eight == twelve


def test_eight_steps_applies_to_the_reference_workflow_too():
    workflow = build_minimax_h3_reference_workflow(
        "p", "9:16", 0.4, 10, 1, ["a.png"], turbo_lora=True, steps=8
    )
    assert workflow["124"]["inputs"]["steps"] == 8
    assert workflow["123"]["inputs"]["sampler_name"] == "euler"


def test_steps_have_no_effect_with_every_lora_off():
    """The known-good graph keeps its own 20 steps whatever the request says."""
    workflow = build_minimax_h3_workflow("p", "9:16", 0.2, 10, 1, steps=8)
    assert workflow["105:9"]["inputs"]["steps"] == 20
    assert workflow["105:17"]["inputs"]["sampler_name"] == "res_multistep"


def test_an_unsupported_step_count_is_refused():
    with pytest.raises(ValueError, match="step count"):
        build_minimax_h3_workflow("p", "9:16", 0.2, 10, 1, turbo_lora=True, steps=10)


def test_sparse_attention_is_left_out_unless_asked_for():
    workflow = build_minimax_h3_workflow("p", "9:16", 0.4, 10, 1, turbo_lora=True)
    assert "906" not in workflow
    assert all(n["class_type"] != "BlockSparseAttention" for n in workflow.values())


def test_sparse_attention_goes_last_in_the_model_chain_and_changes_nothing_else():
    dense = build_minimax_h3_workflow("p", "9:16", 0.4, 10, 1, turbo_lora=True)
    sparse = build_minimax_h3_workflow(
        "p", "9:16", 0.4, 10, 1, turbo_lora=True, sparse_attention=True
    )
    patch = sparse.pop("906")
    assert patch["class_type"] == "BlockSparseAttention"
    assert patch["inputs"]["model"] == ["903", 0]
    assert patch["inputs"]["selection"] == "spark-attn"
    assert patch["inputs"]["selection.keep_percent"] == 20.0
    assert sparse["105:16"]["inputs"]["model"] == ["906", 0]
    assert sparse["105:9"]["inputs"]["model"] == ["906", 0]
    sparse["105:16"]["inputs"]["model"] = ["903", 0]
    sparse["105:9"]["inputs"]["model"] = ["903", 0]
    assert sparse == dense


def test_sparse_attention_works_with_every_lora_off():
    """It then patches the model straight from the loader, on the 20-step graph."""
    workflow = build_minimax_h3_workflow("p", "9:16", 0.4, 10, 1, sparse_attention=True)
    assert workflow["906"]["inputs"]["model"] == ["105:6", 0]
    assert workflow["105:16"]["inputs"]["model"] == ["906", 0]
    assert workflow["105:9"]["inputs"]["steps"] == 20


def test_sparse_attention_applies_to_the_reference_workflow_too():
    workflow = build_minimax_h3_reference_workflow(
        "p", "9:16", 0.4, 10, 1, ["a.png"], turbo_lora=True, sparse_attention=True
    )
    assert workflow["906"]["inputs"]["model"] == ["903", 0]
    assert workflow["126"]["inputs"]["model"] == ["906", 0]
    assert workflow["124"]["inputs"]["model"] == ["906", 0]
    # The reference rows stay exact, which is what keeps a likeness.
    assert workflow["906"]["inputs"]["sink_conditioning"] == "exact_kv_and_rows"


def test_loras_apply_to_the_reference_workflow_too():
    workflow = build_minimax_h3_reference_workflow(
        "p", "9:16", 0.2, 10, 1, ["a.png"], motion_lora=True, turbo_lora=True
    )
    assert workflow["901"]["inputs"]["model"] == ["127", 0]
    assert workflow["126"]["inputs"]["model"] == ["903", 0]
    assert workflow["124"]["inputs"]["model"] == ["903", 0]
    assert workflow["123"]["inputs"]["sampler_name"] == "euler"
    assert workflow["124"]["inputs"]["steps"] == 12


def test_m3_unlocked_fills_the_motion_slot_instead_of_hmmotion():
    workflow = build_minimax_h3_workflow(
        "p",
        "9:16",
        0.2,
        10,
        1,
        motion_lora=True,
        turbo_lora=True,
        motion_lora_variant="m3_unlocked",
    )
    assert _loras(workflow) == ["M3_Unlocked_V2.safetensors", TURBO_LORA_NAME]
    assert workflow["901"]["inputs"]["model"] == ["105:6", 0]
    assert workflow["902"]["inputs"]["model"] == ["901", 0]
    assert workflow["901"]["inputs"]["strength_model"] == 1.0
    # Same sampler as hmmotion, so swapping variants changes only the weights.
    assert workflow["105:17"]["inputs"]["sampler_name"] == "euler"
    assert workflow["105:9"]["inputs"]["steps"] == 12


def test_m3_unlocked_applies_to_the_reference_workflow():
    workflow = build_minimax_h3_reference_workflow(
        "p", "9:16", 0.2, 10, 1, ["a.png"], motion_lora=True, motion_lora_variant="m3_unlocked"
    )
    assert _loras(workflow) == ["M3_Unlocked_V2.safetensors"]
    assert workflow["126"]["inputs"]["model"] == ["903", 0]


def test_variant_is_ignored_when_the_motion_lora_is_off():
    workflow = build_minimax_h3_workflow(
        "p", "9:16", 0.2, 10, 1, turbo_lora=True, motion_lora_variant="m3_unlocked"
    )
    assert _loras(workflow) == [TURBO_LORA_NAME]


def test_default_variant_is_still_hmmotion():
    workflow = build_minimax_h3_workflow("p", "9:16", 0.2, 10, 1, motion_lora=True)
    assert _loras(workflow) == [MOTION_LORA_NAME]
    assert MOTION_LORAS["hmmotion"][0] == MOTION_LORA_NAME


def test_style_lora_alone_chains_from_the_unet_and_retunes_the_sampler():
    workflow = build_minimax_h3_workflow("p", "9:16", 0.2, 10, 1, style_lora="flat_anime")
    assert _loras(workflow) == ["FlatAnime_MiniMax_H3.safetensors"]
    assert workflow["904"]["inputs"]["model"] == ["105:6", 0]
    assert workflow["904"]["inputs"]["strength_model"] == 1.0
    assert workflow["903"]["inputs"]["model"] == ["904", 0]
    # Any LoRA takes the accelerated path, so the A/B still isolates the weights.
    assert workflow["105:17"]["inputs"]["sampler_name"] == "euler"
    assert workflow["105:9"]["inputs"]["steps"] == 12


def test_style_lora_sits_between_motion_and_turbo():
    workflow = build_minimax_h3_workflow(
        "p",
        "9:16",
        0.2,
        10,
        1,
        motion_lora=True,
        turbo_lora=True,
        motion_lora_variant="m3_unlocked",
        style_lora="flat_anime",
    )
    assert workflow["901"]["inputs"]["model"] == ["105:6", 0]
    assert workflow["904"]["inputs"]["model"] == ["901", 0]
    assert workflow["902"]["inputs"]["model"] == ["904", 0]
    assert workflow["903"]["inputs"]["model"] == ["902", 0]
    assert workflow["105:16"]["inputs"]["model"] == ["903", 0]


def test_style_lora_applies_to_the_reference_workflow():
    workflow = build_minimax_h3_reference_workflow(
        "p", "9:16", 0.2, 10, 1, ["a.png"], turbo_lora=True, style_lora="flat_anime"
    )
    assert _loras(workflow) == ["FlatAnime_MiniMax_H3.safetensors", TURBO_LORA_NAME]
    assert workflow["904"]["inputs"]["model"] == ["127", 0]
    assert workflow["126"]["inputs"]["model"] == ["903", 0]
    assert workflow["124"]["inputs"]["model"] == ["903", 0]


def test_unknown_style_lora_is_rejected():
    with pytest.raises(ValueError):
        build_minimax_h3_workflow("p", "9:16", 0.2, 10, 1, style_lora="nope")


def test_unknown_motion_variant_is_rejected():
    with pytest.raises(ValueError):
        build_minimax_h3_workflow(
            "p", "9:16", 0.2, 10, 1, motion_lora=True, motion_lora_variant="nope"
        )



def test_astro_realism_loads_in_the_style_slot():
    workflow = build_minimax_h3_workflow(
        "p", "9:16", 0.2, 10, 1, motion_lora=True, style_lora="astro_realism"
    )
    assert _loras(workflow) == [MOTION_LORA_NAME, "AstroRealism_MiniMax_H3.safetensors"]
    assert workflow["904"]["inputs"]["model"] == ["901", 0]
    assert workflow["904"]["inputs"]["strength_model"] == 1.0


def test_unlocked_v3_loads_in_the_motion_slot():
    workflow = build_minimax_h3_workflow(
        "p", "9:16", 0.2, 10, 1, motion_lora=True, motion_lora_variant="unlocked_v3"
    )
    assert _loras(workflow) == ["Minimax_H3_Unlocked_V3.safetensors"]
    assert workflow["901"]["inputs"]["model"] == ["105:6", 0]


def test_detail_lora_stacks_after_style_and_before_turbo():
    workflow = build_minimax_h3_reference_workflow(
        "p",
        "9:16",
        0.2,
        10,
        1,
        ["a.png"],
        motion_lora=True,
        turbo_lora=True,
        style_lora="astro_realism",
        detail_lora="synthp",
    )
    assert _loras(workflow) == [
        MOTION_LORA_NAME,
        "AstroRealism_MiniMax_H3.safetensors",
        "SynthP_MinimaxH3_v1.safetensors",
        TURBO_LORA_NAME,
    ]
    assert workflow["905"]["inputs"]["model"] == ["904", 0]
    assert workflow["902"]["inputs"]["model"] == ["905", 0]


def test_detail_lora_alone_takes_the_accelerated_path():
    workflow = build_minimax_h3_workflow("p", "9:16", 0.2, 10, 1, detail_lora="synthp")
    assert _loras(workflow) == ["SynthP_MinimaxH3_v1.safetensors"]
    assert workflow["905"]["inputs"]["model"] == ["105:6", 0]
    assert workflow["105:9"]["inputs"]["steps"] == 12


def _upload(session, data, filename, content_type="image/png"):
    client = ComfyUIVideoClient("http://comfyui:8188", session=session)
    return asyncio.run(client.upload_image(data, filename, content_type))


def test_uploads_are_named_by_content_so_a_reused_reference_is_stored_once():
    """ComfyUI keeps the file it has when the name and the bytes both match, so the
    same picture must arrive under the same name on every render."""
    session = FakeSession()
    first = _upload(session, b"same bytes", "reference-image-1.png")
    again = _upload(session, b"same bytes", "first-frame.png")
    other = _upload(session, b"other bytes", "reference-image-1.png")
    assert first == again
    assert other != first
    assert re.fullmatch(r"owui-video-[0-9a-f]{32}\.png", first)
    assert re.fullmatch(r"owui-video-[0-9a-f]{32}\.png", other)


def test_upload_names_keep_the_extension_lowercased():
    """LoadAudio picks its decoder by extension, so it has to survive the rename."""
    session = FakeSession()
    assert _upload(session, b"a", "voice-1.WAV", "audio/wav").endswith(".wav")
    assert _upload(session, b"b", "voice-2.mp3", "audio/mpeg").endswith(".mp3")
    assert re.fullmatch(r"owui-video-[0-9a-f]{32}", _upload(session, b"c", "frame"))


def test_uploads_go_to_the_input_folder_and_never_ask_to_overwrite():
    session = FakeSession()
    _upload(session, b"picture", "last-frame.webp", "image/webp")
    method, url, kwargs = session.calls[0]
    assert (method, url) == ("POST", "http://comfyui:8188/api/upload/image")
    assert kwargs["data"] == {"type": "input", "overwrite": "false"}
    name, data, content_type = kwargs["files"]["image"]
    assert (data, content_type) == (b"picture", "image/webp")
    assert name.endswith(".webp")


def test_the_name_comfyui_returns_is_the_one_used():
    """With a name already taken by different bytes, ComfyUI saves under another
    name and says so; the workflow must load that one."""

    class RenamingSession(FakeSession):
        def request(self, method, url, **kwargs):
            self.calls.append((method, url, kwargs))
            return FakeResponse({"name": "owui-video-renamed (1).png"})

    assert _upload(RenamingSession(), b"x", "a.png") == "owui-video-renamed (1).png"
