"""Endpoint project + statistik dashboard."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.schemas import ProjectCreate, ProjectUpdate
from app.storage.db import db_dependency
from app.storage.repo import (
    create_project,
    dashboard_stats,
    delete_project,
    get_project_detail,
    get_project_or_404,
    list_projects,
    project_to_dict,
)
from app.video_import import cleanup_project_media

router = APIRouter(tags=["projects"])


@router.get("/dashboard")
def get_dashboard(session: Session = Depends(db_dependency)) -> dict:
    return dashboard_stats(session)


@router.get("/projects")
def get_projects(session: Session = Depends(db_dependency)) -> dict:
    return {"items": list_projects(session)}


@router.post("/projects", status_code=status.HTTP_201_CREATED)
def post_project(payload: ProjectCreate, session: Session = Depends(db_dependency)) -> dict:
    project = create_project(session, payload.name, payload.description)
    session.commit()
    return project_to_dict(project)


@router.get("/projects/{project_id}")
def get_project(project_id: str, session: Session = Depends(db_dependency)) -> dict:
    return get_project_detail(session, project_id)


@router.patch("/projects/{project_id}")
def patch_project(project_id: str, payload: ProjectUpdate, session: Session = Depends(db_dependency)) -> dict:
    project = get_project_or_404(session, project_id)
    if payload.name is not None:
        project.name = payload.name
    if payload.description is not None:
        project.description = payload.description
    if payload.status is not None:
        project.status = payload.status
    session.commit()
    return get_project_detail(session, project_id)


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_project(project_id: str, session: Session = Depends(db_dependency)) -> Response:
    get_project_or_404(session, project_id)
    cleanup_project_media(project_id)
    delete_project(session, project_id)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
