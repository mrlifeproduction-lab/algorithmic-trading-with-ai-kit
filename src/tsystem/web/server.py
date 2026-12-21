"""The local web server (standard library only).

Security, in plain words:
- it listens on 127.0.0.1 only: nobody on your network or on the internet can reach it;
- every request must carry a «Host» name of this computer (protects against DNS rebinding);
- every request that CHANGES something (run a command, save settings) must carry the secret session token that the
  page received when it was opened (protects against another web page that tries to trigger an action);
- the browser can only choose a command from the fixed list in commands.py, never type a command line;
- no value of the .env file is ever read into a page or an answer.
"""
from __future__ import annotations

import hmac
import json
import re
import secrets
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from tsystem.config.config import ConfigError
from tsystem.web import broker_edit, data, mode_edit, settings_edit
from tsystem.web.commands import CommandError, JobManager, public_commands

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
PORT_TRIES = 20
STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_FILES = {"app.css": "text/css; charset=utf-8", "app.js": "text/javascript; charset=utf-8",
                "command.js": "text/javascript; charset=utf-8"}
MAX_BODY = 64 * 1024
APP_CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
           "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
REPORT_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'self'"
JOB_PATH = re.compile(r"^/api/jobs/([0-9a-f]{10})(/stop)?$")


class WebApp:
    """State shared by the requests: the project folder, the session token and the command runner."""

    def __init__(self, root: Path, token: str | None = None) -> None:
        self.root = Path(root).resolve()
        self.token = token or secrets.token_urlsafe(24)
        self.jobs = JobManager(self.root)
        from tsystem.strategies import plugins
        plugins.use_root(self.root)   # the registry looks for custom strategies in THIS project folder
        self.port = 0

    def allowed_hosts(self) -> set[str]:
        return {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

    def allowed_origins(self) -> set[str]:
        return {f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"}

    def index_html(self) -> bytes:
        page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return page.replace("__SESSION_TOKEN__", self.token).encode("utf-8")


def make_handler(app: WebApp) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "TSystemWeb"
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - quiet by design
            return

        # ---------------------------------------------------------------- helpers
        def _send(self, status: int, body: bytes, content_type: str, csp: str = APP_CSP) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", csp)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(data.clean(payload), ensure_ascii=False).encode("utf-8")
            self._send(status, body, "application/json; charset=utf-8")

        def _error(self, status: int, message: str) -> None:
            self._json({"error": message}, status)

        def _host_ok(self) -> bool:
            return (self.headers.get("Host") or "") in app.allowed_hosts()

        def _body(self) -> dict[str, Any]:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError as exc:
                raise CommandError("The request is not valid.") from exc
            if length > MAX_BODY:
                raise CommandError("The request is too large.")
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise CommandError("The request is not valid JSON.") from exc
            if not isinstance(body, dict):
                raise CommandError("The request must be a JSON object.")
            return body

        def _post_allowed(self) -> bool:
            token = self.headers.get("X-Session-Token") or ""
            if not hmac.compare_digest(token.encode("utf-8"), app.token.encode("utf-8")):
                return False
            origin = self.headers.get("Origin")
            return origin is None or origin in app.allowed_origins()

        # ---------------------------------------------------------------- GET
        def do_GET(self) -> None:  # noqa: N802 - name required by the standard library
            if not self._host_ok():
                self._error(HTTPStatus.FORBIDDEN, "Host not allowed.")
                return
            url = urlsplit(self.path)
            path = url.path
            try:
                if path in ("/", "/index.html"):
                    self._send(200, app.index_html(), "text/html; charset=utf-8")
                elif path.startswith("/static/"):
                    self._static(path[len("/static/"):])
                elif path == "/api/overview":
                    self._json(data.overview(app.root))
                elif path == "/api/command":
                    self._json(data.command_center(app.root))
                elif path == "/api/strategies":
                    self._json(data.strategies(app.root))
                elif path == "/api/indicators":
                    self._json(data.indicators(app.root))
                elif path == "/api/commands":
                    self._json({"commands": public_commands()})
                elif path == "/api/settings":
                    self._settings_get()
                elif path == "/api/broker":
                    self._broker_get()
                elif path == "/api/mode":
                    self._json(mode_edit.describe(app.root, self._cfg_or_none()))
                elif path == "/api/jobs":
                    self._json({"jobs": [j.public() | {"output": ""} for j in app.jobs.latest()]})
                elif (job_match := JOB_PATH.match(path)) and not job_match.group(2):
                    self._job_get(job_match.group(1), url.query)
                elif path.startswith("/reports/"):
                    self._report(path[len("/reports/"):])
                else:
                    self._error(HTTPStatus.NOT_FOUND, "Page not found.")
            except Exception as exc:  # noqa: BLE001 - the server must keep running and say what went wrong
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, f"Unexpected error: {type(exc).__name__}: {exc}")

        do_HEAD = do_GET  # noqa: N815

        def _static(self, name: str) -> None:
            if name not in STATIC_FILES or not (STATIC_DIR / name).is_file():
                self._error(HTTPStatus.NOT_FOUND, "File not found.")
                return
            self._send(200, (STATIC_DIR / name).read_bytes(), STATIC_FILES[name])

        def _report(self, name: str) -> None:
            path = data.report_path(app.root, name)
            if path is None:
                self._error(HTTPStatus.NOT_FOUND, "Report not found.")
                return
            kind = "text/html; charset=utf-8" if path.suffix.lower() == ".html" else "text/plain; charset=utf-8"
            self._send(200, path.read_bytes(), kind, REPORT_CSP)

        def _settings_get(self) -> None:
            try:
                cfg = data.load_checked_config(app.root)
            except ConfigError as exc:
                self._error(HTTPStatus.CONFLICT, f"The configuration is not valid: {exc}")
                return
            self._json(settings_edit.describe(app.root, cfg))

        def _cfg_or_none(self) -> Any:
            try:
                return data.load_checked_config(app.root)
            except ConfigError:
                return None

        def _broker_get(self) -> None:
            try:
                cfg = data.load_checked_config(app.root)
            except ConfigError as exc:
                self._error(HTTPStatus.CONFLICT, f"The configuration is not valid: {exc}")
                return
            self._json(broker_edit.describe(app.root, cfg))

        def _job_get(self, job_id: str, query: str) -> None:
            job = app.jobs.get(job_id)
            if job is None:
                self._error(HTTPStatus.NOT_FOUND, "Job not found.")
                return
            try:
                offset = max(0, int(parse_qs(query).get("offset", ["0"])[0]))
            except ValueError:
                offset = 0
            self._json(job.public(offset))

        # ---------------------------------------------------------------- POST
        def do_POST(self) -> None:  # noqa: N802
            if not self._host_ok():
                self._error(HTTPStatus.FORBIDDEN, "Host not allowed.")
                return
            if not self._post_allowed():
                self._error(HTTPStatus.FORBIDDEN, "Session expired or not allowed. Reload the page.")
                return
            path = urlsplit(self.path).path
            try:
                body = self._body()
                if path == "/api/run":
                    job = app.jobs.start(str(body.get("command", "")), body.get("params") or {},
                                         body.get("confirmed") is True)
                    self._json(job.public(), HTTPStatus.ACCEPTED)
                elif path == "/api/settings":
                    changes = settings_edit.apply_changes(app.root, body.get("changes") or {})
                    self._json({"saved": changes})
                elif path == "/api/mode":
                    self._json(mode_edit.apply(app.root, body))
                elif path == "/api/broker":
                    self._json({"saved": broker_edit.apply_changes(app.root, body.get("changes") or {})})
                elif (job_match := JOB_PATH.match(path)) and job_match.group(2):
                    self._json({"stopped": app.jobs.stop(job_match.group(1))})
                else:
                    self._error(HTTPStatus.NOT_FOUND, "Page not found.")
            except (CommandError, settings_edit.SettingsError, broker_edit.BrokerError, mode_edit.ModeRequestError) as exc:
                self._error(HTTPStatus.BAD_REQUEST, str(exc))
            except Exception as exc:  # noqa: BLE001
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, f"Unexpected error: {type(exc).__name__}: {exc}")

    return Handler


