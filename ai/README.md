# ai

클릭 검출(모델 A)·활동 지표·이상 판정(통계 기준)·평가. 작업 브랜치: `ai`

> 학습한 AI 모델은 클릭 검출(모델 A, CNN) 하나다. 이상 판정은 수조별 정상 기록의 평균·흔들림으로 만든 **통계 기준**이며 학습 모델이 아니다.

backend 는 이 폴더의 파이썬 패키지 `shrimp_ai` 를 가져다 씁니다.

## 실행 (PowerShell, ai 폴더에서)

```powershell
..\..\.venv\Scripts\python.exe -m pip install -r requirements.txt
..\..\.venv\Scripts\python.exe -m pip install -e .
..\..\.venv\Scripts\python.exe -m pytest

# 학습 (2단계 CNN + 신호처리 베이스라인 임계값) → artifacts/click_cnn.pt, detector.json
..\..\.venv\Scripts\python.exe -m shrimp_ai.train --data ..\data_pipeline\data\synthetic\mock_v1
# 평가 (모델 A·이상 판정, 수조별 정상 기준 생성, 시연 세션) → artifacts/eval_report.md, baselines/*.json
..\..\.venv\Scripts\python.exe -m shrimp_ai.evaluate --data ..\data_pipeline\data\synthetic\mock_v1
```

## 구조

```
청크(1초) ─► ① 후보 검출(신호처리) ─► ② CNN 판정 ─► 클릭 시각 ─► 분당 클릭 수 G(t) ─► 이상 판정(통계 기준) 점수·등급
```

```
src/shrimp_ai/
  config.py            모든 파라미터(대역·임계값·창·가중치). 하드코딩 금지
  sources.py           FileSource(배속 재생) / LiveSource(자리) — 실사용·시연은 이것만 다름
  detect/candidates.py 1단계: 대역통과 → 에너지 포락선 → 최근 5초 잡음 대비 임계값 → 최고점 → 불응기 병합
                       과거만 보고, 청크 크기와 무관하게 같은 결과. k 를 크게 주면 베이스라인 검출기
  detect/cnn.py        2단계: 후보 주변 32 ms 스펙트로그램(1–20 kHz) → 작은 CNN(약 2.4만 파라미터, GroupNorm)
  activity.py          G(t), Peak·초기 10분 AUC·30분 AUC·반응 시작·최고점 도달
  anomaly.py           이상 판정(통계 기준): 수조별 정상 기준(분 단위 μ·σ, σ 하한) → 매 분 점수·등급(조기 경보)
  engine.py            StreamingAnalyzer: feed(chunk) → 이벤트(clicks/minute/score/alert/final)
  dataset.py           세션 폴더 읽기
  train.py, evaluate.py
artifacts/             가중치·기준·리포트 (git 제외)
```

### 운영 소음 처리 (발표용)
[docs/noise-handling.md](docs/noise-handling.md) — 소음 종류, 처리 5단계, 결과, 한계. 그림은 `scripts/figure_noise_pipeline.py`.

### 데이터 사용 원칙
- 모델 A 학습: A 수조(소음 차단) 1–3일차, 검증: A 4일차. **B 수조(운영 소음)는 학습에 쓰지 않고 시험만** → 소음 강건성.
- 증강은 일반 백색 잡음과 ±1 ms 이동만. B 의 기포 소리는 학습 중에 보지 않는다.
- 정상 기준은 정답 클릭이 아니라 **모델 A 출력** G(t) 로 만든다(실사용과 같은 조건).
- 이상 판정 평가: 수조 안에서 하루씩 빼고 기준을 만든 뒤 뺀 날로 오경보율, 그 날을 변형한 합성 이상(Peak 감소·지연·조기 감쇠)으로 탐지율.
- 현재 데이터는 모크(샘플 클릭 16개 기반)라 수치는 **파이프라인 검증용이며 실측 성능이 아니다.**

### 이상 판정 점수 (통계 기준)
`Score = 0.5·max(0, −z_AUC) + 0.3·max(0, −z_peak) + 0.2·max(0, z_onset)` — 급이 후 0분부터 지금까지를 같은 경과 시간의 정상 기준과 비교.
주의 ≥ 1.25, 경보 ≥ 2.0, 급이 후 3분부터, **2분 연속** 기준 이상일 때만 등급이 오른다(일시적 흔들림 무시).
10분에 조기 판정, 30분에 확정. 값은 `AnomalyConfig`.

