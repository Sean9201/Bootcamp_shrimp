"""영상 HTTP 경계만 대역으로 바꾸어 공개 API와 음향 독립성을 검증한다."""

import ast
import asyncio
import json
import uuid
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.vision_worker import VisionWorkerClient

RID = "11111111-1111-4111-8111-111111111111"
VID = "a" * 64
HEADERS = {"X-Vision-Transport": "1.1"}


class Download(httpx.AsyncByteStream):
    """실제 다운로드 연결이 닫혔는지 관찰한다."""

    def __init__(self):
        self.closed = False

    async def __aiter__(self):
        yield b"a" * 150000
        yield b"b" * 20

    async def aclose(self):
        self.closed = True


class Worker:
    """ID·순번·실패 상황을 통제하는 작은 HTTP worker 대역."""

    def __init__(self):
        self.requests = []
        self.failure = None
        self.event_calls = 0
        self.download = Download()
        self.status = dict(run_id=RID, video_id=VID, status="complete", seq=3, frames=60,
            ready=dict(source_fps=30., sample_fps=10., target_seconds=6., width=1440, height=1440),
            latest=dict(shrimp=50, behavior={"trajectory": "PRIVATE_IMAGE", "grid": 32}),
            graph=[], metadata={"version": "2.1", "stride": 3, "model": "C:/private/model"},
            error=None, error_code=None, files=[{"name": "frame_metrics.csv", "bytes": 150020}])

    @staticmethod
    def response(data, status=200):
        """내부 버전 헤더를 모든 정상·업무 오류에 붙인다."""
        return httpx.Response(status, json=data, headers=HEADERS)

    async def __call__(self, request):
        """실제 client가 만드는 HTTP 요청을 검사한다."""
        self.requests.append(request)
        path = request.url.path
        if self.failure == "connect":
            raise httpx.ConnectError("private path or token", request=request)
        if self.failure == "timeout":
            raise httpx.ReadTimeout("private path or token", request=request)
        if self.failure == "redirect":
            return httpx.Response(302, headers={**HEADERS, "Location": "http://evil.invalid"})
        if self.failure == "old":
            return httpx.Response(200, json={})
        if self.failure == "oversize":
            return httpx.Response(200, content=b"x"*3000000, headers=HEADERS)
        if self.failure == "malformed":
            return self.response({"private": "invalid"})
        if path.endswith("/status"):
            return self.response(dict(model_present=True, gpu={"available": True, "device": "GPU.0"},
                                      active_job=None, transport_version="1.1"))
        if path.endswith("/videos"):
            return self.response(dict(items=[dict(video_id=VID, name="sample.mp4", size_bytes=7000)], total=1))
        if path.endswith("/first-frame") or path.endswith("/preview"):
            return httpx.Response(200, content=b"\xff\xd8jpeg", headers={**HEADERS, "X-Video-Width": "1440",
                                  "X-Video-Height": "1440", "X-Source-FPS": "30.0"})
        if path.endswith("/trajectory"):
            return httpx.Response(200, content=b"\x89PNG\r\n\x1a\npng", headers=HEADERS)
        if path.endswith("/jobs") and request.method == "POST":
            return self.response(dict(run_id=RID, status="queued"), 202)
        if path.endswith("/control"):
            action = json.loads(await request.aread())["action"]
            return self.response(dict(accepted=True, action=action))
        if path.endswith("/events"):
            self.event_calls += 1
            if self.failure == "midstream" and self.event_calls > 1:
                raise httpx.ConnectError("stopped worker", request=request)
            events = [dict(seq=1, type="status", message="loading"),
                      dict(seq=2, type="frame", mean_speed=10., behavior={"trajectory": "PRIVATE_IMAGE", "grid": 32})]
            if self.failure != "midstream":
                events.append(dict(seq=3, type="done", status="complete"))
            if self.failure == "bad_seq":
                events[1]["seq"] = 1
            if self.failure == "bad_type":
                del events[1]["type"]
            after = int(request.url.params["after"])
            text = "".join(json.dumps(e)+'\n' for e in events if e["seq"] > after)
            return httpx.Response(200, content=text.encode(), headers=HEADERS)
        if "/results/" in path:
            return httpx.Response(200, stream=self.download, headers={**HEADERS, "Content-Length": "150020"})
        if "/jobs/" in path:
            if self.failure == "bad_meta":
                return self.response({**self.status, "metadata": ["private"]})
            return self.response(self.status)
        return self.response({"error": {"code": "job_not_found", "message": "private worker message"}}, 404)


@pytest.fixture
def vision(settings):
    """기존 앱 수명은 그대로 사용하고 영상 네트워크 경계만 바꾼다."""
    worker = Worker()
    app = create_app(settings, vision_transport=httpx.MockTransport(worker))
    with TestClient(app) as client:
        yield client, worker, app
    assert app.state.vision.http.is_closed


