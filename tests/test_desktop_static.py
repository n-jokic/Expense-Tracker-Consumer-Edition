"""Focused tests for the loopback desktop SPA mount."""

import os
from pathlib import Path

from fastapi.testclient import TestClient

from server.desktop.app import create_app


def client_with_assets(tmp_path: Path) -> TestClient:
    (tmp_path / "index.html").write_text("<html>desktop-shell</html>", encoding="utf-8")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")
    return TestClient(create_app(auth_dependency=lambda: None, assets_root=tmp_path))


def test_serves_index_and_bundled_assets(tmp_path: Path) -> None:
    with client_with_assets(tmp_path) as client:
        assert client.get("/").text == "<html>desktop-shell</html>"
        assert client.get("/assets/app.js").text == "console.log('ok')"


def test_unknown_browser_path_falls_back_to_index_but_missing_file_does_not(tmp_path: Path) -> None:
    with client_with_assets(tmp_path) as client:
        fallback = client.get("/dashboard/trips")
        assert fallback.status_code == 200
        assert fallback.text == "<html>desktop-shell</html>"
        # Client-side routes (no extension) must keep serving the SPA shell...
        for route in ("/activity", "/plan", "/settings/profile"):
            page = client.get(route)
            assert page.status_code == 200
            assert page.text == "<html>desktop-shell</html>"
        # ...while genuinely missing files answer with the error envelope.
        for missing in ("/assets/missing.js", "/assets/missing", "/dashboard/v2.html"):
            response = client.get(missing)
            assert response.status_code == 404
            assert response.headers["content-type"].startswith("application/json")
            assert response.json() == {"error": {"code": "ASSET_NOT_FOUND",
                                                 "message": "Not found", "details": None}}


def test_static_mount_rejects_traversal_and_preserves_api_routes(tmp_path: Path) -> None:
    (tmp_path / "secret.txt").write_text("do not expose", encoding="utf-8")
    with client_with_assets(tmp_path) as client:
        assert client.get("/%2e%2e/secret.txt").status_code == 404
        # "?" is not valid in a Windows file name, so the lookup fails there.
        # Elsewhere this is an ordinary unknown page, which gets the app shell.
        encoded_query = client.get("/foo%3Fbar")
        if os.name == "nt":
            assert encoded_query.status_code == 404
        else:
            assert encoded_query.status_code == 200
            assert encoded_query.text == "<html>desktop-shell</html>"
        traversal = client.get("/%2e%2e/secret.txt")
        assert traversal.json() == {"error": {"code": "ASSET_NOT_FOUND",
                                              "message": "Not found", "details": None}}
        unknown_api = client.get("/api/web/v1/not-a-route")
        assert unknown_api.status_code == 404
        assert unknown_api.json() == {"error": {"code": "ROUTE_NOT_FOUND",
                                                "message": "Route not found", "details": None}}
        assert client.get("/health").json() == {"status": "ok"}


def test_missing_assets_return_clear_404(tmp_path: Path) -> None:
    with TestClient(create_app(auth_dependency=lambda: None, assets_root=tmp_path)) as client:
        response = client.get("/")
        assert response.status_code == 404
        assert response.headers["content-type"].startswith("application/json")
        assert response.json() == {"error": {"code": "ASSET_NOT_FOUND",
                                             "message": "desktop UI assets are unavailable.",
                                             "details": None}}
