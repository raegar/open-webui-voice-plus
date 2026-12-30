import asyncio
import hashlib
import logging
import time
from pathlib import Path, PurePosixPath
from typing import Awaitable, Callable, Optional, Sequence
from urllib.parse import urlencode
from uuid import uuid4

import requests

from open_webui.utils.videos.uploads import InputUploads

log = logging.getLogger(__name__)


class ComfyUIVideoError(RuntimeError):
    pass


class ComfyUIUnavailableError(ComfyUIVideoError):
    """ComfyUI did not answer at all: stopped, restarting or hung."""


class ComfyUIVideoTimeout(ComfyUIVideoError):
    """The render was still going when the time allowed for it ran out."""


# How the wait for a render copes with a ComfyUI that misbehaves.
# Progress checks in a row that may fail before the wait gives up. One slow answer
# while ComfyUI is busy must not abandon a render that is still running; a ComfyUI
# that is gone refuses at once, so this many refusals pass in a few seconds.
MAX_POLL_FAILURES = 5
# ComfyUI keeps its queue and history in memory, so after it restarts it has no
# record of the prompt and would be asked about it until the timeout. A live prompt
# is always either in its queue or in its history, so when the history does not know
# it, the queue is looked at on every Nth check, and the prompt is given up as lost
# when this many looks in a row do not find it.
LOST_PROMPT_CHECK_EVERY = 5
LOST_PROMPT_MISSES = 3
# Tries at fetching a finished output, which nothing else would ever collect.
DOWNLOAD_ATTEMPTS = 3


# MiniMaxH3ReferenceToVideo caps standalone ref_audios at 3 (see its Autogrow template).
MAX_REFERENCE_AUDIOS = 3

# Optional acceleration/motion path, off unless a request asks for it. The base
# graph is left exactly as it was so turning the toggle off reproduces the known
# good 20-step res_multistep result without a rebuild.
MOTION_LORA_NAME = "hmmotion_minimax-h3_epoch12.safetensors"
# Interchangeable motion LoRAs: at most one loads, in the motion slot. Each entry
# is (file, strength, node title). M3 Unlocked ships no recommended strength, so
# it starts at 1.0 like hmmotion. It targets only the MLP fc1/fc2 layers of all
# 50 blocks, which exist in both the FL2VA and Ref2VA diffusion models.
MOTION_LORAS = {
    "hmmotion": (MOTION_LORA_NAME, 1.0, "Load hmmotion LoRA"),
    "m3_unlocked": ("M3_Unlocked_V2.safetensors", 1.0, "Load M3 Unlocked LoRA"),
    # V3 is the same MidLAB LoRA retrained: still no recommended strength, but it
    # now covers attn qkv/out as well as mlp fc1/fc2, in 26 of the 50 blocks.
    "unlocked_v3": (
        "Minimax_H3_Unlocked_V3.safetensors",
        1.0,
        "Load Unlocked V3 LoRA",
    ),
}
DEFAULT_MOTION_LORA_VARIANT = "hmmotion"
# Style LoRAs change the look rather than the motion, so they get their own slot and
# combine with a motion LoRA and turbo. Same (file, strength, node title) shape.
# FlatAnime ships no recommended strength or trigger word, so it starts at 1.0. It
# targets attn qkv/out and mlp fc1/fc2 in all 50 blocks, the same layer set as the
# turbo LoRA, which already loads into both the FL2VA and Ref2VA models.
STYLE_LORAS = {
    "flat_anime": ("FlatAnime_MiniMax_H3.safetensors", 1.0, "Load FlatAnime LoRA"),
    # Astro Realism: no metadata, recommended strength or trigger word either, and
    # the same attn qkv/out + mlp fc1/fc2 layer set across all 50 blocks.
    "astro_realism": (
        "AstroRealism_MiniMax_H3.safetensors",
        1.0,
        "Load Astro Realism LoRA",
    ),
}
# Detail LoRAs teach subject matter rather than a look or motion, so they get a
# third slot and stack with both of the others. SynthP is an ai-toolkit export
# (diffusion_model.* lora_A/lora_B keys), which ComfyUI's generic key map loads;
# it covers attn and mlp in all 50 blocks plus the token refiner, and ships no
# recommended strength or trigger word.
DETAIL_LORAS = {
    "synthp": ("SynthP_MinimaxH3_v1.safetensors", 1.0, "Load SynthP LoRA"),
}
TURBO_LORA_NAME = "minimax_h3_fl2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors"
TURBO_LORA_STRENGTH = 0.5
# Sampler settings recommended alongside the hmmotion LoRA.
MOTION_SAMPLER = "euler"
MOTION_STEPS = 12
# Step counts a request may ask for on the LoRA path. Twelve is the default and the
# figure every earlier clip used. Eight is the turbo LoRA's own design point: on the
# host's card a 10-second 0.4 MP clip took 190 s at 8 against 270 s at 12.
MOTION_STEP_CHOICES = (8, 12)
MOTION_SHIFT_VIDEO = 6.0
# Not part of the recommendation; this is MiniMaxH3SigmaShift's own default.
MOTION_SHIFT_AUDIO = 3.0
# Node ids for the inserted chain, chosen well clear of the graph's own ids.
_LORA_MOTION_NODE = "901"
_LORA_TURBO_NODE = "902"
_SHIFT_NODE = "903"
_LORA_STYLE_NODE = "904"
_LORA_DETAIL_NODE = "905"
_SPARSE_ATTENTION_NODE = "906"
# Block-sparse attention, ComfyUI's built-in "Model Sparse Attention" node (0.50.0 or
# later; an older ComfyUI rejects a workflow that names it). spark-attn needs no
# specially trained weights: each query block keeps this percentage of key blocks
# exactly and sees the rest as one summary. 20 is the node's own default.
SPARSE_ATTENTION_METHOD = "spark-attn"
SPARSE_ATTENTION_KEEP_PERCENT = 20.0


