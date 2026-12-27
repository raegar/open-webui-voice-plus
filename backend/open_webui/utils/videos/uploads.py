"""Removing this app's own uploads from ComfyUI's input folder.

Every render uploads its reference pictures, frames and voices to ComfyUI, which
writes them into its input folder and never removes them. ComfyUI has no request
that deletes an input file, so the app needs the folder itself:
COMFYUI_VIDEO_INPUT_DIR names where the container can see it (a bind mount of the
host's ComfyUI/input). Unset, or not a folder, nothing here ever deletes anything.

Only files the app named itself are touched: owui-video-<32 hex>..., directly in
that folder. Anything else in there belongs to the person who put it there.
"""

import asyncio
import logging
import os
import re
import time
from collections import Counter
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)

INPUT_DIR_ENV = "COMFYUI_VIDEO_INPUT_DIR"

# A leftover is a file from a render this process no longer knows about: the app
# was restarted mid-render, or the delete failed at the time. The age keeps clear
# of anything another process might have uploaded a moment ago.
STALE_AFTER_SECONDS = 60 * 60

# owui-video-<32 hex><ext>; before 2026-12-25, owui-video-<32 hex>-<filename>; and
# ComfyUI's own " (1)" copy of either. No path separators, so never a subfolder.
_OWN_UPLOAD = re.compile(r"owui-video-[0-9a-f]{32}[^/\\\x00]*")

# Uploads that a render in this process still needs, by name. Names are made from
# the file's content, so two renders can share one file.
_in_use: Counter = Counter()


def is_own_upload(name: str) -> bool:
    return isinstance(name, str) and _OWN_UPLOAD.fullmatch(name) is not None


def input_dir() -> Optional[Path]:
    """ComfyUI's input folder as this process sees it, or None when it cannot."""
    configured = os.environ.get(INPUT_DIR_ENV, "").strip()
    if not configured:
        return None
    path = Path(configured)
    return path if path.is_dir() else None


def _delete(folder: Path, names) -> int:
    deleted = 0
    for name in names:
        if not is_own_upload(name) or _in_use[name] > 0:
            continue
        path = folder / name
        try:
            # A link is not followed: only a real file in this folder is removed.
            if path.is_symlink() or not path.is_file():
                continue
            path.unlink()
            deleted += 1
        except OSError:
            log.warning("Could not delete %s from ComfyUI's input folder", name, exc_info=True)
    return deleted


def _stale_names(folder: Path, older_than: float) -> list[str]:
    names = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    if (
                        is_own_upload(entry.name)
                        and entry.is_file(follow_symlinks=False)
                        and entry.stat(follow_symlinks=False).st_mtime < older_than
                    ):
                        names.append(entry.name)
                except OSError:
                    continue
    except OSError:
        log.warning("Could not list ComfyUI's input folder", exc_info=True)
    return names


class InputUploads:
    """The uploads of one render. They are kept while it runs and deleted when it
    ends, however it ends; leftovers of renders that never got that far go too.

        async with InputUploads() as uploads:
            uploads.keep(name)      # before and after each upload
    """

    def __init__(self):
        self._names: list[str] = []

    def keep(self, name: str) -> None:
        if name and name not in self._names:
            self._names.append(name)
            _in_use[name] += 1

    async def __aenter__(self) -> "InputUploads":
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        names, self._names = self._names, []
        for name in names:
            _in_use[name] -= 1
            if _in_use[name] <= 0:
                del _in_use[name]
        try:
            folder = input_dir()
            if folder is None:
                return
            deleted = _delete(folder, names)
            # Listing can be slow on a big folder, so it runs off the event loop.
            # Deleting does not: a render that starts meanwhile must be seen.
            stale = await asyncio.to_thread(
                _stale_names, folder, time.time() - STALE_AFTER_SECONDS
            )
            deleted += _delete(folder, stale)
            if deleted:
                log.info("Deleted %d upload(s) from ComfyUI's input folder", deleted)
        except Exception:
            # Housekeeping must never cost the render its result.
            log.exception("Could not clean ComfyUI's input folder")
