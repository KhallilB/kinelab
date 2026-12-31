import json
from contextlib import closing
from http.client import HTTPConnection
from threading import Thread
from urllib.parse import urlencode

import pytest

from kinelab.review_form import make_server

FORM = "application/x-www-form-urlencoded"
FIRST = {"column": "distance", "unit": "m"}
SECOND = {"column": "distance", "unit": "cm"}


@pytest.fixture
def form():
    writes = []
    revision = ["1"]

    def evaluate(fields, apply, *, reconcile=False):
        if fields["column"] == "unavailable":
            raise OSError("secret")
        digest = fields["unit"] + revision[0]
        if not fields["unit"]:
            return {"status": "invalid", "code": "missing_unit"}
        if apply is not None:
            if apply != digest:
                return {"status": "invalid", "code": "stale_preview"}
            if not reconcile:
                writes.append(fields)
            return {"status": "saved", "preview_sha256": digest}
        return {"status": "preview", "preview_sha256": digest}

    with make_server(
        evaluate=evaluate, render=lambda **page: json.dumps(page), css=b"body{}"
    ) as server:
        host, port = server.server_address
        assert host == "127.0.0.1"
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()

        def request(data=None, *, path="/", headers=None, status=200):
            defaults = {"Origin": f"http://{host}:{port}", "Content-Type": FORM}
            with closing(HTTPConnection(host, port, timeout=3)) as client:
                body = urlencode(data) if data is not None else None
                client.request(
                    "POST" if data is not None else "GET",
                    path,
                    body,
                    defaults | (headers or {}),
                )
                response = client.getresponse()
                raw = response.read()
                assert response.status == status
                if status == 200 and path == "/":
                    assert response.getheader("Cache-Control") == "no-store"
                    return json.loads(raw)
                return raw

        try:
            yield request, writes, revision
        finally:
            server.shutdown()
            thread.join()


def test_failed_confirmation_preserves_draft_and_last_save(form):
    request, writes, revision = form
    preview = {"token": request()["token"], "action": "preview"}
    missing = request(preview | FIRST | {"unit": ""})
    assert missing["fields"] == {"column": "distance", "unit": ""}
    assert missing["result"]["code"] == "missing_unit"

    def confirm(fields):
        result = request(preview | fields)["result"]
        return preview | fields | {"action": "save", "preview_sha256": result["preview_sha256"]}

    first = confirm(FIRST)
    saved = request(first)["saved"]
    assert saved["fields"] == FIRST
    assert request(first)["saved"] == saved
    second = confirm(SECOND)
    revision[0] = "2"
    failed = request(second)
    assert failed["result"]["code"] == "stale_preview"
    assert failed["saved"] == saved and failed["fields"] == SECOND
    assert request()["fields"] == FIRST
    assert writes == [FIRST]
    assert request(confirm(SECOND))["saved"]["fields"] == SECOND
    assert request(first)["result"]["code"] == "stale_preview"
    assert request()["fields"] == SECOND
    assert writes == [FIRST, SECOND]


def test_save_requires_latest_preview_and_unchanged_fields(form):
    request, writes, _ = form
    draft = FIRST | {"token": request()["token"], "action": "preview"}
    forged = draft | {"action": "save", "preview_sha256": "m1"}
    assert request(forged)["result"]["code"] == "stale_preview"
    request(draft)
    assert request(forged | {"column": "other"})["result"]["code"] == "stale_preview"
    request(draft | SECOND)
    assert request(forged)["result"]["code"] == "stale_preview"
    assert writes == []


def test_only_same_origin_session_and_bounded_fields_are_accepted(form, capsys):
    request, writes, _ = form
    assert request(path="/style.css") == b"body{}"
    draft = FIRST | {"token": request()["token"], "action": "preview"}
    request(path="/?secret", status=404)
    request(headers={"Host": "elsewhere.invalid"}, status=403)
    request(draft, headers={"Origin": "null"}, status=403)
    request(draft, headers={"Host": "elsewhere.invalid"}, status=403)
    request(draft | {"token": "secret"}, status=403)
    request(draft, headers={"Content-Type": "text/plain"}, status=400)
    request(draft | {"path": "secret"}, status=400)
    request(list(draft.items()) + [("column", "other")], status=400)
    request(draft | {"unit": "x" * 10000}, status=400)
    assert writes == []
    assert "secret" not in capsys.readouterr().err


def test_host_failure_keeps_private_details_out_of_reply_and_logs(form, capsys):
    request, _, _ = form
    draft = {
        "token": request()["token"],
        "action": "preview",
        "column": "unavailable",
        "unit": "m",
    }
    assert b"secret" not in request(draft, status=500)
    assert "secret" not in capsys.readouterr().err


def test_edit_returns_draft_and_invalidates_confirmation(form):
    request, writes, _ = form
    draft = FIRST | {"token": request()["token"], "action": "preview"}
    token = request(draft)["result"]["preview_sha256"]
    confirm = draft | {"action": "save", "preview_sha256": token}
    edit = request(confirm | {"action": "edit"})
    assert edit["fields"] == FIRST and edit["result"] is None
    assert request(confirm)["result"]["code"] == "stale_preview"
    assert not writes


def test_repeated_save_rechecks_the_revision(form):
    request, writes, revision = form
    draft = FIRST | {"token": request()["token"], "action": "preview"}
    token = request(draft)["result"]["preview_sha256"]
    confirm = draft | {"action": "save", "preview_sha256": token}
    assert request(confirm)["result"]["status"] == "saved"
    revision[0] = "2"
    assert request(confirm)["result"]["code"] == "stale_preview"
    assert writes == [FIRST]


def test_check_from_an_older_tab_never_saves(form):
    request, writes, _ = form
    draft = FIRST | {"token": request()["token"], "action": "preview"}
    token = request(draft)["result"]["preview_sha256"]
    request(draft)
    request(draft | {"action": "check", "preview_sha256": token})
    assert not writes
