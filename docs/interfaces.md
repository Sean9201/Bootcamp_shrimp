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
- `distractors.csv`: `time_sec,kind,amp` — `kind` ∈ `splash`(사료 입수) · `pellet`(알갱이 충돌) · `bubble`(기포) · `impact`(장비 충격).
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
| `done` / `error` | `analysis_id` / `message, detail` |
| `snapshot` | 서버 재시작 등으로 이벤트 기록이 없을 때 상세 응답 전체를 한 번에 |

- 처음 이벤트부터 다시 보내므로 화면은 언제 연결해도 그래프를 처음부터 그릴 수 있다.
- 에러 형식: `{"error": {"code": "...", "message": "한국어 메시지", "details": ...}}`

## 4. 영상 워커 → backend → frontend (Phase 3, API 1.0)

2026-12-10 사용자 승인으로 990699b 기반 `backend/vision-integration`에서 이 계약을
구현보다 먼저 기록한다. 이번에만 `docs/interfaces.md`, `backend/`, 영상 패키지의
입력·전송 계층과 관련 문서·테스트를 함께 변경할 수 있다. 기존 main·영역 브랜치와
음향 API/SSE/DB 스키마는 유지한다. 계약 변경 시 관련 코드와 이 문서를 함께 검토한다.
Phase 2B README 예외를 일반적으로 확대하지 않는다. 이번 작업은 commit하지 않는다.

공개 서버는 TickTechTok FastAPI 하나이며 `/api/v1/vision`만 추가한다. 영상 Python
3.11 워커는 `127.0.0.1:8766`의 `/internal/v1`로 접근한다. 음향 Python 3.14에는
영상 패키지를 설치하거나 영상용 torch/OpenCV/Ultralytics/OpenVINO를 import하지 않는다.
워커는 별도로 기동하며 공개 서버 시작·음향 요청은 워커 연결을 요구하지 않는다.

### 입력·옵션

- 입력은 설정한 영상 디렉터리의 직접 자식 파일만 참조한다. 업로드는 이번 단계에서
  제공하지 않는다. 기존 7.79GB 파일을 복사하지 않는다.
- 영상 목록은 `{api_version, items:[{video_id,name,size_bytes}], total,offset,limit}`다.
  `video_id`는 파일명·크기·수정 시각으로 만든 64자리 SHA-256 식별자다. 입력 변경 시
  ID도 바뀐다. 시스템 경로나 URL을 입력으로 받지 않는다. 목록은 기본 50, 최대 200개다.
- 허용 확장자는 MP4/AVI/MOV/MKV다. 경로 순회·절대 경로·ADS·디렉터리·심볼릭 링크·
  Windows reparse point/junction을 거부한다. ID 해석과 실제 접근 시 다시 검증한다.
- 첫 프레임은 `start`초의 프레임 JPEG이며 모델·GPU 없이 디코딩한다. 최대 변 720,
  quality 78이며 추론 크기 1280과 구분한다. 응답 헤더에 원본 크기·FPS를 전달한다.
- 분석 JSON: `{video_id,start:0,seconds:60,stride:3,trails:true,dots:true,
  save_video:false,roi:null}`. 시간은 유한 숫자, start≥0, 0<seconds≤7200,
  stride는 1~30 정수다. 불필요한 키·잘못된 불리언·NaN을 거부한다.
- ROI는 null 또는 `[x1,y1,x2,y2]`, 0≤x1<x2≤1, 0≤y1<y2≤1이다.
  원본 프레임 기준 정규화 좌표이고 경계는 포함한다.
- 선택적 `Idempotency-Key`는 표준 소문자 UUID다. 같은 키·같은 옵션은 같은 작업을
  반환하고 다른 옵션이면 409다. 키 기록은 워커의 Git 제외 출력에 보관한다.
  키 없는 요청을 자동 재전송하지 않는다. 응답 유실·연결 타임아웃은 시작 여부 불확실로
  보고하므로 재시도에는 같은 키를 사용한다. GPU 활성 작업은 워커당 한 개다.

### 공개 API

