"""Give a clear error when a voice recording is empty or unreadable.

Run at image build time against the base image's routers/audio.py. Upstream's
transcribe() passes the result of convert_audio_to_mp3() straight on, and that
returns None when ffmpeg cannot read the upload (an empty recording, for one).
The next step then fails with "stat: path should be string, bytes, os.PathLike
or integer, not NoneType", which says nothing about the real problem. After this
patch an empty upload, or one ffmpeg cannot read, gets a 400 that says so.

Fails the build if upstream's layout has moved.
"""

import re
import sys

PATH = sys.argv[1] if len(sys.argv) > 1 else "/app/backend/open_webui/routers/audio.py"

source = open(PATH, encoding="utf-8").read()

PATTERN = re.compile(
    r"^(?P<indent>[ \t]+)if is_audio_conversion_required\(file_path\):\n"
    r"(?P=indent)[ \t]+file_path = convert_audio_to_mp3\(file_path\)\n",
    re.MULTILINE,
)
matches = PATTERN.findall(source)
if len(matches) != 1:
    sys.exit(f"audio.py: expected 1 conversion step in transcribe(), found {len(matches)}")


def replacement(match):
    i = match.group("indent")
    return (
        f"{i}if os.path.getsize(file_path) == 0:\n"
        f"{i}    raise HTTPException(\n"
        f"{i}        status_code=status.HTTP_400_BAD_REQUEST,\n"
        f"{i}        detail='The recording was empty: no audio reached the server. Check the microphone and try again.',\n"
        f"{i}    )\n"
        f"\n"
        f"{i}if is_audio_conversion_required(file_path):\n"
        f"{i}    converted_path = convert_audio_to_mp3(file_path)\n"
        f"{i}    if converted_path is None:\n"
        f"{i}        raise HTTPException(\n"
        f"{i}            status_code=status.HTTP_400_BAD_REQUEST,\n"
        f"{i}            detail='The recording could not be read as audio.',\n"
        f"{i}        )\n"
        f"{i}    file_path = converted_path\n"
    )


source = PATTERN.sub(replacement, source)

open(PATH, "w", encoding="utf-8").write(source)
print("audio.py patched: empty or unreadable recordings get a clear 400")
