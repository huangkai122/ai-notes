import json
from contextlib import contextmanager
from http import HTTPStatus
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pytest

from ainotes.web import PAGE_SIZE, WebServer


@contextmanager
def local_server(vault):
    with WebServer(vault, port=0) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def request(server, path, payload=None, headers=None):
    request_headers = {} if headers is None else dict(headers)
    body = None
    if payload is not None:
        request_headers.setdefault("Content-Type", "application/json")
        request_headers.setdefault("Origin", server.url)
        body = json.dumps(payload).encode("utf-8")
    with urlopen(Request(server.url + path, data=body, headers=request_headers), timeout=5) as response:
        return json.load(response)


def read_note(server, reference):
    return request(server, "/api/note?" + urlencode({"ref": reference}))


def test_browser_serves_local_assets_and_requires_same_origin_for_writes(vault):
    with local_server(vault) as server:
        assert server.server_address[0] == "127.0.0.1"
        for route in ("/", "/assets/styles.css", "/assets/app.js", "/assets/icons.svg"):
            with urlopen(server.url + route, timeout=5) as response:
                assert response.status == HTTPStatus.OK
                assert response.read()
                assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
        for headers in (
            {"Host": "unrelated.invalid"},
            {"Origin": "https://unrelated.invalid"},
        ):
            with pytest.raises(HTTPError) as rejected:
                request(server, "/api/notes", {"title": "Rejected"}, headers)
            assert rejected.value.code == HTTPStatus.FORBIDDEN
        assert vault.stats()["by_type"]["fact"] == 0


def test_web_notes_roundtrip_uses_the_existing_vault(vault):
    topic = vault.save(title="Roadmap", type="topic")
    with local_server(vault) as server:
        saved = request(server, "/api/notes", {
            "title": "混元测试", "body": "## 运行手册\n\nUse failover.\n\n[[Roadmap]]",
            "tags": ["infra"], "project": "ops",
        })
        saved_id = saved["id"]
        info = request(server, "/api/info")
        assert info["projects"] == ["ops"]
        assert info["by_tag"] == {"infra": 1}
        query = urlencode({"q": "混元 failover", "project": "ops", "tag": "infra"})
        notes = request(server, "/api/notes?" + query)["notes"]
        assert [note["id"] for note in notes] == [saved_id]
        assert notes[0]["project"] == "ops" and notes[0]["modified"]
        detail = read_note(server, saved_id)
        assert "<h2>运行手册</h2>" in detail["html"]
        assert detail["outgoing"] == [{"id": topic["id"], "title": "Roadmap"}]
        assert read_note(server, topic["id"])["backlinks"][0]["id"] == saved_id

        linked = request(server, "/api/link", {"from_id": topic["id"], "to_id": saved_id})
        assert linked["linked"]
        request(server, "/api/notes", {
            "id": saved_id, "title": "混元测试", "body": "Additional note", "status": "archived",
        })
        assert "Additional note" in vault.get(saved_id)["body"]
        assert request(server, "/api/notes?" + query)["notes"] == []
        assert request(server, "/api/notes?" + query + "&status=archived")["notes"][0]["id"] == saved_id
        assert request(server, "/api/reindex", {}) == {"indexed": 2}


def test_web_pagination_and_preview_keep_note_markup_inert(vault):
    dangerous = "<script>run()</script>\n\n![&lt;b&gt;alt&lt;/b&gt;](https://external.invalid/example.png)"
    saved = vault.save(title="Preview", body=dangerous)
    for number in range(PAGE_SIZE):
        vault.save(title=f"Note {number}")

    with local_server(vault) as server:
        first = request(server, "/api/notes")
        second = request(server, f"/api/notes?offset={PAGE_SIZE}")
        assert len(first["notes"]) == PAGE_SIZE and first["has_more"]
        assert [note["id"] for note in second["notes"]] == [saved["id"]]
        html = read_note(server, saved["id"])["html"]
        assert "<script>" not in html and "<b>" not in html
        assert "alt" in html and "external.invalid" not in html
