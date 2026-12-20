"""Start the CatalystIQ viewer.

    python3 -m catalystiq.viewer                  # opens http://localhost:8501 in your browser
    python3 -m catalystiq.viewer --port 8502      # another port
    python3 -m catalystiq.viewer --db other.db    # view another database file
    python3 -m catalystiq.viewer --ipo-db ipo.db  # the IPOs page reads this IPO database instead
    python3 -m catalystiq.viewer --no-browser     # just start the server

Stop it with Ctrl+C. The viewer only reads the database.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = Path(__file__).resolve().parent / "app.py"


def build_argv(args: argparse.Namespace) -> list[str]:
    return ["streamlit", "run", str(APP), "--server.port", str(args.port),
            "--server.headless", "true" if args.no_browser else "false"]


def parse(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python3 -m catalystiq.viewer",
                                description="Open the read-only CatalystIQ viewer in your browser.")
    p.add_argument("--port", type=int, default=8501, help="port to serve on (default 8501)")
    p.add_argument("--db", help="database file to view (default data/catalystiq.db)")
    p.add_argument("--ipo-db", help="IPO database file for the IPOs page (default data/ipo.db)")
    p.add_argument("--no-browser", action="store_true", help="start the server without opening a browser tab")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse(argv)
    try:
        from streamlit.web import cli as stcli
    except ImportError:
        print("Streamlit is not installed. Install the requirements first:\n"
              "    python3 -m pip install -r requirements.txt", file=sys.stderr)
        return 1
    if args.db:
        os.environ["CATALYSTIQ_DB"] = str(Path(args.db).expanduser().resolve())
    if args.ipo_db:
        os.environ["CATALYSTIQ_IPO_DB"] = str(Path(args.ipo_db).expanduser().resolve())
    os.chdir(ROOT)                      # Streamlit reads the theme from ./.streamlit/config.toml
    sys.argv = build_argv(args)
    return stcli.main()


if __name__ == "__main__":
    sys.exit(main())