def apply_motion_loras(
    workflow: dict,
    unet_node_id: str,
    model_consumer_ids: "list[str]",
    sampler_node_id: str,
    scheduler_node_id: str,
    motion_lora: bool = True,
    turbo_lora: bool = True,
    motion_lora_variant: str = DEFAULT_MOTION_LORA_VARIANT,
    style_lora: Optional[str] = None,
    detail_lora: Optional[str] = None,
    steps: int = MOTION_STEPS,
) -> dict:
    """Splice the requested LoRAs and a sigma shift between the UNet and the nodes
    that consume it, then switch the sampler to the accelerated settings.

    The sampler settings are deliberately identical for every combination. The
    euler / 12 step / shift 6 figures come from the hmmotion recommendation, and
    holding them constant means switching a LoRA on or off changes only which
    weights are loaded, so the comparison isolates the LoRA. That holds across
    motion variants too. Every LoRA here is model-only, so the CLIP path is
    untouched.

    steps is the one sampler setting a request may change, to a value in
    MOTION_STEP_CHOICES. With every LoRA off the graph keeps its own 20 steps and
    steps has no effect.
    """
    if steps not in MOTION_STEP_CHOICES:
        raise ValueError(f"Unsupported step count: {steps}")
    if style_lora is not None and style_lora not in STYLE_LORAS:
        raise ValueError(f"Unknown style LoRA: {style_lora}")
    if detail_lora is not None and detail_lora not in DETAIL_LORAS:
        raise ValueError(f"Unknown detail LoRA: {detail_lora}")
    if not motion_lora and not turbo_lora and not style_lora and not detail_lora:
        return workflow
    if motion_lora and motion_lora_variant not in MOTION_LORAS:
        raise ValueError(f"Unknown motion LoRA: {motion_lora_variant}")

    source = [unet_node_id, 0]
    if motion_lora:
        lora_name, strength, title = MOTION_LORAS[motion_lora_variant]
        workflow[_LORA_MOTION_NODE] = {
            "inputs": {
                "model": source,
                "lora_name": lora_name,
                "strength_model": strength,
            },
            "class_type": "LoraLoaderModelOnly",
            "_meta": {"title": title},
        }
        source = [_LORA_MOTION_NODE, 0]
    if style_lora:
        lora_name, strength, title = STYLE_LORAS[style_lora]
        workflow[_LORA_STYLE_NODE] = {
            "inputs": {
                "model": source,
                "lora_name": lora_name,
                "strength_model": strength,
            },
            "class_type": "LoraLoaderModelOnly",
            "_meta": {"title": title},
        }
        source = [_LORA_STYLE_NODE, 0]
    if detail_lora:
        lora_name, strength, title = DETAIL_LORAS[detail_lora]
        workflow[_LORA_DETAIL_NODE] = {
            "inputs": {
                "model": source,
                "lora_name": lora_name,
                "strength_model": strength,
            },
            "class_type": "LoraLoaderModelOnly",
            "_meta": {"title": title},
        }
        source = [_LORA_DETAIL_NODE, 0]
    if turbo_lora:
        workflow[_LORA_TURBO_NODE] = {
            "inputs": {
                "model": source,
                "lora_name": TURBO_LORA_NAME,
                "strength_model": TURBO_LORA_STRENGTH,
            },
            "class_type": "LoraLoaderModelOnly",
            "_meta": {"title": "Load turbo LoRA"},
        }
        source = [_LORA_TURBO_NODE, 0]

    workflow[_SHIFT_NODE] = {
        "inputs": {
            "model": source,
            "shift_video": MOTION_SHIFT_VIDEO,
            "shift_audio": MOTION_SHIFT_AUDIO,
        },
        "class_type": "MiniMaxH3SigmaShift",
        "_meta": {"title": "MiniMax H3 Sigma Shift"},
    }
    for node_id in model_consumer_ids:
        workflow[node_id]["inputs"]["model"] = [_SHIFT_NODE, 0]
    workflow[sampler_node_id]["inputs"]["sampler_name"] = MOTION_SAMPLER
    workflow[scheduler_node_id]["inputs"]["steps"] = steps
    return workflow


