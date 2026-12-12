# 영역 간 인터페이스

영역 사이에 주고받는 형식은 구현 전에 여기에 먼저 적는다. 형식이 바뀌면 이 문서를 같은 커밋에서 갱신한다.

## 1. data_pipeline → ai : 세션 데이터셋

세션 1개 = 녹음 1개 + 메타 1개 (+ 라벨 선택).

```
<dataset_root>/<session_id>/
  audio.wav            # 단일 채널 권장, 샘플레이트는 파일에서 읽는다
  meta.json            # 아래 형식
  clicks.csv           # (선택) 정답 클릭
  distractors.csv      # (선택, 합성 세션) 방해음 기록 — 오검출 분석용
<dataset_root>/tanks.json    # 수조 정보
<dataset_root>/manifest.csv  # 세션 목록·split·정답 곡선 요약
```

- `clicks.csv`: `time_sec,amp` — `time_sec` 은 **WAV 시작 기준, 클릭 파형의 최고점 시각(초)**. 평가는 ±5 ms 1:1 매칭.
  `amp` 는 최고 진폭(선택). 판별 불가 구간의 클릭은 넣지 않는다.
- `distractors.csv`: `time_sec,kind,amp` — `kind` ∈ `splash`(사료 입수) · `pellet`(알갱이 충돌) · `bubble`(기포) · `impact`(장비 충격) · `other`(사람 라벨에서 종류를 정하지 않은 비클릭).
- 실측 라벨은 반자동 라벨링 도구(`python -m shrimp_ai.labeler`, ai/README.md)로 만든다. 작업 폴더에
  `session.json`(녹음 경로·샘플레이트·채널·구간·모델) · `proposals.csv`(`id,time_sec,prob,snr,amp`, AI 제안) ·
  `labels.csv`(`id,time_sec,label,kind,source,amp`, label ∈ click·not_click·unsure, source ∈ proposal·manual)가 쌓이고,
  '정답 파일 저장' 시 위 `clicks.csv`·`distractors.csv` 를 같은 폴더에 쓴다(unsure·미판정은 제외).
- 합성 세션은 `meta.json` 의 `synthetic` 에 생성 조건(정답 곡선 파라미터, split, 시드)을 둔다.

`meta.json` (초안 v2 — 실험 설계서 v2 의 현장 기록 항목 반영, `docs/project-brief.md` 2절)

```json
{
  "session_id": "2026-10-24_A1",
  "tank": "A1",
  "noise_condition": "blocked",
  "day": 1,
  "recorded_at": "2026-10-24T08:50:00+09:00",
  "fed_at": "2026-10-24T09:00:00+09:00",
  "feeding_offset_sec": 600,
  "feed_amount_g": 120,
  "feeding_duration_sec": 20,
  "data_source": "real",
  "label": "normal",
  "water": {
    "start": {"temp_c": 28.1, "salinity_psu": 30.0, "do_mg_l": 6.2, "ph": 7.9},
    "end": {"temp_c": 28.0, "salinity_psu": 30.0, "do_mg_l": 5.8, "ph": 7.8}
  },
  "events": [{"time_sec": 1320, "note": "수조 벽 충격"}],
  "residual_feed": {"recovered": true, "dry_mass_g": 18.5, "reason": null},
  "notes": ""
}
```

- 필수: `session_id`, `tank`, `noise_condition`, `fed_at`, `feeding_offset_sec`. 나머지는 없으면 `null`.
- `tank`: `A1`–`A3`(조건 1), `B1`–`B3`(조건 2). 수조 정보(개체수·체중·사료 lot·센서 위치)는 별도 `tanks.json` 에 둔다.
- `noise_condition`: `blocked`(소음 차단) | `operating`(운영 소음)
- `day`: 측정 일차 1–4
- `events[].time_sec`: WAV 시작 기준 초
- `residual_feed`: 회수 실패면 `recovered: false` + `reason`. 0 으로 채우지 않는다.
- `data_source`: `real` | `synthetic`
- `label`: `normal` | `abnormal` | `unknown` | `null`

## 2. ai → backend : 스트리밍 분석 엔진

backend 는 `shrimp_ai` 를 패키지로 설치(`pip install -e ai`)해 쓴다. 모델 파일은 `ai/artifacts/`(git 제외).

```python
from shrimp_ai.anomaly import Baseline
from shrimp_ai.detect.candidates import StreamingCandidateDetector
from shrimp_ai.detect.cnn import ClickClassifier
from shrimp_ai.engine import StreamingAnalyzer
from shrimp_ai.sources import FileSource

clf = ClickClassifier.load("ai/artifacts/click_cnn.pt")
k = json.load(open("ai/artifacts/detector.json"))["candidate_k"]
base = Baseline.load(f"ai/artifacts/baselines/{tank}.json")      # 없으면 None → 점수 없이 G(t) 만
src = FileSource(wav_path, chunk_sec=1.0, speed=40)              # 실사용: LiveSource(1배)
eng = StreamingAnalyzer(src.sr, feeding_offset_sec, StreamingCandidateDetector(src.sr, k=k), clf, base)
for chunk in src:
    for ev in eng.feed(chunk): send(ev)        # 청크마다 이벤트(JSON 직렬화 가능 dict)
for ev in eng.finish(): send(ev)
```

