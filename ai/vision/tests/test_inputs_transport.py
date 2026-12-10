"""모델 없이 입력 경로·첫 프레임·이미지 분리·멱등 작업을 검증한다."""

import json
import os
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from fastapi.testclient import TestClient

from shrimp_vision.config import RunRequest, Settings
from shrimp_vision.errors import VisionError
from shrimp_vision.inputs import InputCatalog
from shrimp_vision.jobs import JobManager
from shrimp_vision.worker import create_app
from support import Factory, settings


class InputsTransportTests(unittest.TestCase):
    """실제 파일·디코더와 대역 추론을 조합한다."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config = settings(self.temp.name)
        self.catalog = InputCatalog(self.config)
        self.factory = Factory(delay=.002)
        self.jobs = JobManager(self.config, engine_factory=self.factory.engine)
        self.addCleanup(self.jobs.shutdown)

    def test_catalog_is_read_only_paginated_and_rejects_paths(self):
        """영상만 나열하고 식별자에 파일 경로를 받지 않는다."""
        (self.config.video_dir/"not-video.txt").write_text("text", encoding="utf-8")
        before = (self.config.video_dir/"sample.mp4").read_bytes()
        page = self.catalog.list(0, 1)
        self.assertEqual(page["total"], 1)
        self.assertEqual(set(page["items"][0]), {"video_id", "name", "size_bytes"})
        self.assertEqual(self.catalog.resolve(page["items"][0]["video_id"]).name, "sample.mp4")
        for value in ["../sample.mp4", "C:/secret.mp4", "file:///tmp/a", "F"*64]:
            with self.assertRaises(VisionError):
                self.catalog.resolve(value)
        self.assertEqual((self.config.video_dir/"sample.mp4").read_bytes(), before)
        self.assertEqual(self.catalog.list(1, 1)["items"], [])

    def test_changed_asset_invalidates_id(self):
        """같은 이름이라도 크기나 수정 시각이 바뀌면 이전 ID를 재사용하지 않는다."""
        old = self.catalog.list()["items"][0]["video_id"]
        with (self.config.video_dir/"sample.mp4").open("ab") as f:
            f.write(b"changed")
        with self.assertRaises(VisionError) as raised:
            self.catalog.resolve(old)
        self.assertEqual(raised.exception.code, "video_not_found")

    def test_input_directory_unavailable_is_explicit(self):
        """허용 폴더의 권한·디스크 오류를 내부 경로 없이 구분한다."""
        with patch("pathlib.Path.iterdir", side_effect=PermissionError("private path")):
            with self.assertRaises(VisionError) as raised:
                self.catalog.list()
        self.assertEqual(raised.exception.code, "input_unavailable")
        self.assertNotIn("private path", str(raised.exception))

    def test_symlink_and_windows_reparse_guard(self):
        """존재하는 파일로 향하는 링크도 거부한다."""
        with patch("shrimp_vision.paths.Path.is_symlink", return_value=True):
            with self.assertRaises(VisionError):
                self.config.video_path("sample.mp4")
        from shrimp_vision.paths import reject_links
        actual = Path.lstat
        target = self.config.video_dir/"sample.mp4"
        def reparse(path):
            """파일 속성만 Windows junction으로 대체한다."""
            return type("Info", (), {"st_file_attributes": 1024, "st_mode": actual(path).st_mode})() if path == target else actual(path)
        with patch("shrimp_vision.paths.Path.lstat", reparse):
            with self.assertRaises(VisionError):
                reject_links(target)

    @unittest.skipUnless(os.name == "nt", "실제 Windows junction 검사")
    def test_actual_windows_junction_root_rejected(self):
        """허용 루트를 junction으로 우회하는 실제 Windows 입력을 거부한다."""
        root = Path(self.temp.name).resolve()
        link = root/"linked-videos"
        self.assertEqual(link.parent, root)
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(self.config.video_dir)],
                                capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        with self.assertRaises(VisionError):
            Settings(self.config.model_dir, link, root/"other-output")

    def test_first_frame_without_model_and_decoder_cleanup(self):
        """실제 작은 MP4를 모델 없이 열고 원본 크기와 JPEG를 확인한다."""
        path = self.config.video_dir/"first.mp4"
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 10, (96, 72))
        self.assertTrue(writer.isOpened())
        for i in range(5):
            writer.write(np.full((72, 96, 3), 20+i*30, np.uint8))
        writer.release()
        vid = next(x["video_id"] for x in self.catalog.list()["items"] if x["name"] == path.name)
        (self.config.model_dir/"best.xml").unlink()
        data, meta = self.catalog.first_frame(vid, .2)
        self.assertEqual(meta, dict(width=96, height=72, source_fps=10.))
        self.assertTrue(data.startswith(b"\xff\xd8"))
        self.assertEqual(cv2.imdecode(np.frombuffer(data, np.uint8), 1).shape, (72, 96, 3))
        for start in [-1, float("nan"), 5]:
            with self.assertRaises(VisionError):
                self.catalog.first_frame(vid, start)
        # 실패 뒤에도 잠금과 디코더가 해제되어 다시 조회된다.
        self.assertTrue(self.catalog.first_frame(vid)[0])

    def test_invalid_video_and_preview_lock(self):
        """손상된 입력과 동시 첫 프레임 요청을 명시적으로 거부한다."""
        vid = self.catalog.list()["items"][0]["video_id"]
        with self.assertRaises(VisionError) as raised:
            self.catalog.first_frame(vid)
        self.assertEqual(raised.exception.code, "invalid_video")
        self.catalog._preview_lock.acquire()
        try:
            with self.assertRaises(VisionError) as raised:
                self.catalog.first_frame(vid)
            self.assertEqual(raised.exception.code, "preview_busy")
        finally:
            self.catalog._preview_lock.release()

    def test_idempotency_survives_manager_restart_and_conflicts(self):
        """같은 UUID 키는 한 작업만 만들고 옵션 변경은 409의 원인으로 남긴다."""
        req = RunRequest("sample.mp4", seconds=.3, stride=1)
        key = str(uuid.uuid4())
        rid = self.jobs.start(req, request_key=key)
        self.assertEqual(self.jobs.start(req, request_key=key), rid)
        self.jobs.wait(rid)
        other = JobManager(self.config, engine_factory=self.factory.engine)
        self.addCleanup(other.shutdown)
        self.assertEqual(other.start(req, request_key=key), rid)
        with self.assertRaises(VisionError) as raised:
            other.start(RunRequest("sample.mp4", seconds=.4), request_key=key)
        self.assertEqual(raised.exception.code, "request_conflict")
        self.assertEqual(len(self.factory.captures), 1)

    def test_transport_has_no_images_and_keeps_all_frames(self):
        """경로 PNG를 이벤트·상태와 분리해도 분석 행은 줄지 않는다."""
        rid = self.jobs.start(RunRequest("sample.mp4", seconds=1, stride=1))
        final = self.jobs.wait(rid)
        events = self.jobs.events(rid, limit=1000)
        self.assertEqual(final["frames"], 10)
        self.assertEqual(len([e for e in events if e["type"] == "frame"]), 10)
        for value in [events, final]:
            text = json.dumps(value)
            self.assertNotIn('"trajectory":', text)
            self.assertNotIn('"image":', text)
        self.assertTrue(self.jobs.trajectory(rid).startswith(b"\x89PNG"))
        self.assertEqual(len(list((self.config.output_dir/"jobs"/rid).glob("trajectory.png"))), 1)

    def test_internal_video_id_routes_and_transport_header(self):
        """새 입력 계약과 기존 name 계약을 함께 지원한다."""
        with TestClient(create_app(self.config, manager=self.jobs), base_url="http://127.0.0.1") as c:
            response = c.get("/internal/v1/videos")
            self.assertEqual(response.headers["x-vision-transport"], "1.1")
            vid = response.json()["items"][0]["video_id"]
            key = str(uuid.uuid4())
            body = dict(video_id=vid, seconds=.3, stride=1)
            first = c.post("/internal/v1/jobs", json=body, headers={"Idempotency-Key": key})
            self.assertEqual(first.status_code, 202)
            rid = first.json()["run_id"]
            self.jobs.wait(rid)
            second = c.post("/internal/v1/jobs", json=body, headers={"Idempotency-Key": key})
            self.assertEqual(second.json()["run_id"], rid)
            self.assertEqual(c.get(f"/internal/v1/jobs/{rid}/trajectory").status_code, 200)
            self.assertEqual(c.post("/internal/v1/jobs", json=dict(name="sample.mp4", video_id=vid)).status_code, 422)
