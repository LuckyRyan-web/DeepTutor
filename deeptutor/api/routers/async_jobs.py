"""HTTP access to workspace-scoped async jobs."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from deeptutor.multi_user.context import get_current_user
from deeptutor.services.async_jobs import AsyncJobConflictError, AsyncJobError, get_async_job_service

router = APIRouter()


def _current_actor() -> tuple[str, bool]:
    user = get_current_user()
    return user.id, user.is_admin


def _require_visible(job: dict | None) -> dict:
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    user_id, is_admin = _current_actor()
    owner = str(job.get("owner_user_id") or "")
    if not is_admin and owner and owner != user_id:
        raise HTTPException(status_code=403, detail="Not allowed to access this job")
    return job


@router.get("")
async def list_jobs(
    scope_key: str | None = Query(default=None),
    scope_prefix: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict:
    user_id, is_admin = _current_actor()
    try:
        jobs = get_async_job_service().list_jobs(
            scope_key=scope_key,
            scope_prefix=scope_prefix,
            status=status,
            limit=limit,
            owner_user_id=user_id,
            is_admin=is_admin,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"jobs": jobs}


@router.get("/active")
async def get_active_job(scope_key: str = Query(..., min_length=1)) -> dict:
    job = get_async_job_service().get_active_job(scope_key)
    if job is not None:
        job = _require_visible(job)
    return {"job": job}


@router.get("/{job_id}")
async def get_job(job_id: str) -> dict:
    job = _require_visible(get_async_job_service().get_job(job_id))
    return {"job": job}


@router.post("/{job_id}/cancel")
async def cancel_job(job_id: str) -> dict:
    user_id, is_admin = _current_actor()
    service = get_async_job_service()
    existing = service.get_job(job_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Job not found")
    _require_visible(existing)
    try:
        job = await service.cancel_job(job_id, requester_user_id=user_id, is_admin=is_admin)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except AsyncJobError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"job": job}