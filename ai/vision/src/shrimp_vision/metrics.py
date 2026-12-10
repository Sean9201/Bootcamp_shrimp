"""원본 프론트의 활동량과 1초 그래프 집계를 독립 엔진에서도 제공한다."""

import math
import statistics
from collections import OrderedDict


def relative_activity(speed, baseline):
    """첫 5초 속도 기준이 양수일 때만 상대 활동량을 계산한다."""
    return 100 * speed / baseline if speed is not None and baseline is not None and baseline > 0 else None


class GraphAccumulator:
    """유효 관측 수 가중 속도·면적 중앙값을 최근 300초만 보관한다."""

    def __init__(self):
        self.bins = OrderedDict()

    def add(self, row):
        """표시용 집계이며 원본 프레임이나 CSV 행을 생략하지 않는다."""
        key = math.floor(row["seconds"])
        b = self.bins.setdefault(key, dict(t=key + .5, sum=0., n=0, feed=[], dot=[], total=[], roi=[]))
        if row["mean_speed"] is not None:
            b["sum"] += row["mean_speed"] * row["valid"]
            b["n"] += row["valid"]
        for field, column in (("feed", "feed_area"), ("dot", "dot_area"), ("total", "total_area")):
            b[field].append(row[column])
        if row["roi_count"] is not None:
            b["roi"].append(row["roi_count"])
        while len(self.bins) > 300:
            self.bins.popitem(last=False)

    def snapshot(self, baseline):
        """기준이 정해지면 보관 중인 그래프도 같은 기준으로 다시 계산한다."""
        result = []
        for b in self.bins.values():
            speed = b["sum"] / b["n"] if b["n"] else None
            result.append(dict(t=b["t"], speed=speed, activity=relative_activity(speed, baseline),
                               **{n: statistics.median(b[n]) if b[n] else None
                                  for n in ("feed", "dot", "total", "roi")}))
        return result