def apply_sparse_attention(workflow: dict, model_consumer_ids: "list[str]") -> dict:
    """Put the sparse attention patch last in the model chain, after any LoRA and
    the sigma shift, so it works the same with every LoRA on or off.

    Everything but the method and its percentage is the node's default. Under
    min_tokens the node leaves attention dense, so a short clip at 0.2 MP renders
    exactly as it would without it. sink_conditioning keeps the text, voice and
    reference rows exact, which is what holds a reference's likeness and the
    generated sound together.
    """
    source = workflow[model_consumer_ids[0]]["inputs"]["model"]
    workflow[_SPARSE_ATTENTION_NODE] = {
        "inputs": {
            "model": source,
            "selection": SPARSE_ATTENTION_METHOD,
            "selection.keep_percent": SPARSE_ATTENTION_KEEP_PERCENT,
            "start_percent": 0.0,
            "end_percent": 1.0,
            "dense_blocks": "",
            "min_tokens": 12288,
            "extra_tokens": 256,
            "sink_conditioning": "exact_kv_and_rows",
            "verbose": False,
        },
        "class_type": "BlockSparseAttention",
        "_meta": {"title": "Model Sparse Attention"},
    }
    for node_id in model_consumer_ids:
        workflow[node_id]["inputs"]["model"] = [_SPARSE_ATTENTION_NODE, 0]
    return workflow

# Width and height must be multiples of 32. 0.8 MP is the high-quality level: about
# twice the pixels of 0.4 MP, where small and distant faces hold together, at several
# times the render time. docs/video-studio.md has the measured figures.
RESOLUTIONS = {
    ("16:9", 0.2): (608, 352),
    ("16:9", 0.4): (864, 480),
    ("16:9", 0.8): (1184, 672),
    ("9:16", 0.2): (352, 608),
    ("9:16", 0.4): (480, 864),
    ("9:16", 0.8): (672, 1184),
    ("1:1", 0.2): (448, 448),
    ("1:1", 0.4): (640, 640),
    ("1:1", 0.8): (896, 896),
}


def build_minimax_h3_workflow(
    prompt: str,
    aspect_ratio: str,
    megapixels: float,
    duration: int,
    seed: int,
    first_frame_name: Optional[str] = None,
    last_frame_name: Optional[str] = None,
    motion_lora: bool = False,
    turbo_lora: bool = False,
    motion_lora_variant: str = DEFAULT_MOTION_LORA_VARIANT,
    style_lora: Optional[str] = None,
    detail_lora: Optional[str] = None,
    steps: int = MOTION_STEPS,
    sparse_attention: bool = False,
) -> dict:
    try:
        width, height = RESOLUTIONS[(aspect_ratio, megapixels)]
    except KeyError as exc:
        raise ValueError("Unsupported video resolution") from exc

    workflow = {
        "105:6": {
            "inputs": {
                "unet_name": "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
                "weight_dtype": "default",
            },
            "class_type": "UNETLoader",
            "_meta": {"title": "Load Diffusion Model"},
        },
        "105:13": {
            "inputs": {
                "clip_name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
                "type": "minimax",
                "device": "default",
            },
            "class_type": "CLIPLoader",
            "_meta": {"title": "Load CLIP"},
        },
        "105:111": {
            "inputs": {"value": float(duration)},
            "class_type": "PrimitiveFloat",
            "_meta": {"title": "Float (duration)"},
        },
        "105:107": {
            "inputs": {
                "expression": "max(5, round(a * 24)) + (5 - (max(5, round(a * 24)) % 17)) % 17",
                "values.a": ["105:111", 0],
            },
            "class_type": "ComfyMathExpression",
            "_meta": {"title": "Math Expression"},
        },
        "105:104": {
            "inputs": {
                "prompt": prompt,
                "width": width,
                "height": height,
                "length": ["105:107", 1],
                "clip": ["105:13", 0],
                "vae": ["105:11", 0],
            },
            "class_type": "MiniMaxH3ImageToVideo",
            "_meta": {"title": "MiniMax H3 Image to Video"},
        },
        "105:16": {
            "inputs": {"model": ["105:6", 0], "conditioning": ["105:104", 0]},
            "class_type": "BasicGuider",
            "_meta": {"title": "Basic Guider"},
        },
        "105:15": {
            "inputs": {"noise_seed": seed},
            "class_type": "RandomNoise",
            "_meta": {"title": "RandomNoise"},
        },
        "105:9": {
            "inputs": {
                "scheduler": "simple",
                "steps": 20,
                "denoise": 1.0,
                "model": ["105:6", 0],
            },
            "class_type": "BasicScheduler",
            "_meta": {"title": "BasicScheduler"},
        },
        "105:17": {
            "inputs": {"sampler_name": "res_multistep"},
            "class_type": "KSamplerSelect",
            "_meta": {"title": "KSamplerSelect"},
        },
        "105:14": {
            "inputs": {
                "noise": ["105:15", 0],
                "guider": ["105:16", 0],
                "sampler": ["105:17", 0],
                "sigmas": ["105:9", 0],
                "latent_image": ["105:104", 1],
            },
            "class_type": "SamplerCustomAdvanced",
            "_meta": {"title": "SamplerCustomAdvanced"},
        },
        "105:11": {
            "inputs": {"vae_name": "minimax_h3_video_vae_fp16.safetensors"},
            "class_type": "VAELoader",
            "_meta": {"title": "Load VAE"},
        },
        "105:24": {
            "inputs": {"vae_name": "minimax_h3_audio_vae_fp32.safetensors"},
            "class_type": "VAELoader",
            "_meta": {"title": "Load VAE"},
        },
        "105:10": {
            "inputs": {"samples": ["105:14", 0], "vae": ["105:11", 0]},
            "class_type": "VAEDecode",
            "_meta": {"title": "VAE Decode"},
        },
        "105:23": {
            "inputs": {"samples": ["105:14", 0], "vae": ["105:24", 0]},
            "class_type": "VAEDecodeAudio",
            "_meta": {"title": "VAE Decode Audio"},
        },
        "105:91": {
            "inputs": {
                "fps": 24.0,
                "bit_depth": 8,
                "images": ["105:10", 0],
                "audio": ["105:23", 0],
            },
            "class_type": "CreateVideo",
            "_meta": {"title": "Create Video"},
        },
        "92": {
            "inputs": {
                "filename_prefix": "video/MiniMax_H3",
                "format": "auto",
                "codec": "auto",
                "video-preview": "",
                "video": ["105:91", 0],
            },
            "class_type": "SaveVideo",
            "_meta": {"title": "Save Video"},
        },
    }

    if first_frame_name:
        workflow["114"] = {
            "inputs": {"image": first_frame_name},
            "class_type": "LoadImage",
            "_meta": {"title": "Load First Frame"},
        }
        workflow["105:104"]["inputs"]["first_frame"] = ["114", 0]

    if last_frame_name:
        workflow["115"] = {
            "inputs": {"image": last_frame_name},
            "class_type": "LoadImage",
            "_meta": {"title": "Load Last Frame"},
        }
        workflow["105:104"]["inputs"]["last_frame"] = ["115", 0]

    apply_motion_loras(
        workflow,
        "105:6",
        ["105:16", "105:9"],
        "105:17",
        "105:9",
        motion_lora,
        turbo_lora,
        motion_lora_variant,
        style_lora,
        detail_lora,
        steps,
    )
    if sparse_attention:
        apply_sparse_attention(workflow, ["105:16", "105:9"])

    return workflow


