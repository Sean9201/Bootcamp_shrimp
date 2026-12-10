"""새 테스트 DB만 사용하여 이력 수명·실패 격리·기존 음향 보존을 검증한다."""

import hashlib
import json
import sqlite3
import time
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.errors import ApiError
from app.db.models import Base
from app.main import create_app
from app.services.vision_history import VisionHistory, legacy_preview
from tests.test_vision import Worker, RID, VID

BODY = dict(video_id=VID, start=0., seconds=6., stride=3, trails=True, dots=True, save_video=False, roi=[.25, .25, .75, .75])


def enabled(settings, tmp_path):
    """기존 DB가 아닌 명시적인 새 테스트 파일을 사용한다."""
    return settings.model_copy(update=dict(vision_history_enabled=True, vision_database_path=tmp_path / "vision-test.db", vision_history_poll_sec=.1))


def wait(client, predicate):
    """짧은 백그라운드 관찰이 마감될 때까지만 기다린다."""
    end = time.monotonic() + 5
    while time.monotonic() < end:
        response = client.get(f"/api/v1/vision/history/{RID}")
        if response.status_code == 200 and predicate(response.json()):
            return response.json()
        time.sleep(.03)
    raise AssertionError("history observation timed out")


def test_disabled_no_database(client, settings):
    """기본값으로는 영상 DB를 생성하거나 음향 테이블을 늘리지 않는다."""
    assert client.get("/api/v1/vision/history/status").json()["enabled"] is False
    assert client.get("/api/v1/vision/history").status_code == 503
    assert "vision_runs" not in Base.metadata.tables
    assert client.get("/health").status_code == 200


def test_persist_duplicate_restart_and_download(settings, tmp_path):
    """중복 생성 없이 버전·단위·옵션을 보존하고 재시작 후 결과를 읽는다."""
    s = enabled(settings, tmp_path); worker = Worker()
    transport = httpx.MockTransport(worker)
    with TestClient(create_app(s, vision_transport=transport)) as c:
        for _ in range(2):
            assert c.post("/api/v1/vision/jobs", json=BODY, headers={"Idempotency-Key": RID}).status_code == 202
        record = wait(c, lambda r: r["status"] == "complete" and r["files"])
        assert record["options"]["roi"] == BODY["roi"]
        assert record["summary"]["shrimp"] == 50 and record["summary"]["frames"] == 60
        assert record["units"]["feed_area"] == "px²"
        assert record["video_name"] == "sample.mp4"
        assert record["time_basis"] == "server_observed_utc"
        assert record["started_at"] is None and record["finished_at"] is not None
        assert c.get("/api/v1/vision/history").json()["total"] == 1
        assert c.get(f"/api/v1/vision/history/{RID}/results/frame_metrics.csv").status_code == 200
        assert c.get(f"/api/v1/vision/history/{RID}/results/secrets.txt").status_code == 404
        assert c.get("/api/v1/vision/history?limit=201").status_code == 422
    with TestClient(create_app(s, vision_transport=httpx.MockTransport(Worker()))) as c:
        assert c.get(f"/api/v1/vision/history/{RID}").json()["status"] == "complete"
    with sqlite3.connect(s.data_dir / "app.db") as db:
        assert "vision_runs" not in {r[0] for r in db.execute("select name from sqlite_master where type='table'")}


@pytest.mark.parametrize("status", ["stopped", "partial", "error"])
def test_terminal_states(settings, tmp_path, status):
    """중지·부분 완료·오류를 정상 완료로 변경하지 않는다."""
    worker = Worker(); worker.status["status"] = status
    worker.status["error"] = "private path" if status == "error" else None
    worker.status["error_code"] = "gpu_failed" if status == "error" else None
    with TestClient(create_app(enabled(settings, tmp_path), vision_transport=httpx.MockTransport(worker))) as c:
        c.post("/api/v1/vision/jobs", json=BODY)
        record = wait(c, lambda r: r["status"] == status and r["finished_at"])
        assert record["error"] is None if status != "error" else record["error"]["code"] == "gpu_failed"
        assert "private path" not in json.dumps(record)


