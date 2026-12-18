"""Starts the local web interface (it always starts in paper trading).

Usage:  python scripts/run_web.py [--port 8765] [--no-browser]

It opens your browser on http://127.0.0.1:<port>/ . The page works only on this computer: the server listens on
127.0.0.1 and refuses any other host name. Stop it with Ctrl+C in this window, or by closing the window.
Exit codes: 0 stopped normally; 1 could not start (no free port, or files missing); 3 configuration error.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

DEFAULT_PORT = 8765


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description="Local web interface of the trading system (always starts in paper trading).")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"first port to try (default {DEFAULT_PORT})")
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser by itself")
    args = parser.parse_args(argv)
    try:
        from tsystem.config.config import ConfigError, load_config, validate_config
        from tsystem.web.server import STATIC_DIR, serve
    except ModuleNotFoundError as exc:
        print(f"ERROR: a required library is missing ({exc.name}).")
        print("Install the libraries of the kit with this command, then start again:")
        print("    python -m pip install -r requirements.txt")
        return 1
    if not 1024 <= args.port <= 65500:
        print("ERROR: the port must be between 1024 and 65500.")
        return 1
    if not (STATIC_DIR / "index.html").is_file():
        print(f"ERROR: the page files are missing ({STATIC_DIR}). Copy the whole kit folder again.")
        return 1
    try:
        validate_config(load_config(root))
    except ConfigError as exc:
        # The interface still opens, because it shows this same problem in a red banner; but say it here too.
        print(f"WARNING: the configuration has a problem: {exc}")
        print("The page will open and show it. Fix the file, then press Refresh.")
    return serve(root, args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    sys.exit(main())