### 베이스라인 두 가지
- `baseline`: 신호처리만, A 검증 세션으로 임계값 선택 (CNN 과 같은 데이터 조건)
- `baseline_day1`: 신호처리만, 설계서 v2 **Day 1 게이트** — 두 조건의 1일차로 임계값을 정하고 2–4일차에 고정.
  B 소리를 본 베이스라인이므로 CNN 과의 공정 비교는 B 2–4일차(`B_day2_4`)에서 한다.
- 임계값은 F1 이 거의 평평할 때 극단값으로 가지 않도록 "최고 F1 에서 0.005 안쪽인 가장 작은 k".

## 영상 분석 (YOLO 이동 탐지, `shrimp_ai.vision`)

친구 작업(SHRIMP AI V2.1)을 이 패키지로 옮겼다. 계산은 원본과 같다.

```
프레임(간격 stride) ─► YOLO(OpenVINO, shrimp·feces·feed) ─► 새우만 ByteTrack ─► 중심점 이동 속도(px/s)
                                    └─► 상자 주변 밝기 대비로 새우·사료·미세 입자 마스크 ─► 사료 추정 면적(px²)
                                                    급이 영역(ROI) 안 추적 수·체류 시간, 체류·이동 히트맵, 속도 분포
```

```
src/shrimp_ai/vision/
  detector.py   YOLO 래퍼(장치 실패 시 cpu 로 다시) · tracker.py ByteTrack · masks.py 마스크 · behavior.py 행동 요약
  analyzer.py   VideoAnalyzer.run(): 이벤트를 차례로 내고 결과 CSV·PNG·ZIP 을 쓴다
```

- 모델: `artifacts/yolo/best_openvino_model/`(YOLO11m, 입력 1280, ultralytics 8.4.220 로 변환). `best.pt` 도 같은 폴더.
- 파라미터: `config.VisionConfig`. 이동량은 화면 픽셀 기준이고 실제 거리로 보정하지 않았다. 사료 면적은 무게가 아니다.
- 상대 활동량 = 처음 5초 평균 이동 속도를 100 으로 본 값.
- 테스트(`tests/test_vision.py`)는 가짜 검출기·추적기로 루프·파일 출력만 본다(실제 모델 성능 아님).

## 반자동 클릭 라벨링 (실측 녹음용)

AI 가 클릭 후보를 먼저 찍고, 사람은 웹 화면에서 맞다/아니다만 고른다. 결과는 `clicks.csv`·`distractors.csv`
(docs/interfaces.md 형식)라서 그대로 재학습·평가에 쓴다. 녹음은 로컬에서만 다룬다.

```powershell
# 1) 후보 미리 찍기 — 샘플레이트·채널은 녹음 파일에서 읽고, 모델 샘플레이트로 맞춰 돌린다
..\..\.venv\Scripts\python.exe -m shrimp_ai.labeler propose <녹음.wav> --out <작업폴더> --start-min 8 --end-min 16
#    --model none : CNN 없이 후보만(확률 없음) · --k 6 : 후보를 더 넓게 · --channel 1 : 다채널이면 채널 선택
# 2) 확인 화면 (http://127.0.0.1:5600)
..\..\.venv\Scripts\python.exe -m shrimp_ai.labeler serve <작업폴더>
```

- **후보 확인**: AI 가 헷갈린 것(확률이 판정 임계값 근처)부터 보여 준다. `1` 클릭 · `2` 아님(종류 선택) · `3` 모르겠음 · `Space` 1/4배속 듣기.
- **한꺼번에**: 확률 기준 이상/이하를 일괄 판정. 확률 눈금은 모델마다 달라 기본값(≥0.5 클릭, ≤0.03 아님)은
  모크 B1 8분 구간에서 오판 0개였던 값이다. 실측에서는 몇십 개를 직접 본 뒤 조정해서 쓴다.
- **놓친 클릭 찾기**: 0.25~2초 구간을 넘겨 보며 빈 곳을 누르면 근처 파형 최고점에 클릭을 추가한다.
- **정답 파일 저장**: '모르겠음'과 미판정은 정답에 넣지 않는다. 판정은 누를 때마다 `labels.csv` 에 바로 저장된다.
- 모크 B1 4일차 8~16분 시험: 후보 944개 → 일괄 판정 후 사람이 볼 것 399개, 정답 클릭 286개 전부 후보에 포함.

## 할 일
- [x] 신호처리 베이스라인·2단계 CNN·스트리밍 엔진
- [x] 활동 지표 · 정상 기준 · 이상 점수
- [x] 반자동 라벨링 도구(`shrimp_ai.labeler`)
- [ ] 실측 데이터: Day 1 로 대역·임계값 재설정, 사람 라벨로 CNN 재학습
