from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ProjectCreate(BaseModel):
    name: str


class Project(BaseModel):
    id: int
    name: str
    created_at: datetime


class ProjectFile(BaseModel):
    name: str
    size: int
    type: str
    source: str = "original"


class ProjectDetails(Project):
    files: list[ProjectFile] = Field(default_factory=list)


class ProfanityDictionary(BaseModel):
    pl: list[str]
    en: list[str]


class ProfileName(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ModuleRunRequest(BaseModel):
    project_id: int
    filename: str
    parameters: dict[str, Any] = Field(default_factory=dict)


class ModuleJobStatus(BaseModel):
    job_id: str
    module_id: str
    project_id: int
    filename: str
    created_at: datetime
    status: str
    progress: float
    message: str
    output_files: list[str]
    error: str | None
