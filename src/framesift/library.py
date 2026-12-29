"""Qt-free library logic: filtering, sidebar counts and the sections the gallery shows.

Similar groups are global (computed over the whole folder). Subject views split each
group by subject/action bucket, so photos from different buckets are never shown in one
group; bucket members that belong to no group are collected under "其他照片".
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path

from .advice import CATEGORIES, CATEGORY_OF, dynamic_flags, waived
from .composition import keys as composition_keys
from .composition import summary as composition_summary
from .culling import DONE, NEW, REVIEW, STARTED, Tally, tally
from .embedding import decode as _decode_vector
from .i18n import say
from .intent import group_intent
from .review import evidence
from .similarity import _distance, _features, shooting_order
from .subjects import ACTIONS, SUBJECTS

FLAG_NAMES = {"blur": "疑似不清晰", "overexposed": "疑似高光截断", "underexposed": "疑似暗部不足"}
BASIC_FLAGS = tuple(FLAG_NAMES)
FLAG_NAMES.update(
    cut="主体被画面裁切", cut_slight="主体轻微出框", member_cut="同类主体出框", limb_cut="人物肢体出框或关节处裁切",
    missed_focus="疑似跑焦", motion_blur="疑似主体运动模糊", shake="疑似机身抖动",
    directional="方向性模糊待查", soft_target="关键区域细节偏低", soft_subject="主体细节偏低", noise="预览噪声偏高",
    subject_dark="主体逆光剪影", subject_bright="主体高光溢出", small="主体过小（裁切后像素不足）",
    closed="疑似闭眼", half="疑似半闭眼", blocked="遮挡或角度待查", missing="人脸可能漏检", uncertain="眼部待确认",
    soft_face="面部细节偏低", incomplete="局部分析失败", group_soft="比同组明显模糊",
)
# Findings that do not stop a photo from being suggested as a replacement.
_ACCEPTABLE = {"cut_slight"}
# Findings that only say the program could not tell. They ask for a look, they are no defect.
UNCONFIRMED = {"unmeasured", "missing", "uncertain", "blocked"}
# One visible defect often raises several findings; these are counted as a single observation.
_SAME = (
    {"blur", "missed_focus", "motion_blur", "shake", "directional", "soft_target", "soft_subject", "soft_face",
     "group_soft"},
    {"overexposed", "subject_bright"},
    {"underexposed", "subject_dark"},
)
SORTS = {"default": "默认顺序", "sharpness": "清晰度优先", "issues": "问题照片优先", "rating": "星级优先",
         "score": "选片建议优先", "time": "拍摄顺序"}
UNSET_ACTION = "未确定动作"


def flagged(record: dict) -> list[str]:
    a = record.get("analysis", {})
    dismissed = record.get("dismissed", [])
    extra = set(evidence(record).get("flags", [])) | set(dynamic_flags(record))
    excused = waived(record)
    return [key for key in FLAG_NAMES if (a.get(key) or key in extra) and key not in dismissed and key not in excused]


def observations(record: dict, confirmed: bool = False) -> int:
    """How many separate things the current flags point at; ``confirmed`` leaves out UNCONFIRMED."""
    found = set(flagged(record)) - (UNCONFIRMED if confirmed else set())
    return sum(bool(found & same) for same in _SAME) + len(found - set().union(*_SAME))


def problem_categories(record: dict) -> list[str]:
    """Kinds of problem (advice.CATEGORIES order) among the photo's current flags."""
    found = {CATEGORY_OF.get(key) for key in flagged(record)}
    return [c for c in CATEGORIES if c in found]


def in_category(record: dict, category: str) -> bool:
    return any(CATEGORY_OF.get(key) == category for key in flagged(record))


