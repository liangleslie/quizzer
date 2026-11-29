"""Convert Canonical Schema v2 (or legacy v1) question bank JSON to Markdown."""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path


def json_to_markdown(
    json_path: str = "question_bank_2026_mock_1.json",
    md_path: str = "question_bank.md",
) -> None:
    p = Path(json_path)
    if not p.exists():
        print(f"Error: {json_path} not found.")
        return

    raw = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and "questions" in raw:
        bank_name = raw.get("bank_name", p.stem)
        scenarios = raw.get("scenarios", {})
        questions = raw["questions"]
    else:
        bank_name = p.stem
        scenarios = {}
        questions = raw

    grouped = defaultdict(list)
    for q in questions:
        section = q.get("section", "General Assessment").strip()
        grouped[section].append(q)

    rendered_scenarios: set[str] = set()

    with open(md_path, "w", encoding="utf-8") as out:
        out.write(f"# {bank_name}\n\n")
        out.write(f"*Total Questions: {len(questions)} across {len(grouped)} sections.*\n\n---\n\n")

        for section_title, q_list in grouped.items():
            out.write(f"## {section_title}\n\n")

            for idx, q in enumerate(q_list, start=1):
                sid = q.get("scenario_id")
                if sid and sid in scenarios and sid not in rendered_scenarios:
                    rendered_scenarios.add(sid)
                    sc = scenarios[sid]
                    out.write(f"### 📋 {sc.get('title', sid)}\n\n{sc.get('body', '')}\n\n")

                q_num = q.get("question_number") or q.get("id") or f"Q{idx}"
                q_text = q.get("question", "").strip()
                options = q.get("options", [])
                correct_ans = q.get("correct_answer", "")
                explanation = q.get("explanation", "").strip()

                out.write(f"#### {q_num}: {q_text}\n\n**Options:**\n")
                correct_set = set(correct_ans) if isinstance(correct_ans, list) else {correct_ans}

                for opt in options:
                    opt_clean = opt.strip()
                    if opt_clean in correct_set:
                        out.write(f"- [x] **{opt_clean}** *(Correct)*\n")
                    else:
                        out.write(f"- [ ] {opt_clean}\n")

                ans_display = " -> ".join(correct_ans) if isinstance(correct_ans, list) else correct_ans
                out.write(f"\n**Answer:** {ans_display}\n\n")
                if explanation:
                    out.write(f"> **Explanation:** {explanation}\n\n")
                out.write("---\n\n")

    print(f"Successfully converted {len(questions)} questions to '{md_path}'!")


if __name__ == "__main__":
    src = sys.argv[1] if len(sys.argv) > 1 else "question_bank_2026_mock_1.json"
    dst = sys.argv[2] if len(sys.argv) > 2 else "question_bank.md"
    json_to_markdown(src, dst)
