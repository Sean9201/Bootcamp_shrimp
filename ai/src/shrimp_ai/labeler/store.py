"""라벨 저장소: 제안(proposals.csv) + 사람의 판정(labels.csv) → 정답 파일(clicks.csv, distractors.csv)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from shrimp_ai.labeler.propose import PROPOSALS, SESSION

LABELS_FILE = "labels.csv"
LABELS = ("click", "not_click", "unsure")
KINDS = ("bubble", "impact", "pellet", "splash", "other")   # 클릭이 아닌 소리 종류(docs/interfaces.md)


class LabelStore:
    """작업 폴더 하나의 후보와 판정. 판정이 바뀔 때마다 labels.csv 에 바로 저장한다."""

    def __init__(self, folder: str | Path):
        self.dir = Path(folder)
        self.session = json.loads((self.dir / SESSION).read_text(encoding="utf-8"))
        self.items: dict[str, dict] = {}
        with (self.dir / PROPOSALS).open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                self.items[r["id"]] = {"id": r["id"], "t": float(r["time_sec"]),
                                       "prob": float(r["prob"]) if r["prob"] else None,
                                       "snr": float(r["snr"]), "amp": float(r["amp"]),
                                       "source": "proposal", "label": None, "kind": None}
        path = self.dir / LABELS_FILE
        if path.exists():
            with path.open(encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    it = self.items.get(r["id"])
                    if it is None:      # 사람이 추가한 클릭
                        it = self.items[r["id"]] = {"id": r["id"], "t": float(r["time_sec"]), "prob": None,
                                                    "snr": None, "amp": float(r["amp"] or 0), "source": "manual"}
                    it["label"], it["kind"] = r["label"] or None, r["kind"] or None

    # ------------------------------------------------------------ 변경
    def set(self, item_id: str, label: str | None, kind: str | None = None) -> dict:
        """판정. label=None 이면 판정 취소. 클릭이 아니면 종류(기본 other)를 붙인다."""
        it = self.items[item_id]
        if label is not None and label not in LABELS:
            raise ValueError(f"label 은 {LABELS} 중 하나")
        if kind is not None and kind not in KINDS:
            raise ValueError(f"kind 는 {KINDS} 중 하나")
        it["label"] = label
        it["kind"] = (kind or "other") if label == "not_click" else None
        self.save()
        return it

    def add_manual(self, t: float, amp: float) -> dict:
        """모델이 놓친 클릭을 사람이 추가."""
        n = 1 + max([int(i[1:]) for i in self.items if i.startswith("m")] or [0])
        it = {"id": f"m{n:05d}", "t": t, "prob": None, "snr": None, "amp": amp, "source": "manual",
              "label": "click", "kind": None}
        self.items[it["id"]] = it
        self.save()
        return it

    def remove(self, item_id: str) -> None:
        """사람이 추가한 것은 지우고, 제안은 판정만 취소."""
        if self.items[item_id]["source"] == "manual":
            del self.items[item_id]
            self.save()
        else:
            self.set(item_id, None)

    def bulk(self, label: str, min_prob: float | None = None, max_prob: float | None = None,
             kind: str | None = None) -> int:
        """아직 판정 안 한 제안 중 확률 조건에 맞는 것을 한꺼번에 판정(확실한 것은 사람이 하나씩 볼 필요 없음)."""
        n = 0
        for it in self.items.values():
            p = it["prob"]
            if it["source"] != "proposal" or it["label"] is not None or p is None:
                continue
            if (min_prob is None or p >= min_prob) and (max_prob is None or p <= max_prob):
                it["label"] = label
                it["kind"] = (kind or "other") if label == "not_click" else None
                n += 1
        self.save()
        return n

    # ------------------------------------------------------------ 저장·내보내기
    def save(self) -> None:
        rows = sorted((i for i in self.items.values() if i["label"] or i["source"] == "manual"), key=lambda i: i["t"])
        tmp = self.dir / (LABELS_FILE + ".tmp")
        with tmp.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["id", "time_sec", "label", "kind", "source", "amp"])
            for i in rows:
                w.writerow([i["id"], f"{i['t']:.6f}", i["label"] or "", i["kind"] or "", i["source"], f"{i['amp']:.6f}"])
        tmp.replace(self.dir / LABELS_FILE)

    def counts(self) -> dict:
        c = {"total": len(self.items), "click": 0, "not_click": 0, "unsure": 0, "todo": 0, "manual": 0}
        for i in self.items.values():
            c[i["label"] or "todo"] += 1
            c["manual"] += i["source"] == "manual"
        return c

    def export(self) -> dict:
        """clicks.csv(time_sec,amp) · distractors.csv(time_sec,kind,amp). '모르겠음'과 미판정은 넣지 않는다."""
        items = sorted(self.items.values(), key=lambda i: i["t"])
        clicks = [i for i in items if i["label"] == "click"]
        others = [i for i in items if i["label"] == "not_click"]
        with (self.dir / "clicks.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["time_sec", "amp"])
            w.writerows([[f"{i['t']:.6f}", f"{i['amp']:.6f}"] for i in clicks])
        with (self.dir / "distractors.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["time_sec", "kind", "amp"])
            w.writerows([[f"{i['t']:.6f}", i["kind"] or "other", f"{i['amp']:.6f}"] for i in others])
        return {"clicks": len(clicks), "distractors": len(others), **self.counts()}