def build_minimax_h3_reference_workflow(
    prompt: str,
    aspect_ratio: str,
    megapixels: float,
    duration: int,
    seed: int,
    reference_image_names: Sequence[str],
    reference_audio_names: Sequence[str] = (),
    motion_lora: bool = False,
    turbo_lora: bool = False,
    motion_lora_variant: str = DEFAULT_MOTION_LORA_VARIANT,
    style_lora: Optional[str] = None,
    detail_lora: Optional[str] = None,
    steps: int = MOTION_STEPS,
    sparse_attention: bool = False,
) -> dict:
    """Build the official MiniMax H3 Ref2VA image-reference graph."""
    if not 1 <= len(reference_image_names) <= 9:
        raise ValueError("Reference-to-Video requires between 1 and 9 images")
    if len(reference_audio_names) > MAX_REFERENCE_AUDIOS:
        raise ValueError(
            f"Reference-to-Video accepts at most {MAX_REFERENCE_AUDIOS} voice references"
        )
    try:
        width, height = RESOLUTIONS[(aspect_ratio, megapixels)]
    except KeyError as exc:
        raise ValueError("Unsupported video resolution") from exc

    workflow = {
        "127": {
            "inputs": {
                "unet_name": "minimax_h3_ref2va_pruned_int8_convrot.safetensors",
                "weight_dtype": "default",
            },
            "class_type": "UNETLoader",
            "_meta": {"title": "Load Ref2VA Diffusion Model"},
        },
        "128": {
            "inputs": {
                "clip_name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
                "type": "minimax",
                "device": "default",
            },
            "class_type": "CLIPLoader",
            "_meta": {"title": "Load CLIP"},
        },
        "132": {
            "inputs": {"value": float(duration)},
            "class_type": "PrimitiveFloat",
            "_meta": {"title": "Float (duration)"},
        },
        "131": {
            "inputs": {
                "expression": "max(5, round(a * 24)) + (5 - (max(5, round(a * 24)) % 17)) % 17",
                "values.a": ["132", 0],
            },
            "class_type": "ComfyMathExpression",
            "_meta": {"title": "Math Expression"},
        },
        "119": {
            "inputs": {"vae_name": "minimax_h3_video_vae_fp16.safetensors"},
            "class_type": "VAELoader",
            "_meta": {"title": "Load Video VAE"},
        },
        "120": {
            "inputs": {"vae_name": "minimax_h3_audio_vae_fp32.safetensors"},
            "class_type": "VAELoader",
            "_meta": {"title": "Load Audio VAE"},
        },
        "136": {
            "inputs": {
                "prompt": prompt,
                "width": width,
                "height": height,
                "length": ["131", 1],
                "ref_image_size": "match",
                "clip": ["128", 0],
                "vae": ["119", 0],
                "audio_vae": ["120", 0],
            },
            "class_type": "MiniMaxH3ReferenceToVideo",
            "_meta": {"title": "MiniMax H3 Reference to Video"},
        },
        "129": {
            "inputs": {"noise_seed": seed},
            "class_type": "RandomNoise",
            "_meta": {"title": "RandomNoise"},
        },
        "123": {
            "inputs": {"sampler_name": "res_multistep"},
            "class_type": "KSamplerSelect",
            "_meta": {"title": "KSamplerSelect"},
        },
        "124": {
            "inputs": {
                "scheduler": "simple",
                "steps": 20,
                "denoise": 1.0,
                "model": ["127", 0],
            },
            "class_type": "BasicScheduler",
            "_meta": {"title": "BasicScheduler"},
        },
        "126": {
            "inputs": {"model": ["127", 0], "conditioning": ["136", 0]},
            "class_type": "BasicGuider",
            "_meta": {"title": "Basic Guider"},
        },
        "125": {
            "inputs": {
                "noise": ["129", 0],
                "guider": ["126", 0],
                "sampler": ["123", 0],
                "sigmas": ["124", 0],
                "latent_image": ["136", 1],
            },
            "class_type": "SamplerCustomAdvanced",
            "_meta": {"title": "SamplerCustomAdvanced"},
        },
        "122": {
            "inputs": {"samples": ["125", 0], "vae": ["119", 0]},
            "class_type": "VAEDecode",
            "_meta": {"title": "VAE Decode"},
        },
        "121": {
            "inputs": {"samples": ["125", 0], "vae": ["120", 0]},
            "class_type": "VAEDecodeAudio",
            "_meta": {"title": "VAE Decode Audio"},
        },
        "130": {
            "inputs": {
                "fps": 24.0,
                "bit_depth": 8,
                "images": ["122", 0],
                "audio": ["121", 0],
            },
            "class_type": "CreateVideo",
            "_meta": {"title": "Create Video"},
        },
        "92": {
            "inputs": {
                "filename_prefix": "video/MiniMax_H3_Ref2VA",
                "format": "auto",
                "codec": "auto",
                "video-preview": "",
                "video": ["130", 0],
            },
            "class_type": "SaveVideo",
            "_meta": {"title": "Save Video"},
        },
    }

    for index, image_name in enumerate(reference_image_names):
        node_id = f"ref-image-{index}"
        workflow[node_id] = {
            "inputs": {"image": image_name},
            "class_type": "LoadImage",
            "_meta": {"title": f"Load Reference Image {index + 1}"},
        }
        workflow["136"]["inputs"][f"ref_images.ref_image_{index}"] = [node_id, 0]

    # Voice references ride the sibling autogrow input. The key prefix comes from
    # the node's own TemplatePrefix (prefix="ref_audio_"); a wrong key is silently
    # ignored by ComfyUI rather than erroring, so it has to match exactly.
    for index, audio_name in enumerate(reference_audio_names):
        node_id = f"20{index}"
        workflow[node_id] = {
            "inputs": {"audio": audio_name},
            "class_type": "LoadAudio",
            "_meta": {"title": f"Load Reference Audio {index + 1}"},
        }
        workflow["136"]["inputs"][f"ref_audios.ref_audio_{index}"] = [node_id, 0]

    apply_motion_loras(
        workflow,
        "127",
        ["126", "124"],
        "123",
        "124",
        motion_lora,
        turbo_lora,
        motion_lora_variant,
        style_lora,
        detail_lora,
        steps,
    )
    if sparse_attention:
        apply_sparse_attention(workflow, ["126", "124"])

    return workflow


