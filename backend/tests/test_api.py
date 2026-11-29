"""HTTP surface: the new endpoints exist, authorise, and shape their payloads."""
import pytest
from fastapi.testclient import TestClient

from src.app import app
from src.schemas.datasets import DatasetInput
from src.services import datasets
from src.services import compute
from tests.test_lifecycle import make_rows, seed_retests


@pytest.fixture()
def client(users, monkeypatch):
    from src.database import pool

    def token(username):
        from src.security import issue_token
        with pool.connection() as conn:
            row = conn.execute("SELECT id FROM users WHERE username=%s", (username,)).fetchone()
        return issue_token(str(row["id"]))

    return {
        "client": TestClient(app),
        "analyst": {"Authorization": f"Bearer {token('analyst')}"},
        "reviewer": {"Authorization": f"Bearer {token('reviewer')}"},
        "reader": {"Authorization": f"Bearer {token('reader')}"},
    }


def test_unauthenticated_cannot_read_models(client):
    response = client["client"].get("/api/models")
    assert response.status_code == 401


def test_reader_cannot_approve_or_sign(client):
    response = client["client"].post("/api/runs/00000000-0000-0000-0000-000000000000/model",
                                     headers=client["reader"])
    assert response.status_code == 403


def test_full_http_flow(client, users):
    http = client["client"]
    rows = make_rows(31, 60)
    dataset = datasets.ingest(DatasetInput(name="http.csv", rows=rows), users["analyst"])
    retest = [row["id"] for row in rows[:12]]
    seed_retests(dataset, rows[:12], True, users["reviewer"])

    submitted = http.post("/api/runs", headers=client["analyst"],
                          json={"dataset_id": str(dataset["id"]), "retest_ids": retest})
    assert submitted.status_code == 202, submitted.text
    run_id = submitted.json()["id"]
    while compute.process_one():
        pass

    review = http.put(f"/api/runs/{run_id}/review", headers=client["reviewer"],
                      json={"verdict": "approve", "note": "gate and outputs checked"})
    assert review.status_code == 200, review.text

    approved = http.post(f"/api/runs/{run_id}/model", headers=client["reviewer"])
    assert approved.status_code == 201, approved.text
    version = approved.json()
    assert version["status"] == "active"

    active = http.get("/api/models/active", headers=client["reader"])
    assert active.status_code == 200
    assert active.json()["id"] == version["id"]
    assert active.json()["state"]["core_points"]

    issued = http.post("/api/judgements", headers=client["analyst"],
                       json={"dataset_id": str(dataset["id"])})
    assert issued.status_code == 201, issued.text
    item = issued.json()["items"][0]
    assert issued.json()["count"] == len(rows) - len(retest)

    listed = http.get(f"/api/judgements?dataset_id={dataset['id']}&limit=100", headers=client["reader"])
    assert listed.status_code == 200 and len(listed.json()) == len(rows) - len(retest)

    download = http.post(f"/api/judgements/{item['id']}/download", headers=client["analyst"])
    assert download.status_code == 200
    sign = http.post(f"/api/judgements/{item['id']}/sign", headers=client["reviewer"])
    assert sign.status_code == 200 and sign.json()["status"] == "signed"

    retest_list = http.get(f"/api/motor-sweeps/{dataset['id']}/retest", headers=client["reader"])
    assert retest_list.status_code == 200 and len(retest_list.json()) == 12

    workflow = http.get("/api/workflow")
    assert workflow.status_code == 200 and workflow.json()["handoff_rule"]["threshold"] == 0.22


def test_retest_endpoint_revalidates(client, users):
    http = client["client"]
    rows = make_rows(32, 60)
    dataset = datasets.ingest(DatasetInput(name="retest.csv", rows=rows), users["analyst"])
    retest = [row["id"] for row in rows[:12]]
    seed_retests(dataset, rows[:12], True, users["reviewer"])
    submitted = http.post("/api/runs", headers=client["analyst"],
                          json={"dataset_id": str(dataset["id"]), "retest_ids": retest})
    run_id = submitted.json()["id"]
    while compute.process_one():
        pass
    http.put(f"/api/runs/{run_id}/review", headers=client["reviewer"],
             json={"verdict": "approve", "note": "gate and outputs checked"})
    assert http.post(f"/api/runs/{run_id}/model", headers=client["reviewer"]).status_code == 201

    response = http.put(
        f"/api/motor-sweeps/{dataset['id']}/retest/{rows[0]['id']}",
        headers=client["reviewer"], json={"stable": False})
    assert response.status_code == 200, response.text
    assert "revalidation" in response.json()
    assert response.json()["revalidation"]["action"] in {"unchanged", "suspended"}
