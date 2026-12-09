from contextlib import contextmanager
from unittest.mock import MagicMock

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import main, services
from app.schemas import MAX_TRADES


URL = "/api/v1/calculations/dv01"
TRADE = {"isin": "RU000A000008", "quantity": 100}


def assert_unavailable(response):
    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "DATABASE_UNAVAILABLE"
    assert error["details"] == []
    assert "internal connection details" not in response.text


@pytest.mark.parametrize("exception", [psycopg.OperationalError, psycopg.InterfaceError])
def test_database_unavailable(monkeypatch, exception):
    def fail():
        raise exception("internal connection details")

    monkeypatch.setattr(services, "get_connection", fail)
    monkeypatch.setattr(main, "get_connection", fail)
    with TestClient(main.app) as client:
        assert client.get("/health").status_code == 200
        assert_unavailable(client.get("/ready"))
        assert_unavailable(client.post(URL, json={"trades": [TRADE]}))


def test_database_lost_during_query(monkeypatch):
    @contextmanager
    def connect():
        connection = MagicMock()
        connection.execute.side_effect = psycopg.OperationalError("connection lost")
        yield connection

    monkeypatch.setattr(services, "get_connection", connect)
    monkeypatch.setattr(main, "get_connection", connect)
    with TestClient(main.app) as client:
        assert_unavailable(client.get("/ready"))
        assert_unavailable(client.post(URL, json={"trades": [TRADE]}))


def test_ready_checks_database(monkeypatch):
    connection = MagicMock()

    @contextmanager
    def connect():
        yield connection

    monkeypatch.setattr(main, "get_connection", connect)
    with TestClient(main.app) as client:
        response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    connection.execute.assert_called_once_with("SELECT 1")


def test_batch_limit_before_database_connection(monkeypatch):
    def fail():
        pytest.fail("Database must not be accessed for an oversized batch")

    monkeypatch.setattr(services, "get_connection", fail)
    with TestClient(main.app) as client:
        response = client.post(URL, json={"trades": [TRADE] * (MAX_TRADES + 1)})
    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["code"] == "TOO_MANY_TRADES"