def test_health_catalog_and_audio_unchanged(vision):
    """새 경로와 기존 음향 health를 동시에 사용한다."""
    c, w, _ = vision
    assert c.get("/health").json()["status"] == "ok"
    assert c.get("/api/v1/vision/health").json()["ready"] is True
    page = c.get("/api/v1/vision/videos").json()
    assert page["items"] == [{"video_id": VID, "name": "sample.mp4", "size_bytes": 7000}]
    assert "path" not in json.dumps(page)
    assert all(r.url.host == "127.0.0.1" for r in w.requests)


@pytest.mark.parametrize("failure,code", [("connect", 503), ("timeout", 504), ("old", 502),
                                         ("redirect", 502), ("oversize", 502), ("malformed", 502)])
def test_worker_failure_isolated_and_safe(vision, failure, code):
    """연결·프로토콜 장애에서 음향 API가 계속 동작하고 원문 오류를 숨긴다."""
    c, w, _ = vision
    w.failure = failure
    response = c.get("/api/v1/vision/videos")
    assert response.status_code == code
    assert "private" not in response.text
    assert "token" not in response.text
    assert c.get("/health").status_code == 200
    assert c.get("/api/v1/tanks").status_code == 200
    assert c.get("/api/v1/vision/health").status_code == 200


def test_first_frame_preview_trajectory_and_cors(vision):
    """이미지를 SSE와 분리하고 원본 크기 헤더를 전달한다."""
    c, _, _ = vision
    first = c.get(f"/api/v1/vision/videos/{VID}/first-frame?start=2", headers={"Origin": "http://localhost:5500"})
    assert first.status_code == 200 and first.content.startswith(b"\xff\xd8")
    assert first.headers["x-video-width"] == "1440"
    assert "X-Video-Width" in first.headers["access-control-expose-headers"]
    assert c.get(f"/api/v1/vision/jobs/{RID}/preview").headers["content-type"] == "image/jpeg"
    assert c.get(f"/api/v1/vision/jobs/{RID}/trajectory").headers["content-type"] == "image/png"


def test_start_forwards_key_and_preserves_options(vision):
    """멱등 키와 ROI·표시 옵션을 변형 없이 넘긴다."""
    c, w, _ = vision
    key = str(uuid.uuid4())
    body = dict(video_id=VID, start=0, seconds=6, stride=3, dots=False, roi=[.25, .25, .75, .75])
    response = c.post("/api/v1/vision/jobs", json=body, headers={"Idempotency-Key": key})
    assert response.status_code == 202
    request = w.requests[-1]
    assert request.headers["idempotency-key"] == key
    sent = json.loads(request.content)
    assert sent["dots"] is False and sent["roi"] == body["roi"] and sent["video_id"] == VID
    assert len(w.requests) == 1


def test_start_timeout_is_uncertain_without_automatic_retry(vision):
    """응답 유실을 새 작업 자동 재시도로 바꾸지 않는다."""
    c, w, _ = vision
    w.failure = "timeout"
    response = c.post("/api/v1/vision/jobs", json={"video_id": VID})
    assert response.status_code == 504
    assert response.json()["error"]["code"] == "vision_start_uncertain"
    assert len(w.requests) == 1


@pytest.mark.parametrize("extra", [{"stride": True}, {"stride": "3"}, {"trails": "true"},
                                    {"roi": [1, 0, 0, 1]}, {"seconds": 0}, {"name": "C:/private.mp4"}])
def test_bad_options_rejected_before_worker(vision, extra):
    """잘못된 숫자·경계·경로 키는 네트워크 호출 전에 차단한다."""
    c, w, _ = vision
    assert c.post("/api/v1/vision/jobs", json={"video_id": VID, **extra}).status_code == 422
    assert not w.requests


def test_bad_ids_cursor_and_result_names_rejected(vision):
    """사용자 입력을 worker URL 경로로 그대로 확장하지 않는다."""
    c, w, _ = vision
    assert c.get("/api/v1/vision/jobs/not-uuid").status_code == 422
    assert c.get("/api/v1/vision/videos/not-id/first-frame").status_code == 422
    assert c.get(f"/api/v1/vision/jobs/{RID}/events", headers={"Last-Event-ID": "-1"}).status_code == 422
    assert c.get(f"/api/v1/vision/jobs/{RID}/events", headers={"Last-Event-ID": "9"*5000}).status_code == 422
    assert c.get(f"/api/v1/vision/jobs/{RID}/results/private.key").status_code == 404
    assert not w.requests


