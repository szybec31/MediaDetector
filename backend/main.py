import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api import dictionary, modules, profiles, projects
from services.face_recognition import get_face_analyzer
from services.module_jobs import cancel_all_jobs, load_jobs
from services.profiles import ProfileStorageError
from services.project_files import InvalidFilenameError
from services.projects import ProjectStorageError

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s: %(name)s: %(message)s",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_jobs()
    # Model ładuje się od razu, żeby pierwsze zdjęcie profilu nie czekało.
    get_face_analyzer()

    yield

    cancel_all_jobs()


app = FastAPI(title="MediaDetector", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

for module in (projects, dictionary, profiles, modules):
    app.include_router(module.router)


@app.exception_handler(InvalidFilenameError)
def handle_invalid_filename(request: Request, error: InvalidFilenameError):
    return JSONResponse(status_code=400, content={"detail": str(error)})


@app.exception_handler(ProjectStorageError)
@app.exception_handler(ProfileStorageError)
def handle_storage_error(request: Request, error: RuntimeError):
    return JSONResponse(status_code=500, content={"detail": str(error)})


@app.get("/")
def root():
    return {"message": "MediaDetector API działa!"}
