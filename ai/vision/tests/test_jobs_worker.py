"""브라우저 수명과 독립된 작업·최신 이미지·루프백 계약 검증."""

import json
import tempfile
import time
import unittest
import uuid
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from shrimp_vision.config import RunRequest
from shrimp_vision.errors import VisionError
from shrimp_vision.jobs import JobManager
from shrimp_vision.worker import create_app, serve
from support import Factory, settings


def until(check, timeout=5):
    """조건을 기다리되 실패 시 제한 시간 내 테스트를 종료한다."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(.01)
    raise AssertionError("condition timed out")


class JobsTests(unittest.TestCase):
    """실제 엔진 스레드와 디스크 상태를 사용한다."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config = settings(self.temp.name)
        self.factory = Factory(delay=.01, frames=500)
        self.jobs = JobManager(self.config, engine_factory=self.factory.engine)
        self.addCleanup(self.jobs.shutdown)

    def start(self, **kwargs):
        """상태가 관찰 가능한 짧은 분석을 시작한다."""
        rid = self.jobs.start(RunRequest("sample.mp4", seconds=6, stride=1, **kwargs))
        until(lambda: self.jobs.state(rid)["frames"] >= 2)
        return rid

    def test_pause_resume_stop_and_finalization(self):
        """일시정지 중 진행 정지·재개·중지 시 결과 마감을 확인한다."""
        rid = self.start()
        self.jobs.control(rid, "pause")
        until(lambda: self.jobs.state(rid)["status"] == "paused")
        n = self.jobs.state(rid)["frames"]
        time.sleep(.06)
        self.assertEqual(self.jobs.state(rid)["frames"], n)
        self.jobs.control(rid, "resume")
        until(lambda: self.jobs.state(rid)["frames"] > n)
        self.jobs.control(rid, "stop")
        state = self.jobs.wait(rid)
        self.assertEqual(state["status"], "stopped")
        self.assertGreater(state["metadata"]["paused_seconds"], .05)
        self.assertTrue(self.factory.captures[0].released and self.factory.runtimes[0].closed)
        with zipfile.ZipFile(self.config.output_dir/"runs"/rid/"results.zip") as z:
            self.assertIsNone(z.testzip())

    def test_one_job_limit_and_shutdown_releases_paused_job(self):
        """두 번째 작업을 거부하고 종료가 pause에 갇히지 않는다."""
        rid = self.start()
        with self.assertRaises(VisionError) as raised:
            self.jobs.start(RunRequest("sample.mp4", seconds=.1))
        self.assertEqual(raised.exception.code, "busy")
        self.jobs.control(rid, "pause")
        self.assertTrue(self.jobs.shutdown(timeout=5))
        self.assertEqual(self.jobs.state(rid)["status"], "stopped")
        self.assertIsNone(self.jobs.active_id)
        with self.assertRaises(VisionError) as raised:
            self.jobs.start(RunRequest("sample.mp4"))
        self.assertEqual(raised.exception.code, "worker_closing")

    def test_bounded_preview_and_no_skipped_metrics(self):
        """이미지 한 개만 유지하고 조회하지 않아도 모든 행을 처리한다."""
        self.factory.delay = 0
        rid = self.jobs.start(RunRequest("sample.mp4", seconds=20, stride=1))
        observations = 0
        while self.jobs.active_id:
            with self.jobs._lock:
                job = self.jobs._active
                if job and job.preview:
                    self.assertIsInstance(job.preview, bytes)
                    self.assertEqual(len(job.preview), job.state["preview_bytes"])
                    self.assertFalse(any(isinstance(v, list) for v in vars(job).values()))
                    observations += 1
            time.sleep(.002)
        state = self.jobs.state(rid)
        self.assertEqual(state["frames"], 200)
        self.assertEqual(state["preview_seq"], 200)
        self.assertGreater(observations, 0)
        events = self.jobs.events(rid, limit=1000)
        self.assertEqual(len([e for e in events if e["type"] == "frame"]), 200)
        self.assertTrue(all("image" not in e for e in events))
        self.assertLess(len(self.jobs.preview(rid)), 20000)
        self.assertIsNone(self.jobs._active)
        self.assertEqual(len(list((self.config.output_dir/"jobs"/rid).glob("*.jpg"))), 1)

    def test_event_paging_reconnect_and_saved_state(self):
        """유한 페이지를 닫아도 작업은 계속되고 새 관리자도 최종 결과를 읽는다."""
        rid = self.start()
        first = self.jobs.events(rid, limit=2)
        self.assertEqual(len(first), 2)
        state = self.jobs.wait(rid)
        second = self.jobs.events(rid, after=first[-1]["seq"], limit=1000)
        self.assertEqual(second[0]["seq"], first[-1]["seq"]+1)
        self.assertEqual(state["frames"], 60)
        other = JobManager(self.config, engine_factory=self.factory.engine)
        self.addCleanup(other.shutdown)
        self.assertEqual(other.state(rid), state)
        with self.assertRaises(VisionError):
            other.control(rid, "stop")

    def test_duplicate_id_and_stale_state(self):
        """충돌 ID를 덮어쓰지 않고 재시작된 미완료 작업은 오류로 표시한다."""
        rid = str(uuid.uuid4())
        directory = self.config.output_dir/"jobs"/rid
        directory.mkdir()
        path = directory/"job.json"
        path.write_text(json.dumps(dict(run_id=rid, status="running")), encoding="utf-8")
        before = path.read_bytes()
        self.assertEqual(self.jobs.state(rid)["error_code"], "worker_interrupted")
        self.assertEqual(path.read_bytes(), before)
        other = JobManager(self.config, id_factory=lambda: rid)
        self.addCleanup(other.shutdown)
        with self.assertRaises(VisionError) as raised:
            other.start(RunRequest("sample.mp4"))
        self.assertEqual(raised.exception.code, "id_conflict")
        self.assertEqual(path.read_bytes(), before)

    def test_http_contract_disconnect_validation_results_and_loopback(self):
        """내부 HTTP 계약·유효성·결과 경로·외부 Origin 차단을 확인한다."""
        app = create_app(self.config, manager=self.jobs)
        with TestClient(app, base_url="http://127.0.0.1") as client:
            with patch("shrimp_vision.worker.gpu_status", return_value={"available": True}):
                self.assertEqual(client.get("/internal/v1/status").status_code, 200)
            self.assertEqual(client.get("/internal/v1/status", headers={"host": "evil.invalid"}).status_code, 403)
            self.assertEqual(client.post("/internal/v1/jobs", json={"name": "sample.mp4"},
                                        headers={"origin": "https://evil.invalid"}).status_code, 403)
            for body in [{"name": "../sample.mp4"}, {"name": "sample.mp4", "roi": [1, 0, 0, 1]},
                         {"name": "sample.mp4", "run_id": str(uuid.uuid4())}]:
                self.assertEqual(client.post("/internal/v1/jobs", json=body).status_code, 422)
            response = client.post("/internal/v1/jobs", json={"name": "sample.mp4", "seconds": 1, "stride": 1})
            self.assertEqual(response.status_code, 202)
            rid = response.json()["run_id"]
            # 유한 HTTP 응답이 끝난 뒤에도 작업 수명은 유지된다.
            page = client.get(f"/internal/v1/jobs/{rid}/events?limit=1")
            self.assertEqual(page.status_code, 200)
            state = self.jobs.wait(rid)
            self.assertEqual(state["frames"], 10)
            image = client.get(f"/internal/v1/jobs/{rid}/preview")
            self.assertEqual(image.headers["content-type"], "image/jpeg")
            self.assertEqual(image.content[:2], b"\xff\xd8")
            self.assertEqual(client.get(f"/internal/v1/jobs/{rid}/results/results.zip").status_code, 200)
            self.assertEqual(client.get(f"/internal/v1/jobs/{rid}/results/job.json").status_code, 404)
            self.assertEqual(client.post(f"/internal/v1/jobs/{rid}/control", json={"action": "stop"}).status_code, 409)
            self.assertEqual(client.get("/internal/v1/jobs/not-uuid").status_code, 422)

    def test_public_bind_rejected(self):
        """공개망 bind는 서버 시작 전에 거부한다."""
        with self.assertRaises(VisionError):
            serve(self.config, host="0.0.0.0")