def test_status_progress_error_redaction_and_controls(vision):
    """중지 상태를 완료로 바꾸지 않고 작업 제어만 전송한다."""
    c, w, _ = vision
    w.status.update(status="stopped", frames=7)
    state = c.get(f"/api/v1/vision/jobs/{RID}").json()
    assert state["status"] == "stopped" and state["progress"]["fraction"] == 7/60
    assert "PRIVATE_IMAGE" not in json.dumps(state) and "private/model" not in json.dumps(state)
    for action in ["pause", "resume", "stop"]:
        assert c.post(f"/api/v1/vision/jobs/{RID}/control", json={"action": action}).json()["accepted"]
    assert c.post(f"/api/v1/vision/jobs/{RID}/control", json={"action": "kill"}).status_code == 422


def test_sse_order_reconnect_and_no_images(vision):
    """숫자 이벤트의 순번을 보존하고 이미지 문자열은 제거한다."""
    c, w, _ = vision
    stream = c.get(f"/api/v1/vision/jobs/{RID}/events")
    assert stream.status_code == 200
    assert stream.headers["content-type"].startswith("text/event-stream")
    assert [line for line in stream.text.splitlines() if line.startswith("id:")] == ["id: 1", "id: 2", "id: 3"]
    assert "PRIVATE_IMAGE" not in stream.text and '"trajectory"' not in stream.text
    again = c.get(f"/api/v1/vision/jobs/{RID}/events", headers={"Last-Event-ID": "2"})
    assert "id: 3" in again.text and "id: 2" not in again.text
    assert not any(r.url.path.endswith("/control") for r in w.requests)


def test_sse_transport_loss_keeps_last_seq_and_job_status(vision):
    """중계 중 worker 종료를 분석 실패나 가짜 done으로 저장하지 않는다."""
    c, w, _ = vision
    w.failure = "midstream"
    response = c.get(f"/api/v1/vision/jobs/{RID}/events")
    assert response.status_code == 200 and '"type": "transport_error"' in response.text
    assert '"after": 2' in response.text and "id: 3" not in response.text
    assert w.status["status"] == "complete"


def test_bad_worker_sequence_is_http_error_before_stream(vision):
    """중복 순번을 묵인하거나 재번호를 붙이지 않는다."""
    c, w, _ = vision
    w.failure = "bad_seq"
    assert c.get(f"/api/v1/vision/jobs/{RID}/events").status_code == 502


@pytest.mark.parametrize("failure,suffix", [("bad_meta", ""), ("bad_type", "/events")])
def test_bad_worker_shapes_are_protocol_errors(vision, failure, suffix):
    """정상 UUID가 있어도 잘못된 metadata·이벤트 형식은 502로 격리한다."""
    c, w, _ = vision
    w.failure = failure
    assert c.get(f"/api/v1/vision/jobs/{RID}{suffix}").status_code == 502
    assert c.get("/health").status_code == 200


def test_results_stream_and_connection_release(vision):
    """허용된 파일 참조와 실제 스트림 연결 회수를 확인한다."""
    c, w, _ = vision
    files = c.get(f"/api/v1/vision/jobs/{RID}/results").json()
    assert files["result_version"] == "2.1"
    response = c.get(files["files"][0]["url"])
    assert response.status_code == 200 and len(response.content) == 150020
    assert w.download.closed


def test_download_cancel_releases_resource(settings):
    """첫 chunk 후 소비를 중단해도 연결이 닫힌다."""
    worker = Worker()
    async def run():
        """동일 이벤트 루프 안에서 HTTP 자원을 만들고 닫는다."""
        client = VisionWorkerClient(settings, transport=httpx.MockTransport(worker))
        body, _, close = await client.download(RID, "frame_metrics.csv")
        assert len(await anext(body)) <= 65536
        await body.aclose()
        await close()
        await client.close()
    asyncio.run(run())
    assert worker.download.closed


@pytest.mark.parametrize("url", ["http://evil.invalid:8766", "https://127.0.0.1:8766", "http://127.0.0.1:8766/other"])
def test_unsafe_worker_config_keeps_audio_running(settings, url):
    """잘못된 영상 URL 때문에 음향 서버 기동을 막지 않는다."""
    settings.vision_worker_url = url
    worker = Worker()
    with TestClient(create_app(settings, vision_transport=httpx.MockTransport(worker))) as c:
        assert c.get("/health").status_code == 200
        assert c.get("/api/v1/vision/health").json()["worker_available"] is False
        assert c.get("/api/v1/vision/videos").status_code == 503
    assert not worker.requests


def test_no_vision_library_imports_or_event_bus():
    """영상 backend 모듈의 직접 import에 무거운 라이브러리가 없다."""
    base = Path(__file__).resolve().parents[1]/"app"
    for path in [base/"api/vision.py", base/"services/vision_worker.py"]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imports = [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
        imports += [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
        assert not any(x.split(".")[0] in {"cv2", "torch", "ultralytics", "openvino", "shrimp_vision"} for x in imports)
        assert not any(x.endswith("services.events") for x in imports)