| 메서드 | `/api/v1/vision` 뒤 경로 | 계약 |
|---|---|---|
| GET | `/health` | 200, worker_available·모델/GPU 준비 상태; 워커 불통도 음향 health와 분리 |
| GET | `/videos?offset=0&limit=50` | 허용 영상 목록 |
| GET | `/videos/{video_id}/first-frame?start=0` | 분석 전 JPEG, no-store |
| POST | `/jobs` | 분석 JSON → 202, 서버 발급 UUID `run_id`와 현재 상태 |
| GET | `/jobs/{run_id}` | 상태·진행·최근 지표·그래프·버전·결과 참조 |
| GET | `/jobs/{run_id}/events?after=0` | SSE, 마지막 순번 이후부터 중계 |
| GET | `/jobs/{run_id}/preview` | 분석 중 최신 JPEG 한 개, 없으면 404 |
| GET | `/jobs/{run_id}/trajectory` | 최신 누적 경로 PNG 한 개, 없으면 404 |
| POST | `/jobs/{run_id}/control` | `{action:pause\|resume\|stop}` |
| GET | `/jobs/{run_id}/results` | `{api_version,result_version,run_id,files:[{name,bytes,url}]}` |
| GET | `/jobs/{run_id}/results/{name}` | 허용 결과만 스트리밍 다운로드 |

API 버전은 `1.0`, 기존 분석 결과 버전은 `2.1`이다. 신규 결과 파일은 Phase 2B와 같다.
첫 프레임과 최신 분석 미리보기는 별도 endpoint이며 JPEG를 SSE에 넣지 않는다.
내부 워커에는 `/videos`, `/videos/{id}/first-frame`, `/jobs/{id}/trajectory`를 추가하고
기존 작업·제어·결과 endpoint를 재사용한다. 내부 분석 요청의 기존 name도 유지하되
신규 공개 API는 video_id만 사용한다. 내부 상태에는 `transport_version=1.1`을 표시한다.
내부 응답의 `X-Vision-Transport: 1.1` 헤더로 구버전 워커를 구분한다.

### 작업·이벤트·메모리

- 상태: queued → running ↔ paused → complete/partial/stopped/error. 짧게 끝나면
  queued에서 terminal로 바로 관찰될 수 있다. target까지 디코딩하면 complete,
  조기 EOF는 partial, 명시 중지는 stopped다. 상태를 done으로 통합하지 않는다.
- 진행률은 분석한 프레임 수 / 목표 표본 수다. queued는 목표가 아직 없어 null이며,
  stopped·partial을 100%로 바꾸지 않는다. 오류 메시지의 내부 시스템 경로는 공개하지 않는다.
- SSE는 `id: <seq>`, `event: vision`, `data: {api_version,type,seq,...}`다.
  worker seq를 그대로 유지한다. after 또는 Last-Event-ID로 재접속한다.
  status → ready → frame/paused → behavior → done이며 오류면 error가 선행할 수 있다.
- 한 번에 최대 100개 이벤트만 읽는다. 공개 서버는 영상용 EventBus나 전체 이벤트
  배열을 만들지 않는다. 음향 EventBus와 독립적이다. 클라이언트 연결 종료는 중지를
  전송하지 않는다. 느린 조회 때문에 분석 프레임·CSV를 생략하지 않는다.
- behavior의 trajectory base64 PNG는 전송 계층에서 분리한다. 최신 PNG 한 개만
  메모리에 보관하고 새 작업 이벤트·상태 파일에는 이미지 문자열을 누적하지 않는다.
  완료 PNG는 작업 폴더에 따로 남긴다. 기존 자료는 수정하지 않고 조회에서 이미지 필드를
  제거한다. 숫자 그리드·집계와 최종 연구 PNG/CSV/ZIP은 유지한다.
- 스트림 연결 후 워커 장애는 seq 없는 `transport_error` 후 연결 종료다. 작업을 실패로
  덮어쓰지 않는다. 마지막 seq로 재접속한다. 종료된 작업에 done 이벤트가 없는 경우
  `job_snapshot`으로 현재 상태를 알리고 닫는다.
- HTTP 연결·읽기 timeout, JSON/이미지 응답 상한, 연결 풀, polling 간격은 영상 전용
  설정으로 제한한다. 다운로드는 고정 크기 chunk로 중계하고 연결을 반드시 반환한다.

### 오류·지표·향후 저장

기존 음향과 같은 `{error:{code,message,details}}`를 사용한다. 입력 오류 422,
없는 영상·작업·결과 404, 동시 작업·멱등 키 충돌 409, worker 연결 실패 503,
timeout/시작 불확실 504, 잘못된 worker 응답 502다. 중계 전 오류는 HTTP로,
중계 후 오류는 위 transport_error로 전달한다. 결과 이름·UUID를 검증하며 redirect나
임의 worker URL을 따라가지 않는다.

