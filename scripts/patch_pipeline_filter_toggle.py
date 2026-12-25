"""Make upstream's pipeline filters honour the chat's filter toggles.

Run at image build time against the base image's routers/pipelines.py. Upstream
applies every pipeline filter to every chat, so the Memory toggle in Integrations had
no effect on the persistent memory pipeline: it recorded every chat whatever the
toggle said. After this patch a pipeline filter whose model row is marked toggleable
(meta.toggle) only runs when the request's filter_ids name it. Our middleware puts
the chat's filter_ids on the inlet payload, and the browser sends them with the
completed-chat request that drives the outlet.

A request that carries no filter_ids at all (a background task such as a title or an
emoji, or an outside client of the completed-chat endpoint) has switched nothing on,
so toggleable filters do not see it either: recording is opt-in.

Fails the build if upstream's layout has moved, rather than silently recording again.
"""

import sys

PATH = sys.argv[1] if len(sys.argv) > 1 else "/app/backend/open_webui/routers/pipelines.py"

# newline="" keeps the file's line endings as they are, on Windows too.
source = open(PATH, encoding="utf-8", newline="").read()

CALL = "sorted_filters = get_sorted_filters(model_id, models)"
if source.count(CALL) != 2:
    sys.exit(f"pipelines.py: expected 2 calls to get_sorted_filters, found {source.count(CALL)}")
source = source.replace(
    CALL, "sorted_filters = get_sorted_filters(model_id, models, payload.get('filter_ids'))"
)

source += '''


# --- open-webui-voice-plus: filter toggles for pipeline filters ---------------------
# Written by scripts/patch_pipeline_filter_toggle.py, which also rewrote the two
# get_sorted_filters calls above. Change the script, not this file.
_upstream_get_sorted_filters = get_sorted_filters


def _is_toggleable_pipeline(pipeline_id):
    """Whether this pipeline's model row is marked toggleable (meta.toggle)."""
    from open_webui.models.models import Models

    model = Models.get_model_by_id(pipeline_id)
    meta = getattr(model, 'meta', None) if model else None
    return bool(getattr(meta, 'toggle', False)) if meta else False


def get_sorted_filters(model_id, models, filter_ids=None):
    """Upstream's filters, minus toggleable ones the request has not switched on.

    filter_ids is the request's selection. Anything but a list of ids (None, when
    the caller sent no selection at all) switches nothing on: a toggleable filter
    is opt-in, so it never runs by default.
    """
    filters = _upstream_get_sorted_filters(model_id, models)
    selected = filter_ids if isinstance(filter_ids, (list, tuple, set, frozenset)) else ()
    return [f for f in filters if f['id'] in selected or not _is_toggleable_pipeline(f['id'])]
'''

open(PATH, "w", encoding="utf-8", newline="").write(source)
print("pipelines.py patched: toggleable pipeline filters follow filter_ids")
