"""Pure-Python quiz engine for AIGP Homemade Quiz (no Streamlit dependency)."""

from __future__ import annotations

import json
import random
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

APP_DIR = Path(__file__).resolve().parent

QUESTION_SETS: dict[str, str] = {
    "AIGP 2026 Mock Exam 1 (BoK v2.1)": "question_bank_2026_mock_1.json",
    "AIGP 2026 Mock Exam 2 (BoK v2.1)": "question_bank_2026_mock_2.json",
    "AIGP 2026 Mock Exam 3 (BoK v2.1)": "question_bank_2026_mock_3.json",
    "AIGP 2024 Official Practice Exam": "question_bank_2024.json",
    "Straits Interactive": "question_bank_straits_interactive.json",
    "Online Sourced": "question_bank_online_sourced.json",
}

_PREFIX_RE = re.compile(r"^[A-Z][\.\-\)]\s*")


def strip_option_prefix(text: str) -> str:
    """Remove legacy 'A. ' / 'B) ' prefixes for backward-compatible ordering comparison."""
    return _PREFIX_RE.sub("", text).strip()


def load_question_bank(filename_or_path: str | Path) -> dict[str, Any]:
    """Load Schema v2 bank (with graceful v1 raw-list fallback) relative to APP_DIR."""
    p = Path(filename_or_path)
    if not p.is_absolute():
        p = APP_DIR / p
    if not p.exists():
        return {"schema_version": 2, "bank_name": p.stem, "bok_version": "", "scenarios": {}, "questions": []}

    raw = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and "questions" in raw:
        raw.setdefault("scenarios", {})
        for idx, q in enumerate(raw["questions"]):
            q.setdefault("id", f"Q-{idx + 1}")
            q.setdefault("scenario_id", None)
            q.setdefault("bok_domain", "General")
            q.setdefault("bok_competency", None)
            q.setdefault("module", "General")
            if "select_count" not in q:
                q["select_count"] = 1 if q.get("question_type") == "multiple_choice_single_answer" else None
        return raw

    # Graceful v1 list fallback
    questions = []
    if isinstance(raw, list):
        for idx, q in enumerate(raw):
            item = dict(q)
            item.setdefault("id", f"V1-{idx + 1}")
            item.setdefault("scenario_id", None)
            item.setdefault("bok_domain", "General")
            item.setdefault("bok_competency", None)
            item.setdefault("module", "General")
            item.setdefault(
                "select_count",
                1 if item.get("question_type", "multiple_choice_single_answer") == "multiple_choice_single_answer" else None,
            )
            questions.append(item)

    return {
        "schema_version": 1,
        "bank_name": p.stem,
        "bok_version": "legacy",
        "scenarios": {},
        "questions": questions,
    }


def build_atomic_units(questions: list[dict[str, Any]], indices: list[int] | None = None) -> list[list[int]]:
    """Group scenario siblings into ordered atomic units; standalone questions are 1-item units."""
    target = indices if indices is not None else list(range(len(questions)))
    units: list[list[int]] = []
    scenario_pos: dict[str, int] = {}

    for idx in target:
        sid = questions[idx].get("scenario_id")
        if sid is None:
            units.append([idx])
        elif sid in scenario_pos:
            units[scenario_pos[sid]].append(idx)
        else:
            scenario_pos[sid] = len(units)
            units.append([idx])
    return units


def shuffle_preserving_case_studies(
    questions: list[dict[str, Any]],
    indices: list[int] | None = None,
    seed: int | None = None,
) -> list[int]:
    """Shuffle atomic units so multi-question Case Studies stay together in sequence."""
    units = build_atomic_units(questions, indices)
    rng = random.Random(seed)
    rng.shuffle(units)
    return [idx for unit in units for idx in unit]


def filter_questions(
    questions: list[dict[str, Any]],
    domain: str = "All",
    module: str = "All",
    q_kind: str = "All",
    missed_ids: set[str] | None = None,
) -> list[int]:
    """Return ordered question indices matching filters, keeping scenario groups intact."""
    matched: list[int] = []
    for idx, q in enumerate(questions):
        if domain != "All" and q.get("bok_domain") != domain:
            continue
        if module != "All" and q.get("module") != module:
            continue
        if q_kind == "Case Studies Only" and not q.get("scenario_id"):
            continue
        if q_kind == "Standalone Only" and q.get("scenario_id") is not None:
            continue
        if q_kind == "Multi-Select Only" and q.get("question_type") != "multi_select":
            continue
        if q_kind == "Ordering Only" and q.get("question_type") != "ordering":
            continue
        if missed_ids is not None and q.get("id") not in missed_ids:
            continue
        matched.append(idx)

    # Flatten atomic units so scenario siblings remain adjacent
    return [idx for unit in build_atomic_units(questions, matched) for idx in unit]


def grade_answer(q: dict[str, Any], user_choice: Any) -> bool:
    """Grade single-choice, multi-select, or ordering response."""
    q_type = q.get("question_type", "multiple_choice_single_answer")
    correct = q["correct_answer"]

    if q_type == "multi_select":
        if not isinstance(user_choice, list) or not user_choice:
            return False
        return set(user_choice) == set(correct)

    if q_type == "ordering":
        if not isinstance(user_choice, list) or len(user_choice) != len(correct):
            return False
        if list(user_choice) == list(correct):
            return True
        # Legacy v1 fallback if correct_answer had 'A. ' prefixes
        return [s.strip() for s in user_choice] == [strip_option_prefix(c) for c in correct]

    return user_choice == correct


def get_scenario_progress(
    questions: list[dict[str, Any]],
    active_order: list[int],
    pos: int,
) -> tuple[int, int] | None:
    """Return (current_subquestion_1based, total_in_scenario) for the active position, or None."""
    if pos < 0 or pos >= len(active_order):
        return None
    orig_idx = active_order[pos]
    sid = questions[orig_idx].get("scenario_id")
    if not sid:
        return None
    siblings = [i for i in active_order if questions[i].get("scenario_id") == sid]
    return (siblings.index(orig_idx) + 1, len(siblings))


def compute_domain_breakdown(
    questions: list[dict[str, Any]],
    attempts: dict[int, dict[str, Any]],
    order: list[int] | None = None,
) -> list[dict[str, Any]]:
    """Summarize attempted & correct counts per BoK Domain."""
    target_indices = order if order is not None else list(range(len(questions)))
    stats: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "attempted": 0, "correct": 0})

    for idx in target_indices:
        dom = questions[idx].get("bok_domain") or "General"
        stats[dom]["total"] += 1
        if idx in attempts:
            stats[dom]["attempted"] += 1
            if attempts[idx].get("is_correct"):
                stats[dom]["correct"] += 1

    rows = []
    for dom in sorted(stats.keys()):
        s = stats[dom]
        acc = (s["correct"] / s["attempted"] * 100.0) if s["attempted"] > 0 else 0.0
        rows.append({
            "Domain": dom,
            "Total": s["total"],
            "Attempted": s["attempted"],
            "Correct": s["correct"],
            "Accuracy": f"{acc:.0f}%",
        })
    return rows
