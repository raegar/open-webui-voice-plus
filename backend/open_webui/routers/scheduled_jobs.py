import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from open_webui.models.chats import Chats
from open_webui.models.scheduled_jobs import (
    ScheduledJobEnabledForm,
    ScheduledJobForm,
    ScheduledJobModel,
    ScheduledJobs,
)
from open_webui.utils.auth import get_verified_user
from open_webui.utils.schedule_rules import clean_job_fields

log = logging.getLogger(__name__)
router = APIRouter()


def _checked(form_data: ScheduledJobForm) -> ScheduledJobForm:
    """The form tidied for saving, or a 400 whose detail is a sentence for the page.

    Without this an impossible time or schedule was saved, shown as enabled, and
    never fired.
    """
    try:
        return ScheduledJobForm(**clean_job_fields(form_data.model_dump()))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


def _require_chat(chat_id: str, user_id: str) -> None:
    if not Chats.get_chat_by_id_and_user_id(chat_id, user_id):
        raise HTTPException(status_code=400, detail="The chosen chat was not found")


@router.get("/", response_model=list[ScheduledJobModel])
async def list_scheduled_jobs(user=Depends(get_verified_user)):
    return ScheduledJobs.get_by_user_id(user.id)


@router.post("/", response_model=ScheduledJobModel)
async def create_scheduled_job(form_data: ScheduledJobForm, user=Depends(get_verified_user)):
    form_data = _checked(form_data)
    _require_chat(form_data.chat_id, user.id)
    return ScheduledJobs.create(user.id, form_data)


@router.get("/{id}", response_model=ScheduledJobModel)
async def get_scheduled_job(id: str, user=Depends(get_verified_user)):
    job = ScheduledJobs.get_by_id(id)
    if not job or job.user_id != user.id:
        raise HTTPException(status_code=404, detail="Not found")
    return job


@router.put("/{id}", response_model=ScheduledJobModel)
async def update_scheduled_job(
    id: str, form_data: ScheduledJobForm, user=Depends(get_verified_user)
):
    job = ScheduledJobs.get_by_id(id)
    if not job or job.user_id != user.id:
        raise HTTPException(status_code=404, detail="Not found")
    form_data = _checked(form_data)
    # Only a change of chat is checked, so a job whose chat was deleted can
    # still be edited or switched off.
    if form_data.chat_id != job.chat_id:
        _require_chat(form_data.chat_id, user.id)
    updated = ScheduledJobs.update(id, form_data)
    if not updated:
        raise HTTPException(status_code=500, detail="Update failed")
    return updated


@router.delete("/{id}")
async def delete_scheduled_job(id: str, user=Depends(get_verified_user)):
    job = ScheduledJobs.get_by_id(id)
    if not job or job.user_id != user.id:
        raise HTTPException(status_code=404, detail="Not found")
    ScheduledJobs.delete(id)
    return {"ok": True}


@router.post("/{id}/run")
async def run_scheduled_job_now(request: Request, id: str, user=Depends(get_verified_user)):
    job = ScheduledJobs.get_by_id(id)
    if not job or job.user_id != user.id:
        raise HTTPException(status_code=404, detail="Not found")

    from open_webui.utils.scheduler import start_job

    if not start_job(request.app, job):
        raise HTTPException(status_code=409, detail="This job is already running")
    return {"ok": True, "message": "Job triggered"}


@router.post("/{id}/enabled", response_model=ScheduledJobModel)
async def set_scheduled_job_enabled(
    id: str, form_data: ScheduledJobEnabledForm, user=Depends(get_verified_user)
):
    """Switch a job on or off. Unlike PUT this does not re-check the other
    fields, so a job saved before the form was checked can still be turned off."""
    job = ScheduledJobs.get_by_id(id)
    if not job or job.user_id != user.id:
        raise HTTPException(status_code=404, detail="Not found")
    updated = ScheduledJobs.set_enabled(id, form_data.enabled)
    if not updated:
        raise HTTPException(status_code=500, detail="Update failed")
    return updated
