"""작은 고정 입력으로 마스크·렌더·행동 단위를 검증한다."""

import unittest

import numpy as np

from shrimp_vision.behavior import Behavior
from shrimp_vision.masks import make_masks, render


class MaskTests(unittest.TestCase):
    """연구 마스크의 면적·우선순위·클리핑을 확인한다."""

    def test_flat_frame_empty_masks(self):
        """균일 영상의 상자는 직사각형 채움으로 변하지 않는다."""
        frame = np.full((64, 64, 3), 180, np.uint8)
        masks = make_masks(frame, [[-5, -3, 70, 70], [20, 20, 10, 10]], ["shrimp", "feed"])
        self.assertTrue(all(not m.any() for m in masks[:3]))
        self.assertEqual(masks[3], 0)

    def test_feed_union_not_double_counted(self):
        """겹친 사료 상자에서도 실제 어두운 9픽셀만 한 번 센다."""
        frame = np.full((64, 64, 3), 180, np.uint8)
        frame[30:33, 30:33] = 0
        _, feed, dots, count = make_masks(frame, [[28, 28, 35, 35]]*2, ["feed", "feed"])
        self.assertEqual(int(feed.sum()), 9)
        self.assertEqual(int(dots.sum()), 0)
        self.assertEqual(count, 0)

    def test_small_dot_outside_detection(self):
        """상자 밖 미세 후보는 확정 사료 클래스와 구분한다."""
        frame = np.full((64, 64, 3), 180, np.uint8)
        frame[32, 32] = 0
        shrimp, feed, dots, count = make_masks(frame, [], [])
        self.assertFalse(shrimp.any() or feed.any())
        self.assertEqual(count, 1)
        self.assertEqual(int(dots.sum()), 1)

    def test_render_color_alpha_and_feed_priority(self):
        """겹친 픽셀은 사료색·원본 alpha가 우선한다."""
        frame = np.full((2, 2, 3), 100, np.uint8)
        shrimp = np.array([[True, True], [False, False]])
        feed = np.array([[False, True], [False, False]])
        dots = np.array([[False, False], [True, False]])
        image = render(frame, shrimp, feed, dots)
        self.assertTrue(np.array_equal(image[0, 0], np.array([124, 182, 69], np.uint8)))
        self.assertTrue(np.array_equal(image[0, 1], np.array([208, 187, 64], np.uint8)))
        self.assertTrue(np.array_equal(image[1, 0], np.array([94, 145, 205], np.uint8)))
        self.assertTrue(np.array_equal(image[1, 1], frame[1, 1]))


class BehaviorTests(unittest.TestCase):
    """ROI·체류·그리드·속도 단위를 검증한다."""

    def test_roi_inclusive_boundary(self):
        """정규화 ROI의 네 경계를 모두 포함한다."""
        b = Behavior(100, 100, .1, [.25, .25, .75, .75])
        for x, y in [(25, 25), (75, 75), (25, 75), (75, 25)]:
            self.assertTrue(b.inside(x, y))
        self.assertFalse(b.inside(24.99, 50))

    def test_observed_dwell_and_completed_tracklets(self):
        """활성 tracklet을 종료 평균에 섞지 않는다."""
        b = Behavior(100, 100, .1, [0, 0, 1, 1])
        first = b.update({1: (10, 10)}, {}, .1)
        self.assertIsNone(first["roi_mean_tracklet_seconds"])
        b.update({1: (10, 10), 2: (20, 20)}, {1: (10, 10)}, .1)
        third = b.update({2: (20, 20)}, {1: (10, 10), 2: (20, 20)}, .1)
        self.assertAlmostEqual(third["roi_observed_shrimp_seconds"], .4, places=12)
        self.assertAlmostEqual(third["roi_mean_tracklet_seconds"], .2, places=12)
        self.assertEqual(third["roi_completed_tracklets"], 1)
        self.assertEqual(b.snapshot()["roi_active_tracklets"], 1)

    def test_grid_speed_histogram_and_gap(self):
        """연속 중심점만 이동량과 속도 표본에 포함한다."""
        b = Behavior(100, 100, 1, None)
        b.update({1: (10, 10)}, {}, 1)
        b.update({1: (20, 10), 2: (90, 90)}, {1: (10, 10)}, 1)
        b.update({1: (40, 10)}, {}, .5)
        self.assertEqual(b.occ.shape, (32, 32))
        self.assertEqual(b.total_distance, 10)
        self.assertEqual(b.n, 1)
        self.assertEqual(b.hist[1], 1)
        self.assertEqual(int(b.hist.sum()), 1)
        self.assertAlmostEqual(float(b.occ.sum()), 3.5)

    def test_roi_speed_requires_both_points_inside(self):
        """ROI 진입 프레임의 전체 이동을 영역 내 속도로 세지 않는다."""
        b = Behavior(100, 100, 1, [.25, .25, .75, .75])
        value = b.update({1: (25, 50)}, {1: (20, 50)}, 1)
        self.assertIsNone(value["roi_mean_speed"])
