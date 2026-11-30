#!/usr/bin/env python3
"""Canonical Schema v2 validator for all AIGP Homemade Quiz JSON banks."""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

VALID_TYPES = {"multiple_choice_single_answer", "multi_select", "ordering"}
VALID_DOMAINS = {"Domain I", "Domain II", "Domain III", "Domain IV", "General"}
VALID_COMPS = {
    "I.A", "I.B", "I.C",
    "II.A", "II.B", "II.C", "II.D",
    "III.A", "III.B", "III.C",
    "IV.A", "IV.B", "IV.C",
}

GLUED_WORD_RE = re.compile(
    r"\b(?!almost\b|utmost\b|foremost\b|topmost\b|innermost\b|outermost\b)[a-z]{2,}(?:most|least|best|NOT|ALL|first|primary|methodsto)\b"
    r"|\b(?:most|least|best|is|are|be|the)(?:effective|likely|NOT|ALL|most)\b"
)

MOCK_EXPECTED_DOMAINS = {
    "Domain I": 20,
    "Domain II": 24,
    "Domain III": 28,
    "Domain IV": 28,
}


def validate_bank(path: Path, is_2026_mock: bool = False, is_2024_official: bool = False) -> list[str]:
    errors: list[str] = []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"{path.name}: invalid JSON ({exc})"]

    if not isinstance(data, dict):
        return [f"{path.name}: root must be JSON object (Schema v2)"]

    if data.get("schema_version") != 2:
        errors.append(f"{path.name}: schema_version must be 2, got {data.get('schema_version')!r}")
    if not isinstance(data.get("bank_name"), str) or not data["bank_name"].strip():
        errors.append(f"{path.name}: missing bank_name")
    if not isinstance(data.get("bok_version"), str) or not data["bok_version"].strip():
        errors.append(f"{path.name}: missing bok_version")

    scenarios = data.get("scenarios")
    if not isinstance(scenarios, dict):
        errors.append(f"{path.name}: scenarios must be dict")
        scenarios = {}
    else:
        for sid, sobj in scenarios.items():
            if not isinstance(sobj, dict) or not sobj.get("title") or not sobj.get("body"):
                errors.append(f"{path.name}: scenario {sid!r} missing title or body")

    questions = data.get("questions")
    if not isinstance(questions, list) or not questions:
        errors.append(f"{path.name}: questions must be non-empty list")
        return errors

    seen_ids: set[str] = set()
    domain_counts: Counter[str] = Counter()
    scenario_counts: Counter[str] = Counter()
    type_counts: Counter[str] = Counter()

    for idx, q in enumerate(questions):
        qid = q.get("id")
        if not isinstance(qid, str) or not qid.strip():
            errors.append(f"{path.name}[{idx}]: missing id")
        elif qid in seen_ids:
            errors.append(f"{path.name}[{idx}]: duplicate id {qid!r}")
        else:
            seen_ids.add(qid)

        qtype = q.get("question_type")
        if qtype not in VALID_TYPES:
            errors.append(f"{path.name} {qid}: invalid question_type {qtype!r}")
            continue
        type_counts[qtype] += 1

        sid = q.get("scenario_id")
        if sid is not None:
            if sid not in scenarios:
                errors.append(f"{path.name} {qid}: scenario_id {sid!r} not in scenarios")
            else:
                scenario_counts[sid] += 1

        opts = q.get("options")
        if not isinstance(opts, list) or len(opts) < 3 or len(set(opts)) != len(opts):
            errors.append(f"{path.name} {qid}: options must be >=3 unique strings")
            continue

        ans = q.get("correct_answer")
        sc = q.get("select_count")

        if qtype == "multiple_choice_single_answer":
            if sc != 1:
                errors.append(f"{path.name} {qid}: single_answer select_count must be 1, got {sc!r}")
            if not isinstance(ans, str) or ans not in opts:
                errors.append(f"{path.name} {qid}: correct_answer not in options")
        elif qtype == "multi_select":
            if not isinstance(ans, list) or len(ans) < 2 or len(set(ans)) != len(ans):
                errors.append(f"{path.name} {qid}: multi_select correct_answer must be >=2 unique options")
            elif not set(ans).issubset(set(opts)):
                errors.append(f"{path.name} {qid}: multi_select correct_answer contains item not in options")
            if sc is not None and sc != len(ans):
                errors.append(f"{path.name} {qid}: multi_select select_count={sc} != len(correct_answer)={len(ans)}")
        elif qtype == "ordering":
            if sc is not None:
                errors.append(f"{path.name} {qid}: ordering select_count must be null")
            if not isinstance(ans, list) or len(ans) != len(opts) or set(ans) != set(opts):
                errors.append(f"{path.name} {qid}: ordering correct_answer must be exact permutation of options")
            elif opts == ans:
                errors.append(f"{path.name} {qid}: ordering options are already in correct_answer sequence")

        dom = q.get("bok_domain")
        if dom not in VALID_DOMAINS:
            errors.append(f"{path.name} {qid}: invalid bok_domain {dom!r}")
        else:
            domain_counts[dom] += 1

        comp = q.get("bok_competency")
        if comp is not None and comp not in VALID_COMPS:
            errors.append(f"{path.name} {qid}: invalid bok_competency {comp!r}")

        # Typography / glued-word check
        for field in [q.get("question", "")] + list(opts):
            m = GLUED_WORD_RE.search(field)
            if m:
                errors.append(f"{path.name} {qid}: glued-word artifact {m.group(0)!r} in {field[:80]!r}")

    if is_2026_mock:
        if len(questions) != 100:
            errors.append(f"{path.name}: expected 100 questions, got {len(questions)}")
        if dict(domain_counts) != MOCK_EXPECTED_DOMAINS:
            errors.append(f"{path.name}: domain counts {dict(domain_counts)} != {MOCK_EXPECTED_DOMAINS}")
        if len(scenarios) != 9:
            errors.append(f"{path.name}: expected 9 scenarios, got {len(scenarios)}")
        for sid in scenarios:
            if scenario_counts[sid] < 2:
                errors.append(f"{path.name}: scenario {sid} has only {scenario_counts[sid]} questions (need >=2)")
        if type_counts["multi_select"] < 6:
            errors.append(f"{path.name}: expected >=6 multi_select, got {type_counts['multi_select']}")
        if type_counts["ordering"] < 3:
            errors.append(f"{path.name}: expected >=3 ordering, got {type_counts['ordering']}")
        single_qs = [q for q in questions if q.get("question_type") == "multiple_choice_single_answer"]
        if single_qs:
            pos_counts = Counter(q["options"].index(q["correct_answer"]) for q in single_qs)
            max_share = max(pos_counts.values()) / len(single_qs)
            if max_share > 0.35:
                errors.append(f"{path.name}: single-choice key position skew too high ({dict(pos_counts)})")
        for q in questions:
            if q.get("question_type") == "multi_select" and "(Select " not in q.get("question", ""):
                errors.append(f"{path.name} {q.get('id')}: multi_select stem missing '(Select ...)' guidance")

    if is_2024_official:
        if len(questions) != 100:
            errors.append(f"{path.name}: expected 100 questions, got {len(questions)}")
        if len(scenarios) != 9:
            errors.append(f"{path.name}: expected 9 scenarios, got {len(scenarios)}")
        linked = sum(scenario_counts.values())
        if linked != 25:
            errors.append(f"{path.name}: expected 25 scenario-linked questions, got {linked}")

    return errors


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    targets = [
        ("question_bank_2026_mock_1.json", True, False),
        ("question_bank_2026_mock_2.json", True, False),
        ("question_bank_2026_mock_3.json", True, False),
        ("question_bank_2024.json", False, True),
        ("question_bank_straits_interactive.json", False, False),
        ("question_bank_online_sourced.json", False, False),
    ]

    all_errors: list[str] = []
    mock_stems: dict[str, str] = {}

    for fname, is_mock, is_2024 in targets:
        p = root / fname
        if not p.exists():
            print(f"[SKIP] {fname} (not created yet)")
            continue
        errs = validate_bank(p, is_2026_mock=is_mock, is_2024_official=is_2024)
        if errs:
            all_errors.extend(errs)
            print(f"[FAIL] {fname}: {len(errs)} error(s)")
        else:
            data = json.loads(p.read_text(encoding="utf-8"))
            print(f"[PASS] {fname}: {len(data['questions'])} qns, {len(data['scenarios'])} scenarios")
            if is_mock:
                for q in data["questions"]:
                    norm = re.sub(r"\s+", " ", q["question"].strip().lower())
                    if norm in mock_stems:
                        all_errors.append(f"Duplicate stem between {mock_stems[norm]} and {fname}:{q['id']}")
                    else:
                        mock_stems[norm] = f"{fname}:{q['id']}"

    if all_errors:
        print("\nErrors:")
        for e in all_errors[:40]:
            print(" -", e)
        if len(all_errors) > 40:
            print(f" ... and {len(all_errors) - 40} more")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
