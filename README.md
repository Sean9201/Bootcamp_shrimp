# Bootcamp_shrimp

흰다리새우 섭식 활동 이상 탐지 및 조기 경보 시스템 (PKNU AI 부트캠프, 개인 작업 저장소)

> 하이드로폰 녹음 → 클릭 검출 → 분당 클릭 수 G(t) → 정상 기준과 비교한 이상 점수 → 관리자 점검 알림
> 수조 카메라 영상 → YOLO 새우·사료 검출 → 추적 → 이동량·체류 위치·급이 영역 활동 (영상 분석)

두 기능은 **서버 하나**(backend, 8000)와 **화면 하나**(frontend)에서 같이 돈다. 메뉴: 급이 분석(소리) · 영상 분석(YOLO).

## 빠른 실행 (Docker)

**1) 저장소 받기 — 이후 명령은 모두 이 폴더에서**

```bash
git clone https://github.com/Sean9201/Bootcamp_shrimp.git
cd Bootcamp_shrimp
```

**2) git 에 없는 파일 넣기** — 모델·녹음·영상은 용량 때문에 git 제외. 아래 위치 그대로 둔다(컨테이너에 볼륨으로 연결됨)

```text
Bootcamp_shrimp/
├─ ai/artifacts/                       ← 학습 결과 (읽기 전용으로 연결)
│  ├─ click_cnn.pt · click_cnn.json      클릭 검출 CNN(모델 A)
│  ├─ detector.json                      후보 검출 임계값
│  ├─ baselines/A1.json … B3.json        수조별 정상 기준(이상 판정용 통계 기준)
│  ├─ eval_report.json                   모델 성능 화면
│  └─ yolo/best_openvino_model/          영상 분석 YOLO (best.xml · best.bin · metadata.yaml)
├─ data_pipeline/data/
│  ├─ synthetic/mock_v1/                 시연 녹음: demo_normal_B1/ 등 (audio.wav · meta.json)
│  └─ videos/                            시연 영상: *.mp4 (화면에서 올려도 여기 저장)
└─ backend/.env                        ← 선택: Gemini 키 (.env.example 을 복사). 없으면 AI 문장은 템플릿
```

**3) 실행** — PowerShell 을 열고 저장소 폴더로 이동한 뒤 실행 (Docker Desktop 은 켜 둔다)

```powershell
cd C:\Users\dudtj\BootcampYangSik\Bootcamp_shrimp   # 예: 개발 노트북. 다른 PC 는 clone 받은 폴더 경로
docker compose up -d --build                        # → http://localhost:8000  (화면 · 소리 분석 · 영상 분석)
```