def test_pending_restart_outage_and_unknown(settings, tmp_path):
    """브라우저 없이 관찰하고 연결 단절과 작업 소실을 구분한다."""
    s = enabled(settings, tmp_path); w = Worker(); w.status["status"] = "running"
    with TestClient(create_app(s, vision_transport=httpx.MockTransport(w))) as c:
        c.post("/api/v1/vision/jobs", json=BODY)
        assert wait(c, lambda r: r["status"] == "running")["started_at"]
        w.failure = "connect"
        record = wait(c, lambda r: r["sync_error"] == "vision_worker_unavailable")
        assert record["status"] == "running" and record["error"] is None
        assert c.get("/health").status_code == 200
    w = Worker()
    with TestClient(create_app(s, vision_transport=httpx.MockTransport(w))) as c:
        assert wait(c, lambda r: r["status"] == "complete")["finished_at"]
    # 별도의 미확인 작업을 기록하고 워커가 404를 응답하는 경우만 unknown으로 분류한다.
    async def missing(req):
        return Worker.response({"error": {"code": "job_not_found"}}, 404)
    h = VisionHistory(s, None); h._open()
    other = str(uuid.uuid4()); h._remember(dict(run_id=other, status="running"), BODY, "sample.mp4"); h.engine.dispose()
    with TestClient(create_app(s, vision_transport=httpx.MockTransport(missing))) as c:
        end = time.monotonic() + 5
        while time.monotonic() < end:
            r = c.get(f"/api/v1/vision/history/{other}").json()
            if r["status"] == "unknown": break
            time.sleep(.03)
        assert r["status"] == "unknown" and r["finished_at"] is None


def test_missing_result_keeps_record(settings, tmp_path):
    """실제 파일 404여도 이력은 제거하지 않는다."""
    w = Worker()
    async def route(req):
        if "/results/" in req.url.path: return Worker.response({"error": {"code": "result_not_found"}}, 404)
        return await w(req)
    with TestClient(create_app(enabled(settings, tmp_path), vision_transport=httpx.MockTransport(route))) as c:
        c.post("/api/v1/vision/jobs", json=BODY); wait(c, lambda r: r["files"])
        assert c.get(f"/api/v1/vision/history/{RID}/results/frame_metrics.csv").status_code == 404
        assert c.get("/api/v1/vision/history").json()["total"] == 1


def test_schema_refusal_and_audio_path(settings, tmp_path):
    """기존 다른 DB는 읽기 전용 검사 후 거부하고 음향 앱은 실행한다."""
    path = tmp_path / "existing.db"
    with sqlite3.connect(path) as db: db.execute("create table preserved(value text)"); db.execute("insert into preserved values ('unchanged')")
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    s = enabled(settings, tmp_path).model_copy(update={"vision_database_path": path})
    with TestClient(create_app(s)) as c:
        assert c.get("/api/v1/vision/history/status").json()["available"] is False
        assert c.get("/health").status_code == 200
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    s = s.model_copy(update={"vision_database_path": settings.data_dir / "app.db"})
    with TestClient(create_app(s)) as c:
        assert c.get("/api/v1/vision/history").status_code == 503


def test_id_conflict_and_path_validation(settings, tmp_path):
    """PK 충돌·경로 문자열·잘못된 ROI는 기존 기록을 덮어쓰지 않는다."""
    h = VisionHistory(enabled(settings, tmp_path), None); h._open()
    h._remember(dict(run_id=RID, status="queued"), BODY, "sample.mp4")
    with pytest.raises(ApiError) as err: h._remember(dict(run_id=RID, status="queued"), {**BODY, "stride": 5}, "sample.mp4")
    assert err.value.status == 409
    with pytest.raises(ApiError): h.get("../private")
    assert h.get(RID)["options"]["stride"] == 3
    h.engine.dispose()


def test_legacy_read_only_unknown(tmp_path):
    """metadata 없음·손상은 unknown이며 원본 바이트를 보존한다."""
    root = tmp_path / "legacy"; root.mkdir(); before = {}
    for value in ["complete", "stopped", None, "corrupt"]:
        p = root / str(uuid.uuid4()); p.mkdir()
        if value is not None:
            file = p / "metadata.json"; file.write_text("bad" if value == "corrupt" else json.dumps({"status": value}), encoding="utf-8"); before[file] = file.read_bytes()
    result = legacy_preview(root)
    assert sorted(r["status"] for r in result["items"]) == ["complete", "stopped", "unknown", "unknown"]
    assert result["read_only"] and not result["auto_import"]
    assert all(p.read_bytes() == data for p, data in before.items())
    with pytest.raises(ApiError): legacy_preview(None)
