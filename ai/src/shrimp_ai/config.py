"""분석 파라미터. 대역·임계값·빈 크기 등은 모두 여기서 관리한다(하드코딩 금지).

하이드로폰 샘플레이트·클릭 대역은 미확정이므로 기본값만 두고 실데이터로 조정한다.
시간·주파수는 초·Hz 로 적고, 샘플 수는 실행 시 샘플레이트로 환산한다.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class AnalysisConfig:
    """분석 기본 설정."""

    band_low_hz: float = 2000.0       # 클릭 대역 하한
    band_high_hz: float = 20000.0     # 클릭 대역 상한 (나이퀴스트 초과 시 제한)
    bin_sec: float = 60.0             # CPM 집계 단위
    pre_window_min: float = 10.0      # 분석 창: 급이 전
    post_window_min: float = 30.0     # 분석 창: 급이 후
    auc_window_min: float = 10.0      # 급이 후 초기 AUC 구간
    eval_tolerance_ms: float = 5.0    # 클릭 매칭 허용오차(±)
    chunk_sec: float = 1.0            # 순차 처리 단위(실시간 입력과 같은 크기)


@dataclass(frozen=True)
class DetectorConfig:
    """1단계 후보 검출(신호처리). 과거 데이터만 쓰는 인과적 처리."""

    band_low_hz: float = 2000.0
    band_high_hz: float = 20000.0
    filter_order: int = 4
    envelope_lp_hz: float = 1500.0    # 에너지 포락선 평활
    noise_block_sec: float = 0.05     # 잡음 수준 추정 블록
    noise_history_sec: float = 5.0    # 잡음 수준 = 최근 이 시간 블록 중앙값들의 중앙값
    refractory_ms: float = 10.0       # 이보다 가까운 최고점은 하나로 합침
    candidate_k: float = 8.0          # 후보 임계값 = 잡음 에너지 × k (넓게 잡기)
    min_noise_energy: float = 1e-10   # 무음 구간 보호


@dataclass(frozen=True)
class LabelerConfig:
    """반자동 라벨링 도구. 실측 녹음의 샘플레이트·채널이 정해지지 않았으므로 모두 실행 시 바꿀 수 있게 둔다."""

    read_block_sec: float = 30.0      # 긴 녹음을 이 길이씩 읽는다(메모리 보호)
    resample_margin_sec: float = 0.05  # 블록 리샘플 경계 잡음을 피하는 양쪽 여유
    refine_ms: float = 2.0            # 시각을 원파형 |x| 최고점으로 다듬는 탐색 범위(±)
    review_window_ms: float = 50.0    # 후보 확인 화면: 후보 앞뒤로 보여 줄 길이(±)
    browse_window_sec: float = 1.0    # 놓친 클릭 찾기 화면 기본 길이
    view_points: int = 1200           # 파형 그림 가로 점 수
    spec_nfft_sec: float = 0.00533    # 화면 스펙트로그램 창 길이(48 kHz 에서 256 샘플)
    spec_max_cols: int = 600          # 화면 스펙트로그램 최대 열 수
    spec_dynamic_db: float = 60.0     # 화면 스펙트로그램 밝기 범위(최대값 아래 dB)
    display_fmax_hz: float = 24000.0  # 화면 스펙트로그램 상한(나이퀴스트보다 크면 나이퀴스트)


@dataclass(frozen=True)
class PatchConfig:
    """2단계 CNN 입력: 후보 최고점 주변 스펙트로그램."""

    pre_sec: float = 0.012
    post_sec: float = 0.020
    n_fft_sec: float = 0.00533        # 48 kHz 에서 256 샘플
    hop_sec: float = 0.00133          # 48 kHz 에서 64 샘플
    f_low_hz: float = 1000.0
    f_high_hz: float = 20000.0


@dataclass(frozen=True)
class AnomalyConfig:
    """모델 B: 정상 기준 비교와 점수·등급."""

    sd_floor_rel: float = 0.15        # σ 하한 = 평균의 15% + 아래 절대값 (표본 4개 보호)
    sd_floor_abs: float = 3.0
    onset_rise_cpm: float = 10.0      # 반응 시작 = 급이 전 평균보다 이만큼 + 아래 배수 σ 이상
    onset_k_sd: float = 3.0
    onset_sd_floor_min: float = 0.7
    w_auc: float = 0.5                # Score = w_auc·(−z_AUC)+ + w_peak·(−z_peak)+ + w_onset·(z_onset)+
    w_peak: float = 0.3
    w_onset: float = 0.2
    watch_score: float = 1.25         # 주의 (1.0 에서 정상 세션 '주의' 비율 29% → 1.25 에서 17%, 모크 LOO 기준)
    alert_score: float = 2.0          # 경보 (시안의 임계값 2.0)
    min_minutes_for_alert: int = 3    # 급이 후 이 분 수가 지나야 등급을 낸다
    persist_minutes: int = 2          # 이 분 수 연속으로 기준을 넘어야 등급이 올라감(일시적 흔들림 무시)
    early_minute: int = 10            # 조기 판정 시점


@dataclass(frozen=True)
class VisionConfig:
    """영상 분석(YOLO 이동 탐지). 친구 작업 SHRIMP AI V2.1 의 값을 그대로 옮김. 이동 단위는 화면 픽셀."""

    imgsz: int = 1280                 # YOLO 입력 크기(모델을 1280 으로 학습·변환)
    conf: float = 0.25                # 검출 신뢰도 하한
    max_det: int = 500                # 프레임당 최대 검출 수
    shrimp_class: str = "shrimp"      # 추적·이동량에 쓰는 클래스
    feed_class: str = "feed"
    track_high_thresh: float = 0.25   # ByteTrack 임계값
    track_low_thresh: float = 0.10
    new_track_thresh: float = 0.25
    match_thresh: float = 0.8
    track_buffer_sec: float = 1.0     # 놓친 개체를 기억하는 시간
    trail_sec: float = 2.0            # 화면에 그리는 이동 경로 길이
    baseline_sec: float = 5.0         # 상대 활동량 기준 = 처음 이 시간 평균 이동 속도
    behavior_grid: int = 32           # 체류·이동 히트맵 격자
    preview_size: int = 720           # 화면 전송 JPEG 긴 변(px)
    jpeg_quality: int = 78
    flush_every: int = 10             # CSV 를 이 프레임마다 디스크에 씀
    pause_poll_sec: float = 0.25      # 일시정지 중 확인 간격
