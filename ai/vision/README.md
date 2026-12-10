# shrimp_vision

TickTechTok에 연결할 독립 영상 엔진과 로컬 내부 워커다. 작업 영역은 ai/vision/이며
기존 음향 패키지 shrimp_ai, 공개 FastAPI, DB, React는 변경하지 않는다.

## 문서 적용 범위

2026-12-09 Phase 2B 사용자 승인에 따라 이 문서에 내부 계약을 구현보다 먼저 기록한다.
docs/interfaces.md 공통 반영은 Phase 3 승인 이후로 유예한다. 이는 이번 내부 계약에
한정된 명시적 예외이며 영역별 브랜치 규칙의 일반적인 변경이 아니다.

제품 코드에는 모델, 연구 영상, Phase 2A 자료, 결과를 포함하지 않는다.
모델 메타데이터의 AGPL-3.0 표기만 확인되었으며 모델 및 공개 배포 조건은 미확인이다.
사료 픽셀 면적은 잔여 질량 또는 실제 섭취량이 아니다. SAM3나 무게 예측은 사용하지 않는다.

## 이식 원칙

- 기준 원본: SHRIMP_AI d8f5ffa, TickTechTok 0a20d3d.
- backend/masks_fast.py → masks.py: V2.1 마스크와 렌더링 그대로.
- backend/behavior.py → behavior.py: 32×32 집계, ROI, 속도 분포, PNG 그대로.
- experiments/activity_preview.py::make_tracker → tracker.py: 같은 ByteTrack 설정.
- backend/main.py 영상 처리 루프 → engine.py, 출력 처리 → exports.py.
- frontend/src/main.jsx 집계 → metrics.py: 같은 1초 가중 평균·중앙값과 300초 제한.
- runtime.py는 모델·GPU 준비 및 자원 해제, jobs.py는 작업·디스크 이벤트·최신 이미지,
  __main__.py는 독립 CLI를 담당한다. HTTP 응답 안에서 추론하지 않는다.

Python 3.11.16 및 원본의 영상 라이브러리 버전을 유지한다. 원본 Conda와 음향 .venv에는
설치하지 않는다. 패키지는 원본 환경을 오프라인 복제한 shrimp_vision에만 설치한다.
단위 테스트는 추가 설치 없이 표준 unittest로 실행한다.

    python -m pip --isolated --disable-pip-version-check install --no-index --no-deps --no-build-isolation -e ai/vision
    python -m unittest discover -s ai/vision/tests -v

## 설정과 경로

명령행으로 model-dir, video-dir, output-dir를 전달한다. 코드에 사용자 절대 경로를 넣지 않는다.
입력 name은 video-dir 바로 아래의 MP4/AVI/MOV/MKV 파일명이어야 하며 경로 탈출과
외부 파일을 가리키는 링크를 거부한다. 출력 경로는 모델·영상 경로와 분리한다.
기존 파일을 교체하지 않고 새 UUID 폴더를 배타적으로 생성한다.

    python -m shrimp_vision analyze --model-dir <모델폴더> --video-dir <영상폴더> --output-dir <Git제외폴더> --name <영상명> --start 0 --seconds 6 --stride 3 --roi 0.25 0.25 0.75 0.75
    python -m shrimp_vision worker --model-dir <모델폴더> --video-dir <영상폴더> --output-dir <Git제외폴더> --host 127.0.0.1 --port 8766

기본 Ultralytics 장치 선택자는 xpu, 검증할 실제 OpenVINO 장치는 GPU.0이다.
CPU fallback은 허용하지 않는다. GPU가 없거나 실제 실행 장치를 확인하지 못하면 오류다.
원래 추론값 imgsz=1280, conf=0.25, max_det=500은 유지하며 HTTP 요청에서 변경하지 않는다.
설정으로 device와 expected-device를 전달할 수 있지만 GPU 실행만 허용한다.
Ultralytics 자동 설치·네트워크 동작을 끄고 설정·캐시도 출력 경로 안에 격리한다.

## 엔진 입력

RunRequest의 name, start(0 이상 유한 초), seconds(0 초과 7200 이하), stride(1~30),
trails, dots, save_video, roi를 사용한다. 기본값은 원본과 같다.
roi는 null 또는 정규화 xyxy 네 값이며 0≤x1<x2≤1, 0≤y1<y2≤1이다.
trails/dots는 표시 옵션이다. dots=false여도 입자 마스크 계산·면적은 유지한다.
MP4는 기본 OFF, ON이면 mp4v·원본 크기·source_fps/stride를 유지한다.
미리보기 최대 변 720, JPEG quality 78은 추론·마스크 해상도와 독립적이다.

시간은 seconds=선택 구간 경과 초, video_seconds=원본 영상 초다.
dt=stride/source_fps이며 시작 프레임·요청 프레임은 원본과 같은 round를 사용한다.
첫 5초 유효 중심점 속도 평균을 기준으로 상대 활동량을 계산한다.
ROI는 수동 관찰 영역이고 자동 추론한 급이 위치가 아니다.

