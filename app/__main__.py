"""Entry point: `python -m app` serves the API and the built frontend."""
import argparse
import threading
import webbrowser

import uvicorn

HOST = "127.0.0.1"  # local only, never bind to 0.0.0.0


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app", description="JobHub")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser tab")
    args = parser.parse_args()

    if not args.no_browser:
        threading.Timer(1.2, webbrowser.open, [f"http://localhost:{args.port}"]).start()
    uvicorn.run("app.main:app", host=HOST, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