이벤트 (`type` 으로 구분, 시각은 모두 **급이 기준**):

| type | 필드 | 언제 |
|---|---|---|
| `progress` | `t_sec` | 청크마다 (처리한 위치, 초) |
| `clicks` | `t: [초…]` | 이번 청크에서 확정된 클릭이 있을 때 |
| `minute` | `minute, cpm, mu, lo, hi` | 1분 구간이 끝날 때 (`minute` -10…29, 정상 범위 `lo`–`hi` 는 기준이 있을 때) |
| `score` | `minute, score, grade, raw_grade, z_auc, z_peak, z_onset, stage` | 급이 후 매 분. `stage`: `provisional` → `early`(10분) → `final`(30분) |
| `alert` | `minute, level, score, stage` | 등급이 올라갈 때 (`watch` / `alert`) |
| `final` | `metrics, counts, minutes, score, comparison, max_grade, n_clicks, compute_sec, baseline` | 마지막 1회 |

- `grade`: `normal` · `watch`(주의) · `alert`(경보). 등급은 2분 연속 기준 이상일 때만 오른다.
- `metrics`: `baseline_cpm, peak_cpm, peak_min, auc10, auc30, onset_min`
- `comparison`: 지표별 `{metric, normal_mean, normal_sd, current, change_pct}` — 화면 비교표와 LLM 입력에 그대로 쓴다.
- LLM(Gemini)에는 `final` 의 `metrics`·`comparison`·`score`·`alert` 기록만 보낸다(원본 음향·수조/시설 식별 정보 제외).

## 3. backend → frontend : REST API

기본 주소 `http://localhost:8000`. 자세한 입력·응답은 서버의 `/docs`, 설명은 `backend/README.md`.

| 메서드 | 경로 | 응답 |
|---|---|---|
| GET | `/health` | `{status, ai: {classifier, baselines[]}, llm: {provider, configured, model}}` |
| GET | `/api/v1/tanks` | `[{id, name, noise_condition, has_baseline}]` |
| GET | `/api/v1/samples` | `[{id, tank_id, noise_condition, label, feeding_offset_sec, fed_at, feed_amount_g, size_mb}]` |
| POST | `/api/v1/analyses` | multipart `file`(WAV), `tank_id`, `fed_at`?, `feeding_offset_sec`?(기본 600), `feed_amount_g`?, `speed`?(기본 40) → **202** 분석 요약 |
| POST | `/api/v1/analyses/from-sample` | JSON `{sample_id, speed?}` → **202** 분석 요약 |
| GET | `/api/v1/analyses?limit&tank_id` | 분석 요약 목록(최신순) |
| GET | `/api/v1/analyses/{id}` | 상세: 요약 + `baseline{minutes, mu, lo, hi, metrics}` + `minutes[]` + `scores[]` + `alerts[]` + `comparison[]` + `metrics` + `insight` |
| GET | `/api/v1/analyses/{id}/events` | **SSE**(text/event-stream), 줄마다 `data: {json}` |
| GET | `/api/v1/alerts?acknowledged` | 알림 목록 |
| POST | `/api/v1/alerts/{id}/ack` | 확인 처리된 알림 |
| GET | `/api/v1/model/report` | 모델 평가(모크)·학습 기록 |

분석 요약: `{id, tank_id, source(upload|sample), filename, status(queued|running|done|failed), speed, duration_sec,
fed_at, feed_amount_g, created_at, max_grade, final_score, peak_cpm, auc10, error}`. 시각은 모두 시간대 포함 ISO8601.

SSE 이벤트 순서: `meta` → (`progress`·`clicks`·`minute`·`score`·`alert` 반복) → `final` → `insight_pending` → `insight` → `done`.
실패하면 `error` 후 종료. 2절의 엔진 이벤트에 아래가 더해진다.

| type | 필드 |
|---|---|
| `meta` | `analysis_id, tank_id, noise_condition, speed, duration_sec, feeding_offset_sec, pre_min, post_min, thresholds{watch, alert, onset_sd_floor_min}, baseline(위 상세와 같음 또는 null), classifier` |
| `insight_pending` | — (LLM 응답 기다리는 중) |
| `insight` | `content{summary, bullets[], recommendation}, source(gemini|template), model, attempts, problems[], facts` |

`facts.feed` (급이량이 있을 때만, 없으면 `null`): `{amount_g, activity_pct_of_normal, est_uneaten_g, note}`.
급이 후 30분 누적 클릭의 평소 대비 비율로 `est_uneaten_g = amount_g × (1 − 비율)` 를 계산한 **추정**(잔여 사료 실측 보정 전).
문장에는 주의·경보일 때만 넣고 반드시 추정으로 밝힌다.
| `done` / `error` | `analysis_id` / `message, detail` |
| `snapshot` | 서버 재시작 등으로 이벤트 기록이 없을 때 상세 응답 전체를 한 번에 |