## 내부 HTTP 계약

루프백에만 bind하고 단일 프로세스·동시 추론 한 개만 지원한다.
이 서비스에는 업로드, 음향 API, DB, 외부 LLM, 정적 웹 화면이 없다.
제어 가능한 로컬 프로세스를 위한 인터페이스이며 공개망 서비스가 아니다.
Host와 Origin도 루프백으로 제한하며 CORS를 열지 않는다.

| 메서드 | 경로 | 응답 |
|---|---|---|
| GET | /internal/v1/status | 모델·GPU 준비 여부, 활성 작업 |
| POST | /internal/v1/jobs | RunRequest JSON → 202, 서버 발급 UUID |
| GET | /internal/v1/jobs/{id} | 상태·진행·최근 지표·그래프·결과 파일 |
| GET | /internal/v1/jobs/{id}/events?after=0&limit=200 | 순번 이후 NDJSON, 최대 1000개 |
| GET | /internal/v1/jobs/{id}/preview | 최신 JPEG 또는 404 |
| POST | /internal/v1/jobs/{id}/control | action=pause/resume/stop |
| GET | /internal/v1/jobs/{id}/results/{name} | 허용된 기존 결과 파일 |

오류 형식은 {error:{code,message}}이며 잘못된 요청은 422, 없는 작업·파일은 404,
동시 실행·ID 충돌은 409다. 모델·GPU·추론·출력 실패는 작업의 error 상태와
error_code로 남긴다. 이미 시작한 작업은 HTTP 연결 단절로 중단되지 않는다.

이벤트는 seq와 type을 가진다. status, ready, frame, paused, behavior, error,
done을 기록한다. frame은 원본 지표·baseline·상대 activity 및 선택적 행동 snapshot을
포함하며 JPEG는 넣지 않는다. events 조회는 유한 페이지이므로 연결이 닫혀도 작업은
진행한다. 클라이언트는 마지막 seq 이후부터 다시 읽는다.

작업 상태는 queued, running, paused, complete, partial, stopped, error다.
pause/stop은 다음 프레임 경계에서 적용한다. stop은 pause를 해제하고 CSV·PNG·ZIP을 마감한다.
디코딩이 목표보다 먼저 끝나면 partial이며 정상 완료로 바꾸지 않는다.
네이티브 추론 도중 즉시 선점 중단은 보장하지 않는다. 종료 요청은 프레임 경계에서
자원을 반환하고, 워커 종료 시 중지·대기 결과를 명시한다.

## 보관과 메모리

output-dir/runs/{UUID}에는 기존 결과 파일만 저장한다.
output-dir/jobs/{UUID}에는 작업 상태·순번 이벤트를 별도로 보관하여 ZIP 구성을 바꾸지 않는다.
최신 JPEG 한 개, 최신 지표 한 개, 최근 그래프 최대 300초만 메모리에 둔다.
완료 작업은 상태 파일에서 다시 읽으므로 완료 작업 객체를 무한히 누적하지 않는다.
프레임 지표는 디스크 이벤트와 CSV에 모두 기록한다. 미리보기를 나중에 읽어도
분석 프레임이나 CSV 행은 생략하지 않는다. 기존 데이터 자동 삭제는 구현하지 않는다.

CSV의 열 순서·단위·UTF-8 BOM, metadata version 2.1, 히트맵 색·경로·ZIP을 유지한다.
장치·모델 참조·실행 설정도 기존 metadata에 남긴다. 워커 상태·성능 정보는 별도 파일이다.
출력 실패는 metadata와 작업 상태에 오류로 남기며 기존 결과 폴더를 덮어쓰지 않는다.

## 회귀 판정 기준 — 실행 전에 고정

Phase 2A의 자료는 읽기 전용이다. 새 증거는 별도 Git 제외 Phase 2B 폴더에 저장한다.

- 고정 상자에서 마스크·입자 수·렌더 픽셀, 정수·불리언·CSV 헤더·BOM·행 순서는 정확 일치.
- 고정 입력의 float64 집계: atol=1e-9, rtol=1e-12. null과 0은 구분한다.
- 실제 GPU 파이프라인의 부동소수점 좌표·속도·집계: atol=1e-5, rtol=1e-6.
  정수 탐지 수·면적은 GPU 실행에서도 정확 일치를 우선하며 차이를 허용해 통과시키지 않는다.
- 추적 ID 원문과 실제 궤적을 따로 비교한다. 일대일 ID 치환만인 경우에도 원문 차이를 보고한다.
- 그리드·속도 분포·ROI·1초 그래프도 같은 기준을 적용한다.
- PNG는 디코딩 픽셀 비교. MP4는 mp4v·크기·FPS·프레임 수·재생 여부를 확인하며
  손실 압축 바이트를 정답 픽셀로 간주하지 않는다.
