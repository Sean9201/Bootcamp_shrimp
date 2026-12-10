"""실제 루프·CSV·ZIP·MP4를 작은 모델 없는 입력으로 검증한다."""

import csv
import json
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path
from unittest.mock import patch

import cv2

from shrimp_vision.config import RunRequest
from shrimp_vision.engine import RunControl, VisionEngine
from shrimp_vision.errors import VisionError
from shrimp_vision.exports import FRAME_FIELDS, TRACK_FIELDS, RunExports
from shrimp_vision.runtime import ModelRuntime
from support import Factory, settings


def rows(path):
    """BOM을 해석하고 열 이름·값을 읽는다."""
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


class EngineTests(unittest.TestCase):
    """디코더·모델·추적기만 대역으로 바꾸고 출력은 실제로 수행한다."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config = settings(self.temp.name)

    def run_engine(self, factory=None, **kwargs):
        """분석 이벤트와 미리보기를 검증용으로만 수집한다."""
        self.factory = factory or Factory()
        self.events, self.images = [], []
        return self.factory.engine(self.config).run(
            RunRequest("sample.mp4", **kwargs), on_event=self.events.append,
            on_preview=self.images.append)

    def test_source_fps_stride_start_and_last_weight(self):
        """실제 FPS·round·마지막 남은 구간 가중치를 사용한다."""
        result = self.run_engine(Factory(fps=10.5), start=.2, seconds=1, stride=3,
                                 roi=[0, 0, 1, 1])
        self.assertEqual(result.status, "complete")
        self.assertEqual(result.metadata["decoded_frames"], 10)
        self.assertEqual(result.metadata["analyzed_frames"], 4)
        self.assertEqual(self.factory.sample_fps, [3.5])
        data = rows(result.output_dir / "frame_metrics.csv")
        self.assertEqual([int(r["frame"]) for r in data], [2, 5, 8, 11])
        self.assertAlmostEqual(float(data[1]["seconds"]), 3/10.5)
        self.assertAlmostEqual(float(data[1]["mean_speed"]), 10.5)
        self.assertAlmostEqual(float(data[-1]["roi_observed_shrimp_seconds"]), 10/10.5)
        self.assertTrue(self.factory.captures[0].released)
        self.assertTrue(self.factory.runtimes[0].closed)

    def test_csv_bom_headers_zip_members_and_crc(self):
        """모든 분석 행·기존 열 순서·BOM·ZIP 내용이 보존된다."""
        result = self.run_engine(seconds=1, stride=3)
        out = result.output_dir
        for name, fields in [("frame_metrics.csv", FRAME_FIELDS), ("tracking.csv", TRACK_FIELDS)]:
            self.assertTrue((out/name).read_bytes().startswith(b"\xef\xbb\xbf"))
            self.assertEqual(list(rows(out/name)[0]), fields)
        self.assertEqual(len(rows(out/"frame_metrics.csv")), 4)
        with zipfile.ZipFile(out/"results.zip") as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(set(z.namelist()), {p.name for p in out.iterdir()} - {"results.zip"})
            for name in z.namelist():
                self.assertEqual(z.read(name), (out/name).read_bytes())

    def test_gap_new_id_and_duplicate_id(self):
        """한 프레임 공백과 새 ID에는 속도를 만들지 않고 중복 ID는 한 번 쓴다."""
        positions = {0: {1: (20, 20)}, 1: {1: (21, 20)}, 3: {1: (23, 20)},
                     4: {2: (24, 20)}, 5: {2: (25, 20)}}
        result = self.run_engine(Factory(positions=positions, duplicate=True), seconds=.6, stride=1)
        data = rows(result.output_dir/"tracking.csv")
        self.assertEqual(len(data), 5)
        self.assertEqual([r["speed_px_per_sec"] for r in data], ["", "10.0", "", "", "10.0"])

    def test_first_five_seconds_baseline_and_activity(self):
        """5초 이전에는 기준을 표시하지 않고 고정 변위의 상대값을 확인한다."""
        result = self.run_engine(seconds=6, stride=1)
        frames = [e for e in self.events if e["type"] == "frame"]
        self.assertTrue(all(e["baseline"] is None for e in frames if e["seconds"] < 5))
        self.assertEqual(result.metadata["baseline_first_5s"], 10)
        self.assertEqual(frames[-1]["activity"], 100)

    def test_dots_hidden_still_measured(self):
        """미세 후보 표시 OFF가 입자 계산을 끄지 않는다."""
        original = __import__("shrimp_vision.engine", fromlist=["make_masks"]).make_masks
        def with_dot(frame, boxes, names):
            """고정 입자 하나를 표시 비교에 제공한다."""
            sm, fm, dm, n = original(frame, boxes, names)
            dm[48:52, 48:52] = True
            return sm, fm, dm, n+1
        with patch("shrimp_vision.engine.make_masks", side_effect=with_dot):
            first = self.run_engine(seconds=.1, stride=1, dots=True)
            shown = self.images[0]
            second = self.run_engine(seconds=.1, stride=1, dots=False)
            hidden = self.images[0]
        a, b = rows(first.output_dir/"frame_metrics.csv")[0], rows(second.output_dir/"frame_metrics.csv")[0]
        for key in ["dot_count", "dot_area", "total_area", "feed_area"]:
            self.assertEqual(a[key], b[key])
        self.assertEqual(int(a["dot_area"]), 16)
        self.assertNotEqual(shown, hidden)

    def test_partial_is_not_complete(self):
        """광고된 길이보다 디코딩이 먼저 끝나면 partial이다."""
        result = self.run_engine(Factory(readable=5), seconds=1, stride=1)
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.metadata["decoded_frames"], 5)
        self.assertTrue((result.output_dir/"results.zip").is_file())

    def test_inference_error_finalizes_prior_rows_and_releases(self):
        """중간 실패는 이미 분석한 행을 마감하고 오류를 명시한다."""
        result = self.run_engine(Factory(fail_at=2), seconds=1, stride=1)
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error_code, "analysis_error")
        self.assertEqual(len(rows(result.output_dir/"frame_metrics.csv")), 2)
        self.assertTrue(self.factory.runtimes[0].closed)
        self.assertTrue(self.factory.captures[0].released)
        with zipfile.ZipFile(result.output_dir/"results.zip") as z:
            self.assertEqual(json.loads(z.read("metadata.json"))["status"], "error")

    def test_gpu_mismatch_never_falls_back(self):
        """모델이 CPU 실행을 보고하면 분석 없이 명시적으로 실패한다."""
        result = self.run_engine(Factory(device="CPU"), seconds=.1)
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error_code, "gpu_execution_mismatch")
        self.assertEqual(self.factory.runtimes[0].calls, 0)

    def test_missing_model_error(self):
        """실제 런타임의 모델 사전 확인은 YOLO import 전에 실패한다."""
        (self.config.model_dir/"best.xml").unlink()
        factory = Factory()
        result = VisionEngine(self.config, runtime_factory=ModelRuntime,
                              capture_factory=factory.capture).run(RunRequest("sample.mp4", seconds=.1))
        self.assertEqual(result.error_code, "model_missing")
        self.assertTrue(factory.captures[0].released)

    def test_invalid_fps_and_start(self):
        """잘못된 FPS와 범위 밖 시작은 JSON 가능한 오류 결과다."""
        for factory, start, code in [(Factory(fps=float("nan")), 0, "invalid_video"),
                                     (Factory(), 10, "invalid_start")]:
            result = self.run_engine(factory, start=start, seconds=.1)
            self.assertEqual(result.error_code, code)
            json.dumps(result.metadata, allow_nan=False)

    def test_nonfinite_frame_metadata_still_saves_error(self):
        """손상된 FPS·프레임 수가 함께 있어도 NaN 없는 오류 metadata를 남긴다."""
        for factory in [Factory(frames=float("nan")), Factory(fps=float("nan"), frames=float("nan"))]:
            result = self.run_engine(factory, seconds=.1)
            self.assertEqual(result.error_code, "invalid_video")
            self.assertEqual(result.status, "error")
            saved = json.loads((result.output_dir/"metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "error")
            json.dumps(saved, allow_nan=False)
            self.assertTrue(factory.captures[0].released)

    def test_run_id_collision_does_not_touch_old_metadata(self):
        """기존 실행 디렉터리에 finally 출력조차 수행하지 않는다."""
        engine = Factory().engine(self.config)
        rid = str(uuid.uuid4())
        first = engine.run(RunRequest("sample.mp4", seconds=.1), run_id=rid)
        path = first.output_dir/"metadata.json"
        before = path.read_bytes()
        with self.assertRaisesRegex(VisionError, "ID"):
            engine.run(RunRequest("sample.mp4", seconds=.1), run_id=rid)
        self.assertEqual(path.read_bytes(), before)

    def test_stop_while_paused_closes_outputs(self):
        """stop이 pause를 해제하고 빈 CSV도 안전하게 마감한다."""
        ctl = RunControl()
        ctl.apply("pause")
        ctl.apply("stop")
        result = Factory().engine(self.config).run(RunRequest("sample.mp4", seconds=1), control=ctl)
        self.assertEqual(result.status, "stopped")
        self.assertEqual(result.metadata["analyzed_frames"], 0)
        self.assertEqual(rows(result.output_dir/"frame_metrics.csv"), [])

    def test_optional_mp4_original_size_sample_fps_all_frames(self):
        """실제 코덱 출력의 크기·FPS·프레임 수와 ZIP 저장 방식을 확인한다."""
        result = self.run_engine(seconds=1, stride=2, save_video=True)
        self.assertTrue(result.metadata["video_saved"])
        cap = cv2.VideoCapture(str(result.output_dir/"analysis.mp4"))
        try:
            self.assertEqual((cap.get(cv2.CAP_PROP_FRAME_WIDTH), cap.get(cv2.CAP_PROP_FRAME_HEIGHT)), (96, 72))
            self.assertAlmostEqual(cap.get(cv2.CAP_PROP_FPS), 5)
            self.assertEqual(cap.get(cv2.CAP_PROP_FRAME_COUNT), 5)
            read = 0
            while cap.read()[0]:
                read += 1
            self.assertEqual(read, 5)
        finally:
            cap.release()
        with zipfile.ZipFile(result.output_dir/"results.zip") as z:
            self.assertEqual(z.getinfo("analysis.mp4").compress_type, zipfile.ZIP_STORED)

    def test_export_failure_explicit_error_and_resources_closed(self):
        """파일 마감 실패를 성공으로 보고하지 않는다."""
        class BrokenExports(RunExports):
            """출력 경계의 장애를 재현한다."""
            def finalize(self, *args):
                raise OSError("injected disk failure")
        factory = Factory()
        engine = VisionEngine(self.config, runtime_factory=factory.runtime, tracker_factory=factory.tracker,
                              capture_factory=factory.capture, exports_factory=BrokenExports)
        result = engine.run(RunRequest("sample.mp4", seconds=.1))
        self.assertEqual(result.error_code, "export_error")
        self.assertEqual(result.metadata["status"], "error")
        self.assertTrue(factory.runtimes[0].closed)
