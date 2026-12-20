"""Domain-partitioned FastAPI routers for Drawing Studio."""
from __future__ import annotations

import sys


def studio():
    """Return the live backend.main module so tests monkeypatching main.* work transparently."""
    return sys.modules['backend.main']


def register_routes(app) -> None:
    from .auth import router as auth_router
    from .gallery import router as gallery_router
    from .llm import router as llm_router
    from .models import router as models_router
    from .oauth import router as oauth_router
    from .openai_compat import router as openai_router
    from .quickstart import router as quickstart_router
    from .runtime import router as runtime_router
    from .tasks import router as tasks_router
    from .workflows import router as workflows_router

    for router in (
        auth_router,
        oauth_router,
        runtime_router,
        llm_router,
        models_router,
        workflows_router,
        tasks_router,
        gallery_router,
        openai_router,
        quickstart_router,
    ):
        app.include_router(router)