- ZIP은 파일 구성·CRC·내용을 비교한다. 타임스탬프·압축 바이트와 측정 시간은 동등성 대상이 아니다.
- 처리 속도·프로세스 RSS는 별도 측정한다. Phase 2A에는 RSS 기준이 없어 필요하면 같은 짧은
  입력을 원본 코드로 별도 Phase 2B 경로에서 재측정한다.
- 실제 GPU 차이가 나면 같은 원본 반복 변동과 이식 차이를 분리한다. 허용 오차를 사후 확대하지 않는다.

## 검증 범위와 남은 사항

모델 없이 실행 가능한 단위 테스트와 선택적인 실제 GPU 회귀를 구분한다.
실제 GPU 회귀는 사용자 지정 모델·영상·읽기 전용 Phase 2A 자료 경로를 받아 실행한다.
정식 음향 CNN, 40분 시연, 실제 Gemini, 영상 장시간 실행은 이번에 검증된 것으로 보지 않는다.
Phase 3의 공개 API·DB·UI 연결, 음향·영상 결합, Feeding/Intake UI, 모델 교체·학습은 범위 밖이다.

### Phase 2B 검증 기록 (2026-12-09~10)

- 신규 unittest 47개 통과. 이 중 원본 경로를 받는 읽기 전용 비교 2개도 실제 실행했다.
  기준 경로가 없으면 이 2개는 skipped로 표시되며 통과로 간주하지 않는다.
- 원본과 같은 6초·stride 3·GPU.0 실행에서 디코딩 180, 분석 60, 추적 CSV 2,756행.
  프레임별 계산값·정수·ID·좌표·그리드·속도 분포가 같고 PNG 3개는 픽셀 정확 일치했다.
  1초 그래프 6개와 행동 snapshot 7개도 사전에 정한 기준을 통과했다.
- 실제 루프백 HTTP에서 pause/resume/stop·동시 작업 거부·이벤트 페이지·최신 JPEG·ZIP을
  확인했다. 중지 실행의 MP4는 1440×1440, 약 10.005 FPS, 7프레임으로 재생·마감됐다.
- 기존 음향 Python 40개, 프론트 18개, 프론트 빌드, 두 Python 환경 pip check 통과.
  영상 워커가 없는 상태에서 음향 샘플·SSE·이력·알림·키 없는 fallback을 확인했다.
- 원본 재실행과 이식 실행의 처리 시간·RSS는 별도 기록했다. 짧은 단일 측정이므로
  성능 개선이나 장시간 메모리 안정성의 근거로 일반화하지 않는다.

실제 기준 비교 시 다음 환경 변수를 지정한다. 모델·영상·기준 자료는 복사하지 않는다.

    $env:SHRIMP_VISION_SOURCE_ROOT = '<원본 저장소>'
    $env:SHRIMP_VISION_PHASE2A = '<읽기 전용 Phase 2A 증거 폴더>'
    $env:SHRIMP_VISION_REFERENCE_RUN = '<읽기 전용 원본 실행 결과 폴더>'
    python -B -m unittest discover -s ai/vision/tests -v

기준 경로는 검증에서만 사용하며 제품 패키지의 필수 의존성이 아니다.
실행 증거는 backend/data/phase2b/ 아래의 Git 제외 폴더에 별도로 보관한다.

## Phase 3 입력·전송 계층 (계약 1.1)

2026-12-10 승인으로 공통 계약은 docs/interfaces.md 4절에 먼저 기록했다.
engine/masks/behavior/tracker/exports의 계산·파일 출력은 보존한다.
새 기능은 허용 영상 목록·ID·첫 프레임과 이미지 분리·멱등 요청이다.

- `/internal/v1/videos?offset=0&limit=50`: 파일명·크기·mtime에서 만든 영상 ID와 목록.
- `/internal/v1/videos/{id}/first-frame?start=0`: 모델 없이 디코딩한 JPEG.
  원본 크기·FPS는 X-Video-Width/Height, X-Source-FPS 헤더로 제공한다.
- POST jobs에는 기존 name 또는 새 video_id 중 하나를 사용한다.
- Idempotency-Key에 UUID를 주면 같은 옵션의 재요청은 같은 run_id를 반환한다.
  다른 옵션은 409다. 키 기록은 output-dir/requests/에만 저장한다.
- `/internal/v1/jobs/{id}/trajectory`: 최신 누적 경로 PNG 한 개.
  trajectory base64를 새 events.ndjson·job.json에 누적하지 않는다. 완료 후 마지막
  이미지는 jobs/{id}/trajectory.png에 별도 보관한다. runs 결과 파일은 바꾸지 않는다.
- 응답 X-Vision-Transport 헤더와 status의 transport_version은 1.1이다.
- 심볼릭 링크·Windows junction/reparse point·디렉터리 이탈을 거부한다.
  입력 파일을 복사하거나 업로드하는 기능은 제공하지 않는다.

공개 서버는 TickTechTok FastAPI 하나다. 이 워커는 127.0.0.1:8766에서 별도 실행한다.
새 검증 자료는 backend/data/phase3/ 아래 Git 제외 경로에 보관한다.
