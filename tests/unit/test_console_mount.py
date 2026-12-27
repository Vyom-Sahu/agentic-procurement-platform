from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from procurement.api import main


def test_console_is_served_beside_the_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "index.html").write_text("<title>console</title>")
    monkeypatch.setattr(main, "CONSOLE_DIST", tmp_path)
    client = TestClient(main.create_app())
    assert "<title>console</title>" in client.get("/").text
    assert client.get("/health").json() == {"detail": "starting"}


def test_api_works_without_a_built_console(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "CONSOLE_DIST", tmp_path / "missing")
    assert TestClient(main.create_app()).get("/").status_code == 404