- 필요한 것: Docker Desktop(또는 Docker Engine + Compose v2.24 이상). 처음 빌드는 10분 이상 걸릴 수 있다.
- 끄기: `docker compose down`. 자세한 내용은 [Docker 로 배포](#docker-로-배포), Docker 없이 실행은 [시연 실행](#시연-실행-중간발표).

## 시연 실행 (중간발표)

```powershell
powershell -ExecutionPolicy Bypass -File .\start-demo.ps1          # 개발·시연: 백엔드(8000) + 화면 개발 서버(5500)
powershell -ExecutionPolicy Bypass -File .\start-demo.ps1 -Build   # 배포: 화면을 빌드하고 백엔드 하나(8000)가 화면까지 냄
```

처음 실행하면 빠진 파이썬 패키지(ultralytics·openvino·opencv·lap 등)를 `..\.venv` 에 알아서 설치한다(몇 분).
- **급이 분석(소리)**: 샘플 "운영 소음 · 정상 예시" → 분석 시작(40배속, 약 1분) → 이어서 "운영 소음 · 이상 예시".
- **영상 분석(YOLO)**: 영상 고르기 → (급이 영역 지정) → 분석 시작. 영상은 `data_pipeline/data/videos/` 에 넣거나 화면에서 올린다.

준비물: `ai/artifacts/`(클릭 CNN·정상 기준, `yolo/best_openvino_model`), `data_pipeline/data/synthetic/mock_v1/`(모크 녹음),
`data_pipeline/data/videos/`(시연 영상), `backend/.env`(Gemini 키, 없으면 템플릿 문장). 모두 git 제외.
YOLO 실행 장치는 `backend/.env` 의 `SHRIMP_YOLO_DEVICE`(기본 `intel:gpu`, 없으면 자동으로 다른 장치 → cpu).
발표 설명 포인트는 [`docs/presentation-notes.md`](docs/presentation-notes.md).

## 발표 당일

1. 노트북 충전기 연결, 절전 끄기. 다른 서버 창이 떠 있으면 닫는다.
2. **`start-presentation.bat` 더블클릭** → 화면 빌드 → 서버 하나(`http://localhost:8000`) → YOLO 를 GPU 에 미리 올림(첫 회 약 40초) → 브라우저가 열린다.
   위쪽 상태 점이 `YOLO 준비 중` → `YOLO` 로 바뀌면 영상 분석이 바로 시작된다.
3. 시연: 급이 분석(소리) 샘플 → 영상 분석(10–20초, 3프레임 간격, 급이 영역 지정).
4. 조원·청중에게 주소도 줄 때: 명령 창에서 `start-presentation.bat share` → 공유 주소가 클립보드에 복사된다.
   임시 터널에서는 영상 프레임이 모아져 늦게 보일 수 있으니 시연 자체는 노트북 화면으로 한다.

인터넷이 없어도 소리·영상 분석은 돈다(AI 인사이트만 템플릿 문장). 공유 주소는 인터넷이 필요하다.

## 최종 검사 · 배포

```powershell
powershell -ExecutionPolicy Bypass -File .\check.ps1               # ai·backend 테스트 + 화면 테스트 + 화면 빌드
powershell -ExecutionPolicy Bypass -File .\start-demo.ps1 -Build   # 서버 하나: http://localhost:8000 (화면·소리 분석·영상 분석)
```

- 배포 묶음 = 저장소 + git 제외 파일(`ai/artifacts/`, `data_pipeline/data/`, `backend/.env`). 새 컴퓨터에는 이 셋을 따로 복사한다.
- 영상 분석 모델(YOLO11, ultralytics)은 AGPL-3.0 이다. 외부에 서비스로 공개할 때는 라이선스 조건(소스 공개 등)을 확인한다.

## Docker 로 배포

```powershell
docker compose up -d --build      # 처음 한 번 빌드(수 분) 후 실행 → http://localhost:8000
docker compose logs -f            # 서버 기록 보기 (YOLO 준비: "YOLO 준비 완료")
docker compose down               # 끄기 (분석 기록은 Docker 볼륨 ttt-data 에 남음)
```

- 이미지 하나 = 화면 빌드 + 서버(FastAPI) + 소리 분석 + 영상 분석. `Dockerfile`, `docker-compose.yml`.
- git 에 없는 파일은 볼륨으로 연결한다: `ai/artifacts/`(모델), `data_pipeline/data/`(시연 녹음·영상). Gemini 키는 `backend/.env`(없어도 됨).
- 컨테이너 안에서 YOLO 는 **CPU** 로 돈다(Windows Docker Desktop 은 인텔 GPU 를 못 넘겨 줌). 노트북 GPU 보다 느리니,
  발표장 시연은 `start-presentation.bat`(GPU), 배포·제출은 Docker 로 나눠 쓴다. 리눅스 서버에 인텔 GPU 가 있으면 compose 의 `devices` 를 켠다.
- DB 는 Docker 볼륨(`ttt-data`)에 새로 만든다. 노트북에서 돌린 분석 기록은 따라오지 않는다.

## 조원에게 보여 주기 (내 노트북을 켜 둔 동안)

```powershell
powershell -ExecutionPolicy Bypass -File .\start-demo.ps1     # 먼저 서버
powershell -ExecutionPolicy Bypass -File .\start-tunnel.ps1   # 공유 주소 만들기(클립보드에 복사됨)
```

- Cloudflare 임시 터널(계정 불필요). `.tools\cloudflared.exe` 가 필요하다(스크립트가 받는 곳을 알려 준다).
- 주소는 켤 때마다 바뀐다. 터널 창을 닫으면 공유가 끝난다. 노트북이 절전에 들어가면 끊긴다.
- 임시 터널은 실시간 전송(SSE)을 통과시키지 않아, 화면이 4초 뒤 0.4초 간격 묶음 조회로 스스로 바꾼다(첫 몇 초만 살짝 늦음).
- 영상 분석의 실시간 프레임(NDJSON)도 임시 터널에서 모아져 늦게 보일 수 있다. 영상 시연은 노트북 화면에서 하는 것을 권한다.
- 주소를 아는 사람은 누구나 분석을 돌릴 수 있다(Gemini 호출 포함). 조원에게만 공유하고 보여 준 뒤 끈다.

## 구성

| 폴더 | 담당 브랜치 | 내용 |
|---|---|---|
| [`frontend/`](frontend/) | `frontend` | 관리자 웹 화면 (React + Vite) |
| [`backend/`](backend/) | `backend` | REST API·DB·분석 실행 (FastAPI) |
| [`ai/`](ai/) | `ai` | 클릭 검출(모델 A)·이상 판정(통계 기준, 학습 모델 아님)·평가, 영상 분석(`shrimp_ai.vision`, YOLO) |
| [`data_pipeline/`](data_pipeline/) | `data_pipeline` | 녹음 수집·정리·라벨링·합성 데이터·데이터셋 버전 관리 |
| [`docs/`](docs/) | `main` | 아키텍처·결정 기록 |

## 브랜치 전략

```
main ─────────────●──────────────●──────────────●────────▶  (항상 동작하는 통합본)
                 ╱              ╱              ╱
frontend ──●──●─╯   backend ──●╯   ai ──●──●─╯   data_pipeline ──●──▶
```

- `main`: 통합본. 각 영역 브랜치에서 작업이 한 단위로 끝나면 `main`으로 병합합니다.
- 영역 브랜치(`frontend`, `backend`, `ai`, `data_pipeline`): 해당 폴더만 수정합니다. 다른 영역을 바꿔야 하면 그 영역 브랜치에서 작업합니다.
- 다른 영역의 최신 변경이 필요하면 `main`을 영역 브랜치로 병합해 따라잡습니다 (`git merge main`).
- 큰 기능은 영역 브랜치에서 다시 갈라 작업해도 됩니다 (예: `backend/upload-api` → `backend`).
- 커밋 접두어: `feat:` `fix:` `test:` `docs:` `refactor:` `chore:`

```bash
git switch backend          # 백엔드 작업 시작
git merge main              # 다른 영역 변경 따라잡기
# … 작업·커밋 …
git switch main && git merge --no-ff backend   # 한 단위 끝나면 통합
```

## 영역 간 약속

- **데이터 흐름**: `data_pipeline` → (정리된 WAV·메타·라벨) → `ai` → (학습된 모델·기준) → `backend` → (REST API) → `frontend`
- **인터페이스 문서**: 영역 사이에 주고받는 형식은 [`docs/interfaces.md`](docs/interfaces.md)에 먼저 적고 구현합니다.
- **원본 음향·시설 정보는 외부 API(LLM 등)로 보내지 않습니다.**
- 녹음 파일·데이터셋·모델 가중치는 git에 올리지 않습니다 (`.gitignore`). 위치와 버전은 문서로 관리합니다.

각 폴더의 README에 실행 방법이 있습니다.
