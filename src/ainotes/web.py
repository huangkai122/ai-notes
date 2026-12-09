import json
from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from urllib.parse import parse_qs, urlsplit

from markdown_it import MarkdownIt

from ainotes.core import Vault
from ainotes.errors import AiNotesError
from ainotes.models import NoteType, SaveNote, Status

PAGE_SIZE = 36
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/assets/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/assets/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/assets/icons.svg": ("icons.svg", "image/svg+xml"),
    "/assets/favicon.svg": ("favicon.svg", "image/svg+xml"),
}
CSP = (
    "default-src 'self'; base-uri 'none'; form-action 'self'; "
    "object-src 'none'; frame-ancestors 'none'"
)
MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table")


def _image_alt(tokens, index, options, env) -> str:
    return escape(MARKDOWN.renderer.renderInlineAsText(tokens[index].children or [], options, env))


MARKDOWN.renderer.rules["image"] = _image_alt


class WebRequestError(Exception):
    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status


class WebServer(ThreadingHTTPServer):
    """Serve exactly one vault on IPv4 loopback."""

    def __init__(self, vault: Vault, port: int = 6421) -> None:
        vault.require_initialized()
        self.vault = vault
        root = files("ainotes").joinpath("web_assets")
        self.assets = {
            route: (root.joinpath(name).read_bytes(), media_type)
            for route, (name, media_type) in ASSETS.items()
        }
        try:
            super().__init__(("127.0.0.1", port), WebHandler)
        except OSError as exc:
            raise AiNotesError(
                f"无法在本机端口 {port} 启动 AiNotes。可用 --port 0 自动选择端口。"
            ) from exc
        self.host = f"127.0.0.1:{self.server_port}"
        self.url = f"http://{self.host}"
        self.local_host = f"localhost:{self.server_port}"


class WebHandler(BaseHTTPRequestHandler):
    server: WebServer
    server_version = "AiNotes"
    sys_version = ""

    def log_request(self, code="-", size="-") -> None:
        # Note search terms and identifiers stay out of the request log.
        pass

    def _reply(self, status: HTTPStatus, body: bytes, media_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload: dict, status: HTTPStatus = HTTPStatus.OK) -> None:
        self._reply(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json")

    def _dispatch(self, *, write: bool) -> None:
        try:
            host = self.headers.get("Host")
            if host not in (self.server.host, self.server.local_host):
                raise WebRequestError(HTTPStatus.FORBIDDEN, "请通过本机 AiNotes 地址访问。")
            if write and self.headers.get("Origin") != f"http://{host}":
                raise WebRequestError(HTTPStatus.FORBIDDEN, "写入请求必须来自 AiNotes 页面。")
            url = urlsplit(self.path)
            if write:
                self._json(self._write(url.path))
                return
            if url.path in self.server.assets:
                self._reply(HTTPStatus.OK, *self.server.assets[url.path])
                return
            self._json(self._read(url.path, parse_qs(url.query, keep_blank_values=True)))
        except WebRequestError as exc:
            self._json({"error": str(exc)}, exc.status)
        except AiNotesError as exc:
            self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        except (ValueError, TypeError):
            self._json({"error": "请求字段或格式无效。"}, HTTPStatus.BAD_REQUEST)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except OSError:
            self._json({"error": "无法操作 vault，请检查目录权限和磁盘状态。"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_GET(self) -> None:
        self._dispatch(write=False)

    def do_POST(self) -> None:
        self._dispatch(write=True)

    def _read(self, path: str, query: dict[str, list[str]]) -> dict:
        vault = self.server.vault

        def value(key: str, default: str = "") -> str:
            return query.get(key, [default])[0]

        if path == "/api/info":
            info = {"name": vault.path.name or str(vault.path), "path": str(vault.path)}
            try:
                return {**info, **vault.stats(include_projects=True)}
            except AiNotesError as exc:
                return {**info, "index_error": str(exc)}
        if path == "/api/notes":
            kind = value("type")
            notes = vault.search(
                value("q"), note_type=NoteType(kind) if kind else None,
                tags=query.get("tag"), project=value("project") or None,
                status=Status(value("status", "active")), all_types=True,
                limit=PAGE_SIZE + 1, offset=int(value("offset", "0")), include_details=True,
            )
            return {"notes": notes[:PAGE_SIZE], "has_more": len(notes) > PAGE_SIZE}
        if path == "/api/note":
            reference = value("ref").strip()
            if not reference:
                raise WebRequestError(HTTPStatus.BAD_REQUEST, "请指定笔记 ID 或名称。")
            note = vault.get(reference, include_outgoing=True)
            title = note["frontmatter"]["title"]
            body = note["body"].removeprefix(f"# {title}\n").lstrip("\n")
            return {**note, "html": MARKDOWN.render(body)}
        raise WebRequestError(HTTPStatus.NOT_FOUND, "页面不存在。")

    def _write(self, path: str) -> dict:
        if path not in ("/api/notes", "/api/link", "/api/reindex"):
            raise WebRequestError(HTTPStatus.NOT_FOUND, "页面不存在。")
        if self.headers.get_content_type() != "application/json":
            raise WebRequestError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "请使用 JSON 写入请求。")
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= 8 * 1024 * 1024:
            raise WebRequestError(HTTPStatus.BAD_REQUEST, "写入请求为空或超过 8 MB。")
        data = json.loads(self.rfile.read(length))
        if not isinstance(data, dict):
            raise ValueError

        vault = self.server.vault
        if path == "/api/notes":
            if data.keys() - SaveNote.model_fields.keys():
                raise ValueError
            return vault.save(**data)
        if path == "/api/link":
            source, target = data.get("from_id"), data.get("to_id")
            if not isinstance(source, str) or not isinstance(target, str):
                raise ValueError
            return vault.link(source, target)
        return vault.reindex()
