"""Serve the local browser and round API in one loopback process."""

import argparse
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse

from .question_bank import DiskQuestionBankProvider
from .round_api import create_round_router

ROOT = Path(__file__).resolve().parents[1]
BROWSER = ROOT / "browser"
DEFAULT_BANK = ROOT / "data" / "questions.parquet"


def create_app(bank_path: Path) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(create_round_router(DiskQuestionBankProvider(bank_path)))

    @app.get("/")
    def index():
        return FileResponse(BROWSER / "index.html", media_type="text/html")

    @app.get("/styles.css")
    def styles():
        return FileResponse(BROWSER / "styles.css", media_type="text/css")

    @app.get("/round.mjs")
    def browser_module():
        return FileResponse(BROWSER / "round.mjs", media_type="text/javascript")

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000, help="loopback port (default: 8000)")
    parser.add_argument(
        "--bank-path",
        type=Path,
        default=DEFAULT_BANK,
        help="local Parquet file (default: data/questions.parquet at the repository root)",
    )
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    uvicorn.run(
        create_app(args.bank_path),
        host="127.0.0.1",
        port=args.port,
        workers=1,
        access_log=False,
    )


if __name__ == "__main__":
    main()