def find_video_output(history_entry: dict) -> Optional[dict]:
    for node_output in history_entry.get("outputs", {}).values():
        if not isinstance(node_output, dict):
            continue
        for items in node_output.values():
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                suffix = PurePosixPath(item.get("filename", "")).suffix.lower()
                if suffix in {".mp4", ".webm", ".mov", ".mkv"}:
                    return item
    return None


# By the output's own extension: ComfyUI takes the type it sends from its host's
# file associations and falls back to application/octet-stream.
OUTPUT_TYPES_BY_EXTENSION = {
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


def output_content_type(response, filename: str, family: str, default: str) -> str:
    """The type to store a downloaded output under. family is "video" or "image".

    What ComfyUI declares is used when it is of the right family. Otherwise the
    file name decides: a clip stored under any other type would never be listed in
    the studio's history, which only shows video files.
    """
    declared = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if declared.startswith(f"{family}/"):
        return declared
    by_name = OUTPUT_TYPES_BY_EXTENSION.get(PurePosixPath(filename).suffix.lower(), "")
    return by_name if by_name.startswith(f"{family}/") else default


def _execution_error(history_entry: dict) -> Optional[str]:
    """Why a prompt ended without success, or None while it is running or went well.

    ComfyUI records a failed node as an execution_error message and a stopped
    prompt (its own Cancel button, or /interrupt) as execution_interrupted. Both
    leave status_str "error" with completed false, so neither flag is waited for.
    """
    status = history_entry.get("status")
    if not isinstance(status, dict):
        return None
    messages = status.get("messages")
    interrupted = False
    for message in reversed(messages if isinstance(messages, list) else []):
        if not (isinstance(message, (list, tuple)) and len(message) > 1):
            continue
        if message[0] == "execution_error":
            details = message[1] if isinstance(message[1], dict) else {}
            return (
                _one_line(details.get("exception_message"), 500)
                or _one_line(details.get("node_type"), 100)
                or "ComfyUI execution failed"
            )
        if message[0] == "execution_interrupted":
            interrupted = True
    if interrupted:
        return "The render was interrupted in ComfyUI"
    status_str = status.get("status_str")
    if status_str not in (None, "success"):
        return f"ComfyUI execution finished with status {status_str}"
    return None


def _one_line(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _rejection_detail(response) -> str:
    """What ComfyUI said was wrong with a request, as one short line.

    A workflow it cannot validate comes back as HTTP 400 with a JSON body that names
    the node and the value, for example a LoRA file that is not installed. That is
    the part worth showing; "400 Bad Request" says nothing about which file.
    """
    try:
        body = response.json()
    except Exception:
        return ""
    if not isinstance(body, dict):
        return ""
    parts = []
    node_errors = body.get("node_errors")
    if isinstance(node_errors, dict):
        for node_id, info in list(node_errors.items())[:3]:
            if not isinstance(info, dict):
                continue
            for item in (info.get("errors") or [])[:2]:
                if not isinstance(item, dict):
                    continue
                reason = ": ".join(
                    text
                    for text in (
                        _one_line(item.get("message"), 100),
                        _one_line(item.get("details"), 200),
                    )
                    if text
                )
                if reason:
                    parts.append(f"{info.get('class_type') or node_id}: {reason}")
    error = body.get("error")
    # With node errors the top-level details only repeat them.
    if not parts and isinstance(error, dict):
        parts.append(
            ": ".join(
                text
                for text in (
                    _one_line(error.get("message") or error.get("type"), 100),
                    _one_line(error.get("details"), 200),
                )
                if text
            )
        )
    elif not parts and isinstance(error, str):
        parts.append(_one_line(error, 300))
    return "; ".join(part for part in parts if part)[:400]


def _raise_for_comfyui(response, failure: str) -> None:
    """Raise a readable error for an HTTP error status. `failure` is the sentence
    start, for example "ComfyUI rejected the workflow"."""
    status = getattr(response, "status_code", 200)
    if not isinstance(status, int) or status < 400:
        return
    detail = _rejection_detail(response)
    raise ComfyUIVideoError(
        f"{failure}: {detail}" if detail else f"{failure} (HTTP {status})"
    )


class ComfyUIVideoClient:
    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        timeout: int = 600,
        poll_interval: float = 2.0,
        session: Optional[requests.Session] = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self.base_url = base_url.rstrip("/")
        # Every request goes under /api. ComfyUI answers the same routes with and
        # without the prefix up to 0.50.0, which logs the unprefixed ones as
        # deprecated and due for removal. A base URL that already ends in /api is
        # used as it is.
        self.api_url = (
            self.base_url if self.base_url.endswith("/api") else f"{self.base_url}/api"
        )
        self.timeout = timeout
        self.poll_interval = poll_interval
        self.session = session or requests.Session()
        self.sleep = sleep
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    async def _request(self, method: str, path: str, **kwargs):
        kwargs.setdefault("timeout", 30)
        try:
            return await asyncio.to_thread(
                self.session.request,
                method,
                f"{self.api_url}{path}",
                headers=self.headers,
                **kwargs,
            )
        except (requests.ConnectionError, requests.Timeout) as exc:
            # The raw exception names a socket error and a URL path (from Docker it
            # reads "[Errno 101] Network is unreachable"), which looks like broken
            # networking when ComfyUI is simply not running.
            raise ComfyUIUnavailableError(
                f"ComfyUI is not answering at {self.base_url}. Check that it is running."
            ) from exc

    async def upload_image(
        self,
        image_data: bytes,
        filename: str,
        content_type: str,
        uploads: Optional[InputUploads] = None,
    ) -> str:
        """Put one file in ComfyUI's input folder and return the name it got.
        uploads, if given, is told the name so the file is deleted after the render."""
        safe_name = Path(filename).name
        # Named by content, so a picture or voice used in many clips is stored in
        # ComfyUI's input folder once: asked to save a name it already has, ComfyUI
        # compares the bytes and keeps the existing file when they match. A random
        # name per upload left a fresh copy of every reference behind every render.
        # The extension stays because LoadAudio picks its decoder by it.
        digest = hashlib.sha256(image_data).hexdigest()[:32]
        upload_name = f"owui-video-{digest}{Path(safe_name).suffix.lower()}"
        if uploads is not None:
            # Before the request: another render that ends meanwhile must not
            # delete a file ComfyUI is about to say it already has.
            uploads.keep(upload_name)
        response = await self._request(
            "POST",
            "/upload/image",
            files={"image": (upload_name, image_data, content_type)},
            data={"type": "input", "overwrite": "false"},
        )
        _raise_for_comfyui(response, f"ComfyUI refused the upload of {safe_name}")
        name = response.json().get("name")
        if not name:
            raise ComfyUIVideoError("ComfyUI did not return an uploaded image name")
        if uploads is not None:
            uploads.keep(name)
        return name

    async def queue_prompt(self, workflow: dict) -> str:
        """Submit a workflow and return ComfyUI's id for it."""
        response = await self._request(
            "POST",
            "/prompt",
            json={"prompt": workflow, "client_id": str(uuid4())},
        )
        _raise_for_comfyui(response, "ComfyUI rejected the workflow")
        try:
            queued = response.json()
        except ValueError:
            queued = None
        prompt_id = queued.get("prompt_id") if isinstance(queued, dict) else None
        if not prompt_id:
            raise ComfyUIVideoError(
                f"ComfyUI rejected the workflow: {_one_line(queued, 300) or 'no prompt id returned'}"
            )
        return prompt_id

    async def _prompt_in_queue(self, prompt_id: str) -> Optional[bool]:
        """Whether ComfyUI has the prompt waiting or running. None when it could
        not be asked, which must never count as the prompt being gone."""
        try:
            response = await self._request("GET", "/queue")
            _raise_for_comfyui(response, "ComfyUI could not list its queue")
            queue = response.json()
            items = list(queue.get("queue_running") or []) + list(
                queue.get("queue_pending") or []
            )
            # Each item is [number, prompt_id, ...].
            return any(
                isinstance(item, (list, tuple)) and len(item) > 1 and item[1] == prompt_id
                for item in items
            )
        except Exception:
            return None

    async def wait_for_output(
        self,
        prompt_id: str,
        find_output: Callable[[dict], Optional[dict]],
        timeout: float,
        poll_interval: float,
        what: str = "video",
    ) -> dict:
        """Wait for a queued prompt and return the output find_output picks from it.

        Raises ComfyUIVideoTimeout when the time runs out, and ComfyUIVideoError as
        soon as the prompt can no longer produce anything: it failed, was
        interrupted, finished with nothing saved, or ComfyUI lost it or went away.
        """
        deadline = time.monotonic() + timeout
        failures = unknown_polls = misses = 0
        while time.monotonic() < deadline:
            try:
                response = await self._request("GET", f"/history/{prompt_id}")
                _raise_for_comfyui(response, f"ComfyUI could not report on the {what}")
                history = response.json()
                if not isinstance(history, dict):
                    raise ValueError("ComfyUI history was not an object")
            except (ComfyUIVideoError, requests.RequestException, ValueError) as exc:
                failures += 1
                if failures >= MAX_POLL_FAILURES:
                    raise ComfyUIVideoError(
                        f"ComfyUI stopped answering while the {what} was rendering"
                    ) from exc
                await self.sleep(poll_interval)
                continue
            failures = 0
            entry = history.get(prompt_id)
            if isinstance(entry, dict) and entry:
                error = _execution_error(entry)
                if error:
                    raise ComfyUIVideoError(error)
                output = find_output(entry)
                if output:
                    return output
                status = entry.get("status")
                if isinstance(status, dict) and status.get("status_str") == "success":
                    raise ComfyUIVideoError(f"ComfyUI finished without producing a {what}")
            else:
                unknown_polls += 1
                if unknown_polls % LOST_PROMPT_CHECK_EVERY == 0:
                    known = await self._prompt_in_queue(prompt_id)
                    if known:
                        misses = 0
                    elif known is False:
                        misses += 1
                        if misses >= LOST_PROMPT_MISSES:
                            raise ComfyUIVideoError(
                                "ComfyUI no longer has this job (it may have restarted)"
                            )
            await self.sleep(poll_interval)
        raise ComfyUIVideoTimeout(f"The {what} did not finish within {timeout} seconds")

    async def download_output(
        self, output: dict, family: str, default_type: str, what: str = "video"
    ) -> tuple[bytes, str, str]:
        """Fetch a finished output: (bytes, filename, content type)."""
        query = urlencode(
            {
                "filename": output["filename"],
                "subfolder": output.get("subfolder", ""),
                "type": output.get("type", "output"),
            }
        )
        for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
            try:
                response = await self._request("GET", f"/view?{query}")
                break
            except (ComfyUIUnavailableError, requests.RequestException):
                # The render is done and only this request can bring it home, so
                # one dropped connection is not worth losing it over. That
                # includes one cut while the file was coming down, which requests
                # reports as a different error from a refused connection.
                if attempt == DOWNLOAD_ATTEMPTS:
                    raise
                await self.sleep(self.poll_interval)
        _raise_for_comfyui(response, f"ComfyUI could not return the finished {what}")
        content_type = output_content_type(
            response, output["filename"], family, default_type
        )
        return response.content, output["filename"], content_type

    async def cancel_prompt(self, prompt_id: str, interrupt_running: bool) -> None:
        """Take a prompt out of ComfyUI's queue, and stop it if it is rendering and
        interrupt_running is set. Best effort: never raises.

        With interrupt_running false a prompt that has started is left to finish,
        so its file still lands in ComfyUI's output folder.
        """
        try:
            response = await self._request(
                "POST", "/queue", json={"delete": [prompt_id]}, timeout=10
            )
            _raise_for_comfyui(response, "ComfyUI could not remove the prompt from its queue")
            if not interrupt_running:
                return
            # Looked up first so that nothing else is ever interrupted: a ComfyUI
            # too old to take a prompt id here would stop whatever is running.
            response = await self._request("GET", "/queue", timeout=10)
            _raise_for_comfyui(response, "ComfyUI could not list its queue")
            running = response.json().get("queue_running") or []
            if any(
                isinstance(item, (list, tuple)) and len(item) > 1 and item[1] == prompt_id
                for item in running
            ):
                response = await self._request(
                    "POST", "/interrupt", json={"prompt_id": prompt_id}, timeout=10
                )
                _raise_for_comfyui(response, "ComfyUI could not interrupt the render")
        except Exception:
            log.warning("Could not cancel ComfyUI prompt %s", prompt_id, exc_info=True)

    async def free_memory(self) -> None:
        """Ask ComfyUI to unload every model and drop its cached outputs."""
        response = await self._request(
            "POST", "/free", json={"unload_models": True, "free_memory": True}
        )
        _raise_for_comfyui(response, "ComfyUI could not free its memory")

    async def generate(
        self,
        prompt: str,
        aspect_ratio: str,
        megapixels: float,
        duration: int,
        seed: int,
        first_frame: Optional[tuple[bytes, str, str]] = None,
        last_frame: Optional[tuple[bytes, str, str]] = None,
        reference_images: Optional[Sequence[tuple[bytes, str, str]]] = None,
        reference_audios: Optional[Sequence[tuple[bytes, str, str]]] = None,
        motion_lora: bool = False,
        turbo_lora: bool = False,
        motion_lora_variant: str = DEFAULT_MOTION_LORA_VARIANT,
        style_lora: Optional[str] = None,
        detail_lora: Optional[str] = None,
        on_queued: Optional[Callable[[str], None]] = None,
        steps: int = MOTION_STEPS,
        sparse_attention: bool = False,
    ) -> tuple[bytes, str, str]:
        """Render one clip. on_queued is called with ComfyUI's prompt id as soon as
        the workflow is accepted, so the caller can tell which prompt is its job.

        The pictures and voices uploaded for it are deleted from ComfyUI's input
        folder when the render is over, whether it finished, failed or was stopped."""
        async with InputUploads() as uploads:
            return await self._render(
                uploads,
                prompt,
                aspect_ratio,
                megapixels,
                duration,
                seed,
                first_frame,
                last_frame,
                reference_images,
                reference_audios,
                motion_lora,
                turbo_lora,
                motion_lora_variant,
                style_lora,
                detail_lora,
                on_queued,
                steps,
                sparse_attention,
            )

    async def _render(
        self,
        uploads: InputUploads,
        prompt: str,
        aspect_ratio: str,
        megapixels: float,
        duration: int,
        seed: int,
        first_frame: Optional[tuple[bytes, str, str]],
        last_frame: Optional[tuple[bytes, str, str]],
        reference_images: Optional[Sequence[tuple[bytes, str, str]]],
        reference_audios: Optional[Sequence[tuple[bytes, str, str]]],
        motion_lora: bool,
        turbo_lora: bool,
        motion_lora_variant: str,
        style_lora: Optional[str],
        detail_lora: Optional[str],
        on_queued: Optional[Callable[[str], None]],
        steps: int = MOTION_STEPS,
        sparse_attention: bool = False,
    ) -> tuple[bytes, str, str]:
        first_frame_name = (
            await self.upload_image(*first_frame, uploads=uploads) if first_frame else None
        )
        last_frame_name = (
            await self.upload_image(*last_frame, uploads=uploads) if last_frame else None
        )
        reference_image_names = [
            await self.upload_image(*reference_image, uploads=uploads)
            for reference_image in reference_images or []
        ]
        # /upload/image does not validate file type; it writes whatever it is given
        # into ComfyUI's input directory, which is what LoadAudio reads from.
        reference_audio_names = [
            await self.upload_image(*reference_audio, uploads=uploads)
            for reference_audio in reference_audios or []
        ]
        if reference_image_names:
            workflow = build_minimax_h3_reference_workflow(
                prompt,
                aspect_ratio,
                megapixels,
                duration,
                seed,
                reference_image_names,
                reference_audio_names,
                motion_lora,
                turbo_lora,
                motion_lora_variant=motion_lora_variant,
                style_lora=style_lora,
                detail_lora=detail_lora,
                steps=steps,
                sparse_attention=sparse_attention,
            )
        else:
            workflow = build_minimax_h3_workflow(
                prompt,
                aspect_ratio,
                megapixels,
                duration,
                seed,
                first_frame_name,
                last_frame_name,
                motion_lora,
                turbo_lora,
                motion_lora_variant=motion_lora_variant,
                style_lora=style_lora,
                detail_lora=detail_lora,
                steps=steps,
                sparse_attention=sparse_attention,
            )
        prompt_id = await self.queue_prompt(workflow)
        if on_queued is not None:
            try:
                on_queued(prompt_id)
            except Exception:
                log.exception("Could not record ComfyUI prompt %s", prompt_id)
        try:
            output = await self.wait_for_output(
                prompt_id, find_video_output, self.timeout, self.poll_interval
            )
        except ComfyUIVideoTimeout as exc:
            # A prompt that never started would otherwise render later with nobody
            # waiting for it. One that is rendering is left to finish.
            await self.cancel_prompt(prompt_id, interrupt_running=False)
            # Named so the finished file can still be found in ComfyUI's output
            # folder: nothing here collects it once the wait is over.
            raise ComfyUIVideoTimeout(
                f"MiniMax H3 generation did not finish within {self.timeout} seconds"
                f" (ComfyUI prompt {prompt_id})"
            ) from exc
        return await self.download_output(output, "video", "video/mp4")
