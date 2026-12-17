"""Serve the local browser and round API in one loopback process."""

import argparse
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse

ROOT = Path(__file__).resolve().parents[1]
BROWSER = ROOT / "browser"
DEFAULT_BANK = ROOT / "data" / "questions.parquet"
LOOPBACK = "127.0.0.1"


def _gui_app(*, redirect_slashes: bool = True) -> FastAPI:
    app = FastAPI(
        docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=redirect_slashes
    )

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


def create_app(bank_path: Path) -> FastAPI:
    from .question_bank import DiskQuestionBankProvider
    from .round_api import create_round_router

    app = _gui_app()
    app.include_router(create_round_router(DiskQuestionBankProvider(bank_path)))
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000, help="loopback port (default: 8000)")
    parser.add_argument(
        "--bank-path",
        type=Path,
        help="local Parquet file (default: data/questions.parquet at the repository root)",
    )
    parser.add_argument(
        "--cloud-relay", action="store_true",
        help="serve the GUI with the fixed loopback Cloud Run CLI proxy instead of a local bank",
    )
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if args.cloud_relay:
        from .local_relay import PROXY_PORT, install_relay

        if args.bank_path is not None:
            parser.error("--bank-path cannot be used with --cloud-relay")
        if args.port == PROXY_PORT:
            parser.error("--cloud-relay requires a GUI port different from the proxy port")
        app = _gui_app(redirect_slashes=False)
        install_relay(app, args.port)
    else:
        app = create_app(args.bank_path or DEFAULT_BANK)
    uvicorn.run(
        app,
        host=LOOPBACK,
        port=args.port,
        workers=1,
        access_log=False,
        proxy_headers=not args.cloud_relay,
    )


if __name__ == "__main__":
    main()