초·px/s·px²·shrimp·s 및 상대 활동량(첫 5초 속도=100)의 기존 단위와 계산을 유지한다.
탐지 수는 총 생존 개체 수가 아니고, 사료 면적은 질량·섭취량이 아니다. 음향 CPM/AUC,
FE 분모와 결합하거나 환산하지 않는다. 영구 DB 변경 없이 run_id·결과 버전·상태·파일
참조를 계약으로 제공한다. 과거 complete/stopped/unknown은 변경하지 않는다.
이력·버전 관리와 UI·계산기는 Phase 4~5의 별도 승인 범위다.

## 5. 영상 이력 및 함께 보기 (Phase 5, 계약 선행)

사용자가 Phase 5에 한해 `integration/vision-history`의 backend/frontend 동시 변경 및
공통 문서 선행 변경을 승인했다. Phase 4 커밋을 부모로 하며 기존 영역 브랜치는 보존한다.

- 기존 음향 DB/Base와 분리된 SQLite `VisionBase.vision_runs`를 사용한다. 스키마 버전 1.
  기본 비활성화. `SHRIMP_VISION_HISTORY_ENABLED=true`와 명시적
  `SHRIMP_VISION_DATABASE_PATH`가 모두 있어야 초기화한다. 이번 검증은 새 테스트 DB만 사용한다.
  음향 DB와 같은 경로, 링크/Windows reparse 경로, 다른 테이블·스키마는 거부한다.
  실제 DB 적용과 향후 마이그레이션은 별도 승인 사항이다.
- PK `run_id`(UUID), `video_id`, `video_name`, `options`(ROI 포함), `api_version`,
  `result_version`, `status`, `progress`, `summary`, `units`, `files`, `error`, `sync_error`,
  `created_at`, `started_at`, `finished_at`, `updated_at`를 보관한다. 이미지·영상은 저장하지 않는다.
  시각은 UTC 서버 관찰 시각이며 영상 촬영 시각이 아니다. 관찰하지 못한 시작·종료는 null.
- 상태는 queued/running/paused/complete/partial/stopped/error/unknown. 워커 연결 오류는
  분석 실패로 바꾸지 않고 sync_error에 기록한다. 워커가 작업을 찾지 못할 때만 unknown으로
  보존한다. 재시작 후 미완료 작업을 다시 관찰한다. 같은 run_id는 중복 생성하지 않으며
  시작 옵션이 다르면 충돌로 거부한다. 이력 쓰기 장애가 음향이나 이미 시작된 작업을 중지하지 않는다.
- `GET /api/v1/vision/history/status`: enabled/available/schema_version/error_code.
- `GET /api/v1/vision/history?offset=0&limit=50`: api_version/history_version=1.0,
  items/total/offset/limit. limit 1..200, 최신 생성순. 상세와 같은 레코드 형식.
- `GET /api/v1/vision/history/{run_id}`: 저장된 상세. 워커가 없어도 조회 가능.
- `GET /api/v1/vision/history/{run_id}/results/{name}`: 저장된 고정 파일 참조를 검증한 뒤
  기존 결과 다운로드 중계 사용. 파일 없음 404, 워커 부재 503. 기록은 삭제하지 않는다.
- 이력 비활성/저장소 사용 불가 503(vision_history_disabled/unavailable), 없는 기록 404,
  중복 ID 옵션 충돌 409. 기존 공개 영상 start/state/events 및 음향 응답 계약은 유지한다.
  백그라운드 관찰은 브라우저 연결과 독립적이며 작업을 중지하지 않는다.
- `GET /api/v1/vision/legacy-preview`: 관리자 설정 `SHRIMP_VISION_LEGACY_RESULTS_DIR`의
  직접 하위 UUID 폴더를 읽기 전용으로 최대 200개 요약한다. 절대 경로는 반환하지 않는다.
  metadata.json의 명시적 상태만 인정하고 없음/손상/누락은 unknown. DB 자동 가져오기와
  원본 결과 수정은 없다. 미설정이면 503. 링크·대용량 metadata는 읽지 않는다.
- 영상 summary는 마지막 관측 프레임 지표와 메타데이터 기준을 보존한다. 단위는
  px/s, px², shrimp·s, 개(관측), 첫 5초=100. 전체 구간 평균으로 잘못 표시하지 않는다.
- 함께 보기 화면은 기존 음향 조회 API와 영상 이력을 각각 선택한다. CPM/AUC·이상 탐지와
  영상 지표의 분석 구간·시간 기준을 따로 표시한다. 시각 정렬·인과/상관 추정·급이 자동 결정 없음.
  계산기는 기존 함수만 사용하며 관측 개체 수 확인, FE 분모 미확인, 픽셀≠질량 한계를 유지한다.