def clean_preview(record: dict) -> bool:
    """A dismissed warning is still evidence against automatic recommendation."""
    a = record.get("analysis") or {}
    # v0.3 caches only recorded the texture decision in the evidence text.
    measurable = a.get("focus_measurable")
    if measurable is None:
        measurable = a.get("confidence", "").startswith("局部存在较窄边缘")
    return bool(
        measurable and not record.get("error") and a.get("sharpness", 0) > 0
        and all(a.get(key) is False or key in waived(record) for key in BASIC_FLAGS)
        and not set(evidence(record).get("flags", [])) - _ACCEPTABLE - waived(record) and not dynamic_flags(record)
    )


def effective_subject(record: dict) -> dict:
    subject = record.get("subject_override")
    if subject is None:
        subject = record.get("subject") or {}
    primary = subject.get("primary", "待确认")
    if primary not in SUBJECTS:
        primary = "待确认"
    return {"primary": primary, "action": (subject.get("action") or "") if primary == "人物" else ""}


def name_of(record: dict) -> str:
    return Path(record["primary"]).name


@dataclass
class Section:
    key: str
    title: str
    ids: list[str] = field(default_factory=list)
    level: int = 1  # 0: heading row without photos; 1: photo section
    representative: str | None = None
    differences: dict[str, float | None] = field(default_factory=dict)
    group: int | None = None  # index into Library.groups for similar sections
    total: int = 0  # members before filtering (for "3 / 5 张")
    note: str = ""  # one-line burst summary for similar groups (intent.group_intent)
    members: list[str] = field(default_factory=list)  # of a group, before filtering

    @property
    def is_group(self) -> bool:
        return self.group is not None


@dataclass
class Filters:
    query: str = ""
    min_rating: int = 0
    sort: str = "default"
    tag: str = ""
    replacement: str = ""
    composition: str = ""  # a composition type key; "" for any
    progress: str = ""  # a PROGRESS key: how far the photo's similar group has been marked


# Filter choices for similar groups by how far they have been marked (culling.Tally.state).
PROGRESS = {"open": (NEW, STARTED), REVIEW: (REVIEW,), DONE: (DONE,)}

VIEW_TITLES = {
    "all": "所有照片",
    "similar": "相似组",
    "flagged": "质量提示",
    "keep": "保留候选",
    "review": "待检查",
    "ignore": "忽略",
    "errors": "无法读取",
    "subjects": "全部主体",
}


def view_title(view: str) -> str:
    if view.startswith("subject:"):
        parts = view.split(":", 2)
        return parts[1] if len(parts) == 2 else f"{parts[1]} · {parts[2] or UNSET_ACTION}"
    return VIEW_TITLES.get(view, "所有照片")


