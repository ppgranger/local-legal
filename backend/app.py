"""Assemble les routes et gère la durée de vie du service Public AI."""

import contextlib
import logging
import pathlib
from collections.abc import AsyncIterator

import fastapi
from fastapi import exception_handlers
from fastapi import exceptions
from fastapi import responses
from fastapi import staticfiles
from starlette import types

import affaires
import assistant
import auth
import base_api
import catalog
import config
import db
import directory
import directory_service
import health_api
import history_api
import http_middleware
import indexing_jobs
import personal
import personal_library
import runtime
import sessions

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


@contextlib.asynccontextmanager
async def lifespan(application: fastapi.FastAPI) -> AsyncIterator[None]:
    """Démarre la surveillance et l’arrête avant de fermer PostgreSQL."""
    auth.validate_settings()
    pathlib.Path(config.INDEX_ROOT).mkdir(exist_ok=True, parents=True)
    jobs: indexing_jobs.IndexingJobs = application.state.jobs
    await db.init()
    try:
        await runtime.refresh()
        await jobs.start(await application.state.catalog.list_bases())
        yield
    finally:
        try:
            await jobs.close()
        finally:
            await db.pool.close()


async def validation_error(
    request: fastapi.Request, exc: exceptions.RequestValidationError
) -> responses.Response:
    """Évite de renvoyer les valeurs rejetées des champs confidentiels."""
    if request.url.path.startswith(("/admin/", "/session", "/me/password")):
        return responses.JSONResponse(
            {"detail": "Vérifiez les champs saisis et leur format."}, 422
        )
    return await exception_handlers.request_validation_exception_handler(
        request, exc
    )


class NoCacheStaticFiles(staticfiles.StaticFiles):
    """Demande au navigateur de revalider les ressources de l’interface."""

    async def get_response(
        self, path: str, scope: types.Scope
    ) -> responses.Response:
        """Préserve les en-têtes de validation des fichiers statiques."""
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def create_app(
    *,
    jobs: indexing_jobs.IndexingJobs | None = None,
    registry: catalog.Registry = affaires,
) -> fastapi.FastAPI:
    """Assemble une application avec son propre planificateur et son registre.

    Args:
        jobs: Planificateur facultatif, remplaçable pendant les tests.
        registry: Accès au registre des bases documentaires.

    Returns:
        Application ASGI configurée avant le démarrage de ses services.
    """
    application = fastapi.FastAPI(
        title="Public AI",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    application.exception_handler(exceptions.RequestValidationError)(
        validation_error
    )
    scheduler = jobs if jobs is not None else indexing_jobs.IndexingJobs()
    application.state.jobs = scheduler
    application.state.catalog = catalog.Catalog(registry, scheduler)
    application.state.directory = directory_service.Directory(
        db.pool.connection
    )
    application.state.library = personal_library.Library(db.pool.connection)
    application.state.sessions = sessions.Store()
    application.state.attempts = sessions.LoginAttempts()
    application.middleware("http")(http_middleware.protect)
    for router in (
        auth.router,
        assistant.router,
        directory.router,
        personal.router,
        health_api.router,
        base_api.router,
        history_api.router,
    ):
        application.include_router(router)
    application.mount(
        "/",
        NoCacheStaticFiles(
            directory=pathlib.Path(__file__).parent / "frontend", html=True
        ),
        name="frontend",
    )
    return application


app = create_app()
