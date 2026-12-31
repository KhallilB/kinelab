"""Local form for one operator. The host owns source access and publication."""

from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from secrets import compare_digest, token_urlsafe
from threading import Lock
from urllib.parse import parse_qsl


def make_server(*, evaluate, render, css: bytes) -> HTTPServer:
    token = token_urlsafe()
    lock = Lock()
    pending = None
    saved = None
    uncertain = False

    def submit(fields, digest, action):
        nonlocal pending, saved, uncertain
        if digest is not None and pending != (fields, digest):
            if (
                action != "edit"
                and saved
                and (saved["fields"], saved["preview_sha256"]) == (fields, digest)
            ):
                return evaluate(fields, digest, reconcile=True)
            return {
                "status": "invalid",
                "code": "stale_preview",
                "message": "Nothing changed. Preview the current choices before saving.",
            }

        reconcile = action == "check" or (digest is not None and uncertain)
        pending = None
        uncertain = False
        if action == "edit":
            return None
        result = evaluate(fields, digest, reconcile=reconcile)
        if result.get("code") == "publication_unconfirmed":
            uncertain = True
            pending = (fields, digest)
        elif result["status"] == "preview":
            pending = (fields, result["preview_sha256"])
        elif result["status"] == "saved":
            saved = {**result, "fields": fields}
        return result

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, *args):
            pass

        def reply(self, status, body=b"", media="text/plain"):
            self.send_response(status)
            self.send_header("Content-Type", media + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; style-src 'self'; form-action 'self'; "
                "base-uri 'none'; frame-ancestors 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get_all("Host") != [host]:
                return self.reply(403)
            if self.path == "/style.css":
                return self.reply(200, css, "text/css")
            if self.path != "/":
                return self.reply(404)
            self.show_page()

        def do_POST(self):
            if self.path != "/":
                return self.reply(404)
            if self.headers.get_all("Host") != [host] or self.headers.get_all("Origin") != [
                f"http://{host}"
            ]:
                return self.reply(403)
            try:
                form = self.read_form()
            except ValueError:
                return self.reply(400)
            if not compare_digest(form.pop("token").encode(), token.encode()):
                return self.reply(403)
            action = form.pop("action")
            digest = form.pop("preview_sha256", None)
            self.show_page(form, digest, action)

        def show_page(self, fields=None, digest=None, action=None):
            try:
                with lock:
                    if fields is None:
                        fields = saved["fields"] if saved else {}
                        result = None
                    else:
                        result = submit(fields, digest, action)
                    page = render(token=token, fields=fields, result=result, saved=saved)
            except Exception:  # noqa: BLE001 - Host errors may contain private paths.
                return self.reply(
                    500, b"Unable to confirm the result. Check your last save before retrying."
                )
            self.reply(200, page.encode(), "text/html")

        def read_form(self):
            if (
                self.headers.get_all("Content-Type") != ["application/x-www-form-urlencoded"]
                or "Transfer-Encoding" in self.headers
            ):
                raise ValueError
            (length,) = self.headers.get_all("Content-Length", [])
            if not length.isascii() or not length.isdecimal():
                raise ValueError
            size = int(length)
            if not 0 < size <= 8192:
                raise ValueError
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError
            pairs = parse_qsl(
                body.decode(),
                keep_blank_values=True,
                strict_parsing=True,
                errors="strict",
                max_num_fields=5,
            )
            form = dict(pairs)
            keys = {"token", "column", "unit", "action"}
            if form.get("action") in ("save", "edit", "check"):
                keys.add("preview_sha256")
            elif form.get("action") != "preview":
                raise ValueError
            if len(form) != len(pairs) or form.keys() != keys:
                raise ValueError
            return form

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    host = f"127.0.0.1:{server.server_port}"
    return server