- 처음 이벤트부터 다시 보내므로 화면은 언제 연결해도 그래프를 처음부터 그릴 수 있다.
- 에러 형식: `{"error": {"code": "...", "message": "한국어 메시지", "details": ...}}`

## 4. 영상 분석 (YOLO 이동 탐지)

수조 위 카메라 영상에서 새우·사료를 YOLO(OpenVINO)로 찾고 ByteTrack 으로 추적해 이동 속도·체류 위치·급이 영역 활동을 본다.
음향 분석(1–3절)과 별개 기능이며 같은 서버(backend)와 같은 화면(frontend `/video`)에서 돈다.

### 4.1 ai → backend : `shrimp_ai.vision`

```python
from shrimp_ai.vision import VideoAnalyzer, VideoRequest, YoloDetector

det = YoloDetector("ai/artifacts/yolo/best_openvino_model", device="intel:gpu")   # 장치를 못 쓰면 cpu 로 다시 시도
req = VideoRequest(start=0, seconds=60, stride=3, trails=True, dots=True, save_video=False, roi=None)
for ev in VideoAnalyzer(det).run(video_path, req, out_dir, stop_event, pause_event):
    send(ev)                                   # JSON 직렬화 가능 dict
```

- 모델: `ai/artifacts/yolo/best_openvino_model/`(OpenVINO, 클래스 shrimp·feces·feed, 입력 1280). git 제외.
- 파라미터(입력 크기·신뢰도·추적 임계값 등)는 `shrimp_ai.config.VisionConfig`.
- 이동량 단위는 화면 픽셀(px, px/s)이고 실제 거리로 보정하지 않았다. 사료 면적은 픽셀 면적이며 무게가 아니다.

### 4.2 backend → frontend : REST

| 메서드 | 경로 | 응답 |
|---|---|---|
| GET | `/api/v1/video/videos` | `[{name, size_mb}]` — `data_pipeline/data/videos/` 의 mp4·avi·mov·mkv |
| POST | `/api/v1/video/videos` | multipart `file` → `{name}` (같은 이름이 있으면 앞에 임의 8자를 붙인다) |
| GET | `/api/v1/video/preview?name&start` | `{image(JPEG base64), width, height}` — 급이 영역 지정용 첫 프레임 |
| POST | `/api/v1/video/analyses` | JSON `{name, run_id(UUID), stride(1–30), start(초), seconds(0–7200], trails, dots, save_video, roi?}` → **NDJSON** 스트림 |
| POST | `/api/v1/video/analyses/{run_id}/{pause\|resume\|stop}` | `{accepted: true}` |
| GET | `/api/v1/video/analyses/{run_id}/files/{name}` | 결과 파일(아래 목록) |

- `roi`: 급이 영역 `[x1, y1, x2, y2]`, 0–1 로 정규화한 화면 비율. 없으면 영역 지표는 `null`.
- 한 번에 분석 하나만 돈다. 이미 돌고 있으면 스트림 첫 줄이 `error` 다.
- NDJSON 은 줄마다 JSON 하나. 순서: `status` → `ready` → (`frame`·`paused` 반복) → `error`? → `behavior`? → `done`.

| type | 필드 |
|---|---|
| `status` | `message` |
| `ready` | `device, source_fps, sample_fps, target_seconds, width, height` |
| `frame` | `frame, seconds, video_seconds, shrimp, feed, tracked, valid, mean_speed, median_speed, feed_area, dot_area, total_area, dot_count, processing_fps, roi_count, roi_mean_speed, roi_observed_shrimp_seconds, roi_mean_tracklet_seconds, roi_completed_tracklets, decode_ms, predict_ms, tracking_ms, mask_ms, output_ms, baseline, image(JPEG base64)`, 1초마다 `behavior` |
| `behavior` | `behavior{grid, occupancy[], movement[], speed_edges[], speed_counts[], trajectory(PNG base64), distance_px, motion_samples, roi_active_tracklets}` |
| `done` | `status(complete\|partial\|stopped\|error), frames, result_id, video_saved, stage_ms{decode, predict, mask, tracking, output}` |
| `error` | `message` |

- `baseline`: 처음 5초 평균 이동 속도(px/s). 화면은 `100 × 속도 / baseline` 을 상대 활동량으로 그린다.
- 결과 파일(`backend/data/video_runs/<run_id>/`): `frame_metrics.csv, tracking.csv, metadata.json, results.zip,
  occupancy.png, movement.png, trajectories.png, speed_histogram.csv, behavior_grids.csv`, `save_video` 면 `analysis.mp4`.
- `/health` 에 `vision: {model(bool), device(설정값), videos(개수), warm(off|warming|ready|no_video|failed)}` 가 더해진다.
  `warm` 은 서버 시작 때 YOLO 를 미리 올리는 상태(`SHRIMP_YOLO_WARMUP`).
