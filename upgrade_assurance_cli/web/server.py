"""The HTTP server for the web interface.

This tool handles firewall logins and can export and change files, so the server is deliberately strict:

* it listens on this machine only (127.0.0.1) unless started with --allow-remote
* every request needs a random token. The link printed at start-up carries it; the first visit trades it for a cookie
* requests whose Host header is not this server are refused (this defeats DNS-rebinding attacks from other websites)
* requests that carry an Origin from another site are refused, and writes must be JSON
* responses forbid framing and any script that is not served from here, and are never cached
* request URLs are not logged, since the first one contains the token
"""

import hmac
import json
import pathlib
import secrets
import socket
import threading
import webbrowser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable
from urllib.parse import parse_qs, unquote, urlparse

from upgrade_assurance_cli.cli.utils import log
from upgrade_assurance_cli.web.service import ApiError, Service

STATIC = pathlib.Path(__file__).parent / "static"
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
}
MAX_BODY = 1_000_000
COOKIE = "ua_token"
LOOPBACK = ("127.0.0.1", "localhost", "::1")

SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
}

LOCKED_PAGE = b"""<!doctype html><meta charset="utf-8"><title>Locked</title>
<body style="font-family:system-ui;max-width:34rem;margin:15vh auto;padding:0 1rem;color:#334">
<h2>This page needs its access link</h2>
<p>Open the full link that <code>assurance-cli web</code> printed in your terminal. It contains a one-time
token that keeps other programs and websites out.</p></body>"""


class WebServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, service: Service, token: str, check_host: bool = True):
        super().__init__(address, Handler)
        self.service = service
        self.token = token
        self.check_host = check_host
        port = self.server_address[1]
        self.allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}


