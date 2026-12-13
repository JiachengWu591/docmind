from fastapi import FastAPI

from tests.conftest import new_client


def test_health_returns_ok(app: FastAPI) -> None:
    response = new_client(app).get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