def bind(app: WebApp, port: int = DEFAULT_PORT, tries: int = PORT_TRIES) -> ThreadingHTTPServer:
    """Starts listening on the first free port from «port». Port 0 lets the system choose (used by the tests)."""
    last: OSError | None = None
    for candidate in ([0] if port == 0 else range(port, port + tries)):
        try:
            server = ThreadingHTTPServer((HOST, candidate), make_handler(app))
        except OSError as exc:
            last = exc
            continue
        server.daemon_threads = True
        app.port = server.server_address[1]
        return server
    raise OSError(f"No free port found from {port} to {port + tries - 1}: {last}")


def serve(root: Path, port: int = DEFAULT_PORT, open_browser: bool = True) -> int:
    """Runs the server until Ctrl+C. Returns an exit code."""
    app = WebApp(root)
    try:
        from tsystem.execution import trading_mode
        if trading_mode.reset_to_paper_at_start(root):
            print("Live trading was ON: it has been switched OFF. The interface always starts in paper trading.")
    except OSError as exc:
        print(f"ERROR: cannot write state/trading_mode.json: {exc}")
        return 1
    try:
        server = bind(app, port)
    except OSError as exc:
        print(f"ERROR: {exc}")
        return 1
    url = f"http://127.0.0.1:{app.port}/"
    print("Trading system: local web interface (starts in paper trading)")
    print(f"Open this address in your browser: {url}")
    print("It works only on this computer. To stop it, press Ctrl+C in this window or close the window.")
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(serve(Path.cwd()))