class Handler(BaseHTTPRequestHandler):
    server_version = "UpgradeAssurance"
    protocol_version = "HTTP/1.1"
    server: WebServer

    def log_message(self, *args):  # request URLs hold the token, so nothing is logged
        pass

    # ---- plumbing -----------------------------------------------------------------------------------------

    def _send(
        self, status: int, body: bytes, content_type: str, headers: dict | None = None
    ):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in {**SECURITY_HEADERS, **(headers or {})}.items():
            self.send_header(key, value)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, data, headers: dict | None = None):
        self._send(
            status, json.dumps(data, default=str).encode(), "application/json", headers
        )

    def _error(self, status: int, message: str):
        self._json(status, {"error": message})

    def _host_ok(self) -> bool:
        return (
            not self.server.check_host
            or self.headers.get("Host", "") in self.server.allowed_hosts
        )

    def _authed(self) -> bool:
        token = self.server.token
        header = self.headers.get("X-UA-Token")
        if header and hmac.compare_digest(header, token):
            return True
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        morsel = cookie.get(COOKIE)
        return bool(morsel and hmac.compare_digest(morsel.value, token))

    def _guard(self) -> bool:
        """The checks every request must pass. Sends the refusal and returns False if one fails."""
        if not self._host_ok():
            self._error(403, "Unexpected Host header")
            return False
        return True

    # ---- GET ----------------------------------------------------------------------------------------------

    def do_GET(self):
        if not self._guard():
            return
        url = urlparse(self.path)
        query = parse_qs(url.query)

        if url.path == "/" and "token" in query:
            if hmac.compare_digest(query["token"][0], self.server.token):
                cookie = (
                    f"{COOKIE}={self.server.token}; HttpOnly; SameSite=Strict; Path=/"
                )
                self._send(
                    302, b"", "text/plain", {"Location": "/", "Set-Cookie": cookie}
                )
            else:
                self._send(401, LOCKED_PAGE, "text/html; charset=utf-8")
            return

        if not self._authed():
            if url.path.startswith("/api/"):
                self._error(401, "Not authorized")
            else:
                self._send(401, LOCKED_PAGE, "text/html; charset=utf-8")
            return

        if url.path in ASSETS:
            name, content_type = ASSETS[url.path]
            self._send(200, (STATIC / name).read_bytes(), content_type)
            return

        try:
            self._api_get(url.path, query)
        except ApiError as e:
            self._error(e.status, e.message)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            log.error("Web request failed", exc_info=True)
            self._error(500, "Something went wrong. See the terminal for details.")

    def _api_get(self, path: str, query: dict):
        service = self.server.service
        if path == "/api/state":
            return self._json(200, service.state())
        if path == "/api/inventory/import/template":
            return self._attachment(
                "device-import-template.csv",
                "text/csv; charset=utf-8",
                service.import_template(),
            )
        if path == "/api/inventory":
            return self._json(200, service.inventory_view())
        if path == "/api/results":
            return self._json(200, service.results())
        if path == "/api/results/post-upgrade":
            return self._json(
                200,
                service.result_post_upgrade(
                    (query.get("device") or [""])[0],
                    (query.get("timestamp") or [""])[0],
                ),
            )
        if path == "/api/results/detail":
            device = (query.get("device") or [""])[0]
            kind = (query.get("type") or [""])[0]
            when = (query.get("timestamp") or [""])[0]
            return self._json(200, service.result_detail(device, kind, when))
        if path == "/api/readiness":
            return self._json(200, service.readiness_info())
        if path == "/api/readiness/results":
            return self._json(200, service.readiness_results())
        if path == "/api/capacity":
            return self._json(200, service.capacity_info())
        if path.startswith("/api/reports/"):
            return self._report(service.report_file(path[len("/api/reports/") :]))
        if path == "/api/files":
            return self._json(200, service.files())
        age = (query.get("max_age") or [None])[0]
        if path == "/api/fleet":
            return self._json(200, service.fleet(age))
        if path.startswith("/api/device/"):
            window = (query.get("window") or [None])[0]
            return self._json(
                200,
                service.device_hub(unquote(path[len("/api/device/") :]), age, window),
            )
        if path == "/api/snapshot":
            hosts = [h for h in (query.get("devices") or [""])[0].split(",") if h]
            return self._json(200, service.snapshot_info(hosts or None))
        if path == "/api/export/post-upgrade":
            name, kind, body = service.postupgrade_export(
                (query.get("device") or [""])[0],
                (query.get("timestamp") or [""])[0],
            )
            return self._attachment(name, kind, body)
        if path == "/api/export/readiness":
            name, kind, body = service.readiness_export(
                (query.get("window") or [None])[0],
                (query.get("device") or [None])[0],
                (query.get("format") or ["csv"])[0],
            )
            return self._attachment(name, kind, body)
        if path == "/api/export/capacity":
            name, kind, body = service.capacity_export(
                (query.get("window") or [None])[0],
                (query.get("device") or [None])[0],
                (query.get("format") or ["pdf"])[0],
            )
            return self._attachment(name, kind, body)
        if path.startswith("/api/window/"):
            return self._json(
                200, service.window_view(unquote(path[len("/api/window/") :]), age)
            )
        if path.startswith("/api/file/"):
            kind, _, name = path[len("/api/file/") :].partition("/")
            return self._download(service.artifact_file(unquote(kind), unquote(name)))
        parts = path.strip("/").split("/")
        if len(parts) >= 3 and parts[:2] == ["api", "jobs"]:
            job = service.get_job(parts[2])
            if len(parts) == 3:
                return self._json(200, job.snapshot())
            if len(parts) == 4 and parts[3] == "events":
                return self._stream(job)
        raise ApiError("Not found", 404)

    def _report(self, file: pathlib.Path):
        """A capacity report. It is one page that this tool wrote itself, with its own small script for filtering and
        no way to reach anything else, so it gets its own, narrower policy instead of the strict one.
        """
        self._send(
            200,
            file.read_bytes(),
            "text/html; charset=utf-8",
            {
                "Content-Security-Policy": (
                    "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; "
                    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
                )
            },
        )

    def _page(self, body: bytes, extra: dict | None = None):
        """A report page this tool wrote itself: one file with its own style and a little script for the filter."""
        self._send(
            200,
            body,
            "text/html; charset=utf-8",
            {
                "Content-Security-Policy": (
                    "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; "
                    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
                ),
                **(extra or {}),
            },
        )

    def _attachment(self, name: str, content_type: str, body: bytes):
        """A file made on the spot (a report), sent as a download."""
        self._send(
            200,
            body,
            content_type,
            {"Content-Disposition": f'attachment; filename="{name}"'},
        )

    def _download(self, file: pathlib.Path):
        """A file this tool saved, sent as a download in pieces, since a tech support file can be very large."""
        size = file.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", f'attachment; filename="{file.name}"')
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)
        self.end_headers()
        with file.open("rb") as fh:
            while chunk := fh.read(1 << 20):
                self.wfile.write(chunk)

    def _stream(self, job):
        """Server-Sent Events: the job's current state, then every change until it finishes."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)
        self.end_headers()
        self.close_connection = True

        def write(text: str):
            self.wfile.write(text.encode())
            self.wfile.flush()

        try:
            snapshot = job.snapshot()
            write("retry: 3000\n\n")
            write(f"event: snapshot\ndata: {json.dumps(snapshot, default=str)}\n\n")
            last = snapshot["last_event"]
            while True:
                events = job.events_after(last, timeout=15)
                if not events:
                    if job.finished_state:
                        return
                    write(": keepalive\n\n")
                    continue
                for event in events:
                    write(
                        f"id: {event['id']}\ndata: {json.dumps(event, default=str)}\n\n"
                    )
                    last = event["id"]
                if any(e["type"] == "finished" for e in events):
                    return
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    # ---- POST ---------------------------------------------------------------------------------------------

    def do_POST(self):
        # Until the body has been read, anything that refuses the request must also end the connection: the unread
        # body bytes would otherwise be mistaken for the start of the next request.
        self.close_connection = True
        if not self._guard():
            return
        origin = self.headers.get("Origin")
        if origin and origin != f"http://{self.headers.get('Host', '')}":
            return self._error(403, "Cross-site request refused")
        if not self._authed():
            return self._error(401, "Not authorized")
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            return self._error(415, "Expected JSON")
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self._error(400, "Bad Content-Length")
        if length < 0 or length > MAX_BODY:
            return self._error(413, "Request too large")
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return self._error(400, "Invalid JSON")
        self.close_connection = False  # the body is read: the connection can carry on
        if not isinstance(payload, dict):
            return self._error(400, "Expected a JSON object")

        service = self.server.service
        routes: dict[str, Callable[[dict], dict]] = {
            "/api/inventory/open": service.open_inventory,
            "/api/inventory/hostnames": service.save_hostnames,
            "/api/inventory/import/preview": service.import_preview,
            "/api/inventory/import/apply": service.import_apply,
            "/api/inventory/edit": service.edit,
            "/api/jobs/retry": service.retry_job,
            "/api/jobs/cancel": service.cancel_job,
            "/api/readiness/profile": service.save_readiness_profile,
            "/api/readiness/profile/delete": service.delete_readiness_profile,
            "/api/windows": service.save_window,
            "/api/windows/delete": service.delete_window,
            "/api/windows/rename": service.rename_window,
            "/api/results/delete": service.delete_result,
            "/api/windows/mark": service.mark_step,
            "/api/windows/restart": service.restart_window,
            "/api/windows/status": service.set_window_status,
            "/api/device/restart": service.restart_device,
            "/api/prepare": service.prepare,
            "/api/discover/fetch": service.discover_fetch,
            "/api/discover/apply": service.discover_apply,
        }
        try:
            if self.path == "/api/jobs":
                job = service.start_job(payload)
                return self._json(202, {"job": job.id})
            handler = routes.get(self.path)
            if handler is None:
                raise ApiError("Not found", 404)
            self._json(200, handler(payload))
        except ApiError as e:
            self._error(e.status, e.message)
        except Exception:
            log.error("Web request failed", exc_info=True)
            self._error(500, "Something went wrong. See the terminal for details.")


# ----------------------------------------------------------------------------------------------------------------
# Starting it
# ----------------------------------------------------------------------------------------------------------------


def make_server(
    service: Service,
    host: str = "127.0.0.1",
    port: int = 8765,
    token: str | None = None,
    allow_remote: bool = False,
) -> WebServer:
    """Binds the first free port from `port` upwards. Refuses to listen beyond this machine unless allowed."""
    if host not in LOOPBACK and not allow_remote:
        raise ValueError(
            f"Refusing to listen on {host}: the interface would be reachable from the network. "
            f"Use --allow-remote if you really mean it, or an SSH tunnel to reach it from elsewhere."
        )
    token = token or secrets.token_urlsafe(24)
    last_error: OSError | None = None
    for candidate in range(port, port + 50) if port else [0]:
        try:
            family = socket.AF_INET6 if ":" in host else socket.AF_INET
            WebServer.address_family = family
            return WebServer(
                (host, candidate), service, token, check_host=host in LOOPBACK
            )
        except OSError as e:
            last_error = e
    raise OSError(f"No free port found from {port}: {last_error}")


def access_url(server: WebServer) -> str:
    host, port = server.server_address[:2]
    host = f"[{host}]" if ":" in host else host
    return f"http://{host}:{port}/?token={server.token}"


def serve(
    service: Service,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    allow_remote: bool = False,
    announce: Callable[[str], None] = print,
):
    server = make_server(service, host, port, allow_remote=allow_remote)
    url = access_url(server)
    announce(url)
    if open_browser:
        threading.Timer(0.4, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