class Library:
    def __init__(self):
        self.records: list[dict] = []
        self.by_id: dict[str, dict] = {}
        self.groups: list[list[str]] = []
        self.judging_task = ""  # what the photos are for ("" = by subject), set by the window
        self._scores: dict[str, tuple[tuple, dict]] = {}
        self._group_of: dict[str, int] = {}
        self._candidate_groups: set[int] = set()
        self._progress_groups: set[int] = set()
        self._distances: dict[tuple[str, str], tuple[dict, dict, float | None]] = {}
        self._parsed: dict[str, tuple[dict, object]] = {}
        self._vectors: dict[str, tuple[object, object]] = {}
        self._counted: tuple[int, dict[str, int]] = (0, {})  # records seen by counts(), and its result

    # ----- content -------------------------------------------------------------------------
    def set_records(self, records: list[dict]):
        self.records = list(records)
        self._counted = (0, {})
        self.by_id = {r["id"]: r for r in self.records}
        self._distances.clear()
        self._scores.clear()
        self._parsed.clear()
        self._vectors.clear()
        self.set_groups([[i for i in g if i in self.by_id] for g in self.groups])

    def add_record(self, record: dict):
        if record["id"] in self.by_id:
            index = next(i for i, r in enumerate(self.records) if r["id"] == record["id"])
            self.records[index] = record
            self._counted = (0, {})
        else:
            self.records.append(record)
        self.by_id[record["id"]] = record
        index = self.group_of(record["id"])
        if index is not None:
            self._apply_intent(self.groups[index])

    def update_records(self, updates: dict[str, dict]):
        """Merge fields analysed later into existing records, then re-read the affected bursts."""
        touched = set()
        for identity, fields in updates.items():
            record = self.by_id.get(identity)
            if record is not None:
                record.update(fields)
                touched.add(self.group_of(identity))
        self._counted = (0, {})
        for index in touched - {None}:
            self._apply_intent(self.groups[index])

    def set_groups(self, groups: list[list[str]]):
        """Members, and groups by their first photo, are kept in shooting order.

        Grouping returns IDs, which are path hashes: their own order is arbitrary. The first
        photo of a group is also its representative. IDs without a record yet (groups are
        restored before their records) stay last until ``set_records`` orders them.
        """

        def order(identity: str) -> tuple:
            record = self.by_id.get(identity)
            return (1,) if record is None else (0, *shooting_order(record))

        ordered = [sorted(g, key=order) for g in groups if len(g) > 1]
        self.groups = sorted(ordered, key=lambda g: order(g[0]))
        self._group_of = {identity: index for index, group in enumerate(self.groups) for identity in group}
        for record in self.records:
            record.pop("_group", None)
        for group in self.groups:
            self._apply_intent(group)

    def _apply_intent(self, group: list[str]):
        """Read the burst as a whole (see intent.py) and keep the context on its members."""
        members = [self.by_id[i] for i in group if i in self.by_id]
        context = group_intent(members)
        for record in members:
            if record["id"] in context:
                record["_group"] = context[record["id"]]
            else:
                record.pop("_group", None)

    def group_note(self, index: int) -> str:
        for identity in self.groups[index]:
            record = self.by_id.get(identity)
            if record and record.get("_group"):
                return " · ".join(record["_group"]["summary"])
        return ""

    def group_of(self, identity: str) -> int | None:
        return self._group_of.get(identity)

    def members(self, identity: str) -> list[dict]:
        """The photo's whole similar group, itself included; empty for a single photo."""
        index = self.group_of(identity)
        return [] if index is None else [self.by_id[i] for i in self.groups[index] if i in self.by_id]

    def merge(self, identities: list[str]) -> bool:
        if len(identities) < 2:
            return False
        selected = set(identities)
        remaining = [[i for i in group if i not in selected] for group in self.groups]
        self.set_groups([g for g in remaining if len(g) > 1] + [sorted(identities)])
        return True

    def split(self, identities: list[str]) -> bool:
        selected = set(identities)
        if not selected & set(self._group_of):
            return False
        self.set_groups([[i for i in group if i not in selected] for group in self.groups])
        return True

    # ----- filtering -----------------------------------------------------------------------
    def _candidate(self, identity: str) -> bool:
        r = self.by_id[identity]
        return r.get("mark") != "ignore" and clean_preview(r)

    def alternatives(self, identity: str, limit: int = 3) -> list[dict]:
        index = self.group_of(identity)
        if index is None:
            return []
        source = self.by_id[identity]
        candidates = [self.by_id[i] for i in self.groups[index] if i != identity and self._candidate(i)]
        # Compare to the selected frame, even when it isn't the group representative.
        base = self.feature(source)

        def rank(record):
            return (_distance(base, self.feature(record)), -record["analysis"]["sharpness"], record["id"])

        return sorted(candidates, key=rank)[:limit]

    def peers_without(self, identity: str, keys: set[str]) -> list[dict]:
        """Same-group photos showing none of ``keys``, not marked ignore, the likeliest replacement first."""
        index = self.group_of(identity)
        if index is None:
            return []
        found = [
            self.by_id[i] for i in self.groups[index]
            if i != identity and i in self.by_id and not self.by_id[i].get("error")
            and self.by_id[i].get("mark") != "ignore" and not keys & set(flagged(self.by_id[i]))
        ]
        from .judging import order

        def rank(record):
            # Detail relative to the burst is a fair hint here: same subject, light and distance.
            return (order(self.scores(record)), observations(record, confirmed=True),
                    -(record.get("_group") or {}).get("detail_ratio", 0), record["primary"].casefold())

        return sorted(found, key=rank)

    def passes(self, record: dict, filters: Filters) -> bool:
        if filters.tag == "clean":
            if not clean_preview(record):
                return False
        elif filters.tag.startswith("cat:"):
            if not in_category(record, filters.tag[4:]):
                return False
        elif filters.tag and filters.tag not in flagged(record):
            return False
        if filters.replacement:
            available = self.group_of(record["id"]) in self._candidate_groups
            if not flagged(record) or available != (filters.replacement == "yes"):
                return False
        if filters.progress and self.group_of(record["id"]) not in self._progress_groups:
            return False
        if filters.composition and filters.composition not in composition_keys(record):
            return False
        if record.get("rating", 0) < filters.min_rating:
            return False
        query = filters.query.casefold().strip()
        return not query or any(
            query in text.casefold()
            for text in (
                record["primary"], record.get("tags", ""), composition_summary(record), say(composition_summary(record)),
            )
        )

    def in_view(self, record: dict, view: str) -> bool:
        if view.startswith("subject:"):
            parts = view.split(":", 2)
            subject = effective_subject(record)
            return subject["primary"] == parts[1] and (len(parts) == 2 or subject["action"] == parts[2])
        if view == "similar":
            return record["id"] in self._group_of
        if view == "flagged":
            return bool(flagged(record))
        if view in {"keep", "review", "ignore"}:
            return record.get("mark") == view
        if view == "errors":
            return bool(record.get("error"))
        return True

    def scores(self, record: dict) -> dict:
        """``judging.judge`` for a photo, kept until anything it reads is replaced: the gallery
        asks for every visible photo on each repaint, and a sort for all of them. The suggestion
        depends on what was entered for the rest of the group, so it is always made anew."""
        from .judging import judge, suggest  # judging builds on this module

        used = (*(record.get(key) for key in ("analysis", "subject", "composition", "appearance", "_group", "judgement")),
                record.get("subject_override"), record.get("dismissed"), record.get("deferred"), self.judging_task)
        cached = self._scores.get(record["id"])
        if cached is None or any(a is not b for a, b in zip(cached[0][:7], used[:7])) or cached[0][7:] != (list(used[7] or []), *used[8:]):
            cached = ((*used[:7], list(used[7] or []), *used[8:]), judge(record, self.judging_task))
            self._scores[record["id"]] = cached
        suggestion, reason = suggest(record, self.members(record["id"]), cached[1])
        return cached[1] | {"suggestion": suggestion, "suggestion_reason": reason}

    def _sorted(self, values: list[dict], sort: str) -> list[dict]:
        if sort == "score":
            from .judging import order  # judging builds on this module

            return sorted(values, key=lambda r: order(self.scores(r)))
        if sort == "time":
            return sorted(values, key=shooting_order)
        if sort == "sharpness":
            return sorted(values, key=lambda r: -r.get("analysis", {}).get("sharpness", 0))
        if sort == "issues":
            return sorted(values, key=lambda r: -observations(r))
        if sort == "rating":
            return sorted(values, key=lambda r: -r.get("rating", 0))
        return values

    # ----- progress ------------------------------------------------------------------------
    def tally(self, ids: list[str]) -> Tally:
        return tally(ids, self.by_id.get)

    def progress(self) -> dict[str, int]:
        """How far picking has come, for the overview shown while no photo is selected."""
        groups = [self.tally(group) for group in self.groups]
        return {
            "photos": len(self.records), "groups": len(groups), "grouped": sum(t.total for t in groups),
            "open": sum(bool(t.unmarked) for t in groups), "started": any(t.marked for t in groups),
            "unmarked": sum(t.unmarked for t in groups),
        }

    # ----- sidebar -------------------------------------------------------------------------
    def counts(self, appended: bool = False) -> dict[str, int]:
        """``appended`` adds only the photos that arrived since the last call. It is for a running
        scan, which asks several times a second; anything else may have changed older photos."""
        done, counts = self._counted if appended else (0, {})
        counts = dict(counts) or dict.fromkeys(("flagged", "keep", "review", "ignore", "errors"), 0)
        counts.update(all=len(self.records), similar=len(self.groups), subjects=len(self.records))
        for record in self.records[done:]:
            counts["flagged"] += bool(flagged(record))
            counts["errors"] += bool(record.get("error"))
            if record.get("mark"):
                counts[record["mark"]] += 1
            subject = effective_subject(record)
            key = f"subject:{subject['primary']}"
            counts[key] = counts.get(key, 0) + 1
            if subject["primary"] == "人物":
                counts[f"{key}:{subject['action']}"] = counts.get(f"{key}:{subject['action']}", 0) + 1
        self._counted = (len(self.records), counts)
        return dict(counts)

    def person_actions(self, counts: dict[str, int] | None = None) -> list[str]:
        """Known actions first, then any stored action names, then the unset action."""
        prefix = "subject:人物:"
        seen = [key.removeprefix(prefix) for key in counts or self.counts() if key.startswith(prefix)]
        return [a for a in dict.fromkeys([*ACTIONS, "", *seen]) if a in seen]

    # ----- sections ------------------------------------------------------------------------
    def _differences(self, representative: dict, members: list[dict]) -> dict[str, float | None]:
        result: dict[str, float | None] = {}
        base = representative.get("analysis", {})
        for record in members:
            analysis = record.get("analysis", {})
            key = (representative["id"], record["id"])
            cached = self._distances.get(key)
            # Memoised per analysis object: a re-scanned record carries a new dict and is recomputed.
            if cached is not None and cached[0] is base and cached[1] is analysis:
                result[record["id"]] = cached[2]
                continue
            try:
                if representative.get("error") or record.get("error"):
                    raise ValueError("无法读取")
                value = float(_distance(self.feature(representative), self.feature(record)))
            except (KeyError, TypeError, ValueError, OverflowError):
                value = None
            self._distances[key] = (base, analysis, value)
            result[record["id"]] = value
        return result

    def feature(self, record: dict):
        """Parsed similarity features, cached per analysis object (see similarity.distance).

        Also handed to group_similar on a worker thread, so a regroup leaves the cache warm for the
        similar view. Entries are validated by analysis identity, so concurrent fills are harmless.
        """
        analysis = record.get("analysis", {})
        cached = self._parsed.get(record["id"])
        if cached is None or cached[0] is not analysis:
            cached = (analysis, _features(analysis))
            self._parsed[record["id"]] = cached
        return cached[1]

    def vector(self, record: dict):
        """Decoded grouping feature (or None), cached per stored embedding object like ``feature``."""
        stored = record.get("embedding")
        cached = self._vectors.get(record["id"])
        if cached is None or cached[0] is not stored:
            cached = (stored, _decode_vector(stored))
            self._vectors[record["id"]] = cached
        return cached[1]

    def _group_section(self, key, title, index, members: list[dict], representative: dict, sort, total):
        differences = self._differences(representative, members)
        if sort == "default":
            members = sorted(
                members,
                key=lambda r: (
                    r["id"] != representative["id"],
                    differences[r["id"]] is None,
                    differences[r["id"]] or 0,
                    r["primary"].casefold(),
                    r["id"],
                ),
            )
        else:
            members = self._sorted(members, sort)
        return Section(
            key, title, [r["id"] for r in members], 1, representative["id"], differences, index, total
        )

    def sections(self, view: str, filters: Filters) -> list[Section]:
        if filters.replacement:
            self._candidate_groups = {
                n for n, group in enumerate(self.groups) if any(self._candidate(i) for i in group)
            }
        if filters.progress:
            wanted = PROGRESS[filters.progress]
            self._progress_groups = {n for n, group in enumerate(self.groups) if self.tally(group).state in wanted}
        if view == "similar":
            return self._similar_sections(filters)
        if view == "subjects" or view.startswith("subject:"):
            return self._subject_sections(view, filters)
        values = self.records
        if view != "all" or replace(filters, sort="default") != Filters():
            values = [r for r in values if self.in_view(r, view) and self.passes(r, filters)]
        values = self._sorted(values, filters.sort)
        return [Section(view, view_title(view), [r["id"] for r in values], 1, total=len(values))]

    def _similar_sections(self, filters: Filters) -> list[Section]:
        result = []
        for index, group in enumerate(self.groups):
            members = [self.by_id[i] for i in group if i in self.by_id and self.passes(self.by_id[i], filters)]
            if not members:
                continue
            representative = self.by_id[group[0]]
            section = self._group_section(
                "group:" + ",".join(sorted(group)), f"相似组 {index + 1:02d}", index, members,
                representative, filters.sort, len(group),
            )
            section.note = self.group_note(index)
            section.members = [i for i in group if i in self.by_id]
            result.append(section)
        return result

    def _subject_sections(self, view: str, filters: Filters) -> list[Section]:
        parts = view.split(":", 2)
        primaries = SUBJECTS if view == "subjects" else (parts[1],)
        buckets: dict[tuple[str, str], list[dict]] = {}
        for record in self.records:
            subject = effective_subject(record)
            buckets.setdefault((subject["primary"], subject["action"]), []).append(record)
        result: list[Section] = []
        for primary in primaries:
            if primary == "人物":
                actions = [parts[2]] if len(parts) == 3 else self.person_actions()
            else:
                actions = [""]
            visible_primary = [
                r for (p, _), values in buckets.items() if p == primary for r in values if self.passes(r, filters)
            ]
            if view == "subjects" and visible_primary and primary != "人物":
                result.append(Section(f"subject:{primary}", primary, level=0, total=len(visible_primary)))
            for action in actions:
                bucket = buckets.get((primary, action), [])
                visible = self._sorted([r for r in bucket if self.passes(r, filters)], filters.sort)
                if not visible:
                    continue
                key = f"subject:{primary}:{action}"
                prefix = ""
                if primary == "人物" and len(parts) < 3:
                    label = action or UNSET_ACTION
                    result.append(Section(key, label if view != "subjects" else f"人物 · {label}", level=0,
                                          total=len(visible)))
                    prefix = label + " · "
                bucket_ids = {r["id"] for r in bucket}
                position = {r["id"]: index for index, r in enumerate(visible)}
                grouped: set[str] = set()
                # Only groups that contain bucket members matter; visiting them via membership keeps
                # this linear in the bucket size instead of bucket × groups.
                candidates = sorted({self._group_of[i] for i in bucket_ids if i in self._group_of})
                for index in candidates:
                    group = self.groups[index]
                    members = bucket_ids.intersection(group) - grouped
                    if len(members) < 2:
                        continue
                    grouped.update(members)
                    shown = sorted((self.by_id[i] for i in members if i in position), key=lambda r: position[r["id"]])
                    if not shown:
                        continue
                    representative = self.by_id[next(i for i in group if i in members)]
                    section = self._group_section(
                        f"{key}:members:" + ",".join(sorted(members)), f"{prefix}相似组 {index + 1:02d}",
                        index, shown, representative, filters.sort, len(members),
                    )
                    section.note = self.group_note(index)
                    section.members = [i for i in group if i in members]
                    result.append(section)
                others = [r for r in visible if r["id"] not in grouped]
                if others:
                    result.append(Section(f"{key}:others", f"{prefix}其他照片", [r["id"] for r in others], 1,
                                          total=len(others)))
        return result
