"""영상 라이브러리를 로드하지 않는 루프백 HTTP 클라이언트."""

from __future__ import annotations

import json
import math
import re
import uuid
from urllib.parse import urlsplit

import httpx

from app.core.errors import ApiError

API_VERSION = "1.0"
RESULT_VERSION = "2.1"
TERMINAL = frozenset({"complete", "partial", "stopped", "error"})
RESULT_NAMES = frozenset({"frame_metrics.csv", "tracking.csv", "metadata.json", "analysis.mp4",
                          "results.zip", "occupancy.png", "movement.png", "trajectories.png",
                          "speed_histogram.csv", "behavior_grids.csv"})
EVENT_PAGE = 100
DOWNLOAD_CHUNK = 64 * 1024


def job_id(value):
    """동일한 UUID 표기만 허용하여 경로 문자열을 차단한다."""
    try:
        valid = str(uuid.UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        valid = False
    if not valid:
        raise ApiError(422, "vision_invalid_job_id", "올바른 영상 작업 UUID가 아닙니다.")
    return value


def input_id(value):
    """영상 파일의 절대 경로나 이름 대신 목록의 ID만 받는다."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ApiError(422, "vision_invalid_video_id", "올바른 영상 ID가 아닙니다.")
    return value


def clean(value):
    """숫자 지표는 유지하고 이미지·내부 경로 필드만 분리한다."""
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()
                if k not in {"image", "trajectory", "output_dir", "model_dir", "video_dir", "path"}}
    if isinstance(value, list):
        return [clean(x) for x in value]
    return value


def protocol_error():
    """원본 worker 본문·시스템 경로 없이 프로토콜 오류를 알린다."""
    return ApiError(502, "vision_worker_protocol_error", "영상 워커 응답을 확인할 수 없습니다.")


class VisionWorkerClient:
    """연결 실패를 영상 요청에만 한정하고 응답·연결 수를 제한한다."""

    def __init__(self, settings, *, transport=None):
        self.settings = settings
        self._configuration_error = False
        try:
            parsed = urlsplit(settings.vision_worker_url)
            valid = not (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "::1"}
                or parsed.username or parsed.password or parsed.path not in {"", "/"}
                or parsed.query or parsed.fragment)
            parsed.port
        except ValueError:
            valid = False
        self._configuration_error = not valid
        base = settings.vision_worker_url.rstrip("/") if valid else "http://127.0.0.1:8766"
        self.http = httpx.AsyncClient(base_url=base,
            timeout=settings.vision_timeout_sec, trust_env=False, follow_redirects=False,
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5), transport=transport)

    async def close(self):
        """클라이언트 연결만 닫으며 독립 분석 작업에는 stop을 보내지 않는다."""
        await self.http.aclose()

    async def _read(self, response, limit):
        """압축 해제 후의 실제 수신 바이트도 상한으로 제한한다."""
        data = bytearray()
        async for chunk in response.aiter_bytes():
            if len(data) + len(chunk) > limit:
                raise protocol_error()
            data.extend(chunk)
        return bytes(data)

    async def _check(self, response):
        """redirect·구버전 worker·업무 오류를 분리한다."""
        if response.headers.get("x-vision-transport") != "1.1":
            raise ApiError(502, "vision_worker_incompatible", "영상 워커의 입력·전송 API 버전을 확인하세요.")
        if response.is_success:
            return
        if response.status_code not in {404, 409, 422, 500, 503}:
            raise protocol_error()
        try:
            body = json.loads(await self._read(response, self.settings.vision_max_json_bytes))
            code = body["error"]["code"]
            if not isinstance(code, str) or not re.fullmatch(r"[a-z_]{1,64}", code):
                raise ValueError()
        except (ValueError, KeyError, TypeError):
            raise protocol_error() from None
        raise ApiError(response.status_code, "vision_" + code, "영상 요청을 처리할 수 없습니다.",
                       {"worker_code": code, "retryable": response.status_code == 503})

    @staticmethod
    def _network(exc, starting=False):
        """시작 응답 유실은 자동 재시도하지 않고 불확실 상태로 보고한다."""
        if isinstance(exc, httpx.ConnectError):
            return ApiError(503, "vision_worker_unavailable", "영상 워커에 연결할 수 없습니다.")
        if starting:
            return ApiError(504, "vision_start_uncertain", "분석 시작 여부를 확인할 수 없습니다. 같은 멱등 키로 재시도하세요.")
        if isinstance(exc, httpx.TimeoutException):
            return ApiError(504, "vision_worker_timeout", "영상 워커 응답 시간이 초과됐습니다.")
        return ApiError(503, "vision_worker_unavailable", "영상 워커 연결이 종료됐습니다.")

    async def fetch(self, path, *, method="GET", params=None, payload=None, headers=None,
                    binary=False, starting=False):
        """정해진 상대 경로로만 요청하고 응답 연결을 항상 반환한다."""
        if self._configuration_error:
            raise ApiError(503, "vision_worker_configuration", "영상 워커의 루프백 주소 설정을 확인하세요.")
        try:
            async with self.http.stream(method, "/internal/v1" + path, params=params,
                                        json=payload, headers=headers) as response:
                await self._check(response)
                limit = self.settings.vision_max_image_bytes if binary else self.settings.vision_max_json_bytes
                data = await self._read(response, limit)
                if binary:
                    expected = b"\x89PNG\r\n\x1a\n" if path.endswith("/trajectory") else b"\xff\xd8"
                    if not data.startswith(expected):
                        raise protocol_error()
                    info = {k: response.headers[k] for k in ("x-video-width", "x-video-height", "x-source-fps")
                            if k in response.headers}
                    return data, info
                try:
                    return json.loads(data, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
                except (ValueError, UnicodeError):
                    raise protocol_error() from None
        except httpx.RequestError as exc:
            raise self._network(exc, starting) from None

    async def health(self):
        """영상 장애도 200의 독립 상태로 반환하여 음향 health와 분리한다."""
        try:
            data = await self.fetch("/status")
            if not isinstance(data, dict) or not isinstance(data.get("gpu"), dict):
                raise protocol_error()
            gpu = {k: data["gpu"][k] for k in ("available", "device", "name") if k in data["gpu"]}
            return dict(api_version=API_VERSION, worker_available=True,
                        ready=bool(data.get("model_present") and gpu.get("available")),
                        model_present=bool(data.get("model_present")), gpu=gpu,
                        active_job=data.get("active_job"), transport_version=data.get("transport_version"))
        except ApiError as exc:
            return dict(api_version=API_VERSION, worker_available=False, ready=False, error_code=exc.code)

    async def videos(self, offset, limit):
        """영상 ID·파일명·크기만 전달하고 시스템 경로는 공개하지 않는다."""
        data = await self.fetch("/videos", params=dict(offset=offset, limit=limit))
        try:
            items = [{k: x[k] for k in ("video_id", "name", "size_bytes")} for x in data["items"]]
            if len(items) > limit or any(not re.fullmatch(r"[0-9a-f]{64}", x["video_id"]) for x in items):
                raise ValueError()
            return dict(api_version=API_VERSION, items=items, total=data["total"], offset=offset, limit=limit)
        except (KeyError, TypeError, ValueError):
            raise protocol_error() from None

    async def start(self, payload, key):
        """멱등 키는 worker에 위임하여 backend 재시작 후에도 중복을 막는다."""
        headers = {"Idempotency-Key": job_id(key)} if key else None
        data = await self.fetch("/jobs", method="POST", payload=payload, headers=headers, starting=True)
        if not isinstance(data, dict) or data.get("status") not in {"queued", "running", "paused", *TERMINAL}:
            raise protocol_error()
        try:
            rid = job_id(data.get("run_id"))
        except ApiError:
            raise protocol_error() from None
        return dict(api_version=API_VERSION, result_version=RESULT_VERSION, run_id=rid, status=data["status"])

    async def state(self, rid):
        """상태·진행률·결과 참조를 DB 변경 없이 제공한다."""
        data = await self.fetch("/jobs/" + job_id(rid))
        if not isinstance(data, dict) or data.get("run_id") != rid or data.get("status") not in {"queued", "running", "paused", *TERMINAL}:
            raise protocol_error()
        if (type(data.get("frames")) is not int or data["frames"] < 0
                or not isinstance(data.get("metadata") or {}, dict)
                or not isinstance(data.get("ready") or {}, dict)
                or not isinstance(data.get("graph", []), list) or len(data.get("graph", [])) > 300):
            raise protocol_error()
        selected = {k: data[k] for k in ("run_id", "video_id", "status", "seq", "frames", "ready", "latest", "graph",
                    "preview_bytes", "preview_seq", "trajectory_available", "error_code") if k in data}
        result = clean(selected)
        meta = data.get("metadata") or {}
        result["metadata"] = clean({k: v for k, v in meta.items() if k not in {"error", "model"}})
        result["error"] = "영상 작업을 완료하지 못했습니다." if data.get("error") else None
        result.update(api_version=API_VERSION, result_version=str(meta.get("version", RESULT_VERSION)))
        result["files"] = self.files(data.get("files", []), rid)
        ready = data.get("ready") or {}
        try:
            target = math.ceil(ready["target_seconds"] * ready["source_fps"] / (meta.get("stride") or
                               (ready["source_fps"] / ready["sample_fps"])))
            result["progress"] = dict(analyzed_frames=data["frames"], target_analyzed_frames=target,
                                      fraction=min(data["frames"] / target, 1.))
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            result["progress"] = None
        return result

    @staticmethod
    def files(items, rid):
        """다운로드 참조는 고정 결과 이름과 해당 작업에만 묶는다."""
        if not isinstance(items, list):
            raise protocol_error()
        result = []
        for item in items:
            if not isinstance(item, dict) or item.get("name") not in RESULT_NAMES:
                raise protocol_error()
            size = item.get("bytes")
            if type(size) is not int or size < 0:
                raise protocol_error()
            result.append(dict(name=item["name"], bytes=size,
                               url=f"/api/v1/vision/jobs/{rid}/results/{item['name']}"))
        return result

    async def events(self, rid, after):
        """한 페이지씩 읽고 이미지를 제거하며 seq는 변경하지 않는다."""
        path = "/jobs/" + job_id(rid) + "/events"
        if self._configuration_error:
            raise ApiError(503, "vision_worker_configuration", "영상 워커의 루프백 주소 설정을 확인하세요.")
        try:
            async with self.http.stream("GET", "/internal/v1" + path,
                                        params={"after": after, "limit": EVENT_PAGE}) as response:
                await self._check(response)
                raw = await self._read(response, self.settings.vision_max_json_bytes)
            events = []
            cursor = after
            for line in raw.splitlines():
                if not line.strip():
                    continue
                event = json.loads(line, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
                if not isinstance(event, dict) or type(event.get("seq")) is not int or event["seq"] <= cursor:
                    raise ValueError()
                if event.get("type") not in {"status", "ready", "frame", "paused", "behavior", "error", "done"}:
                    raise ValueError()
                cursor = event["seq"]
                event = clean(event)
                if event.get("type") == "error":
                    event["message"] = "영상 분석 중 오류가 발생했습니다."
                event["api_version"] = API_VERSION
                events.append(event)
                if len(events) > EVENT_PAGE:
                    raise ValueError()
            return events
        except httpx.RequestError as exc:
            raise self._network(exc) from None
        except (ValueError, TypeError):
            raise protocol_error() from None

    async def download(self, rid, name):
        """대용량 결과는 메모리에 모으지 않고 고정 chunk로 반환한다."""
        job_id(rid)
        if name not in RESULT_NAMES:
            raise ApiError(404, "vision_result_not_found", "허용된 결과 파일이 아닙니다.")
        if self._configuration_error:
            raise ApiError(503, "vision_worker_configuration", "영상 워커의 루프백 주소 설정을 확인하세요.")
        response = None
        try:
            response = await self.http.send(self.http.build_request("GET", f"/internal/v1/jobs/{rid}/results/{name}"), stream=True)
            await self._check(response)
        except httpx.RequestError as exc:
            if response is not None:
                await response.aclose()
            raise self._network(exc) from None
        except Exception:
            if response is not None:
                await response.aclose()
            raise

        async def chunks():
            """소비 중단·오류·정상 종료 모두 HTTP 연결을 회수한다."""
            try:
                async for chunk in response.aiter_bytes(DOWNLOAD_CHUNK):
                    yield chunk
            finally:
                await response.aclose()

        headers = {"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"}
        length = response.headers.get("content-length", "")
        if length.isdecimal():
            headers["Content-Length"] = length
        return chunks(), headers, response.aclose
