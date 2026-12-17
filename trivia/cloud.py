"""Compose the API-only ASGI app with an explicit Cloud Storage bank pin."""

import os

from fastapi import FastAPI

from .gcs_bank import GCSQuestionBankProvider
from .round_api import create_round_router


def create_app() -> FastAPI:
    bucket = os.environ.get("TRIVIA_BANK_BUCKET", "")
    object_name = os.environ.get("TRIVIA_BANK_OBJECT", "")
    generation = os.environ.get("TRIVIA_BANK_GENERATION", "")
    try:
        if not generation.isascii() or not generation.isdecimal():
            raise ValueError
        provider = GCSQuestionBankProvider(bucket, object_name, int(generation))
    except ValueError:
        pass
    else:
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        app.include_router(create_round_router(provider))
        return app
    raise ValueError(
        "Set TRIVIA_BANK_BUCKET, TRIVIA_BANK_OBJECT and a positive TRIVIA_BANK_GENERATION."
    )
