"""AIGP Practice & Exam Simulation App (Streamlit, Schema v2)."""

from __future__ import annotations

import json
import time
from typing import Any

import streamlit as st
import streamlit.components.v1 as components

from quiz_engine import (
    QUESTION_SETS,
    compute_domain_breakdown,
    filter_questions,
    get_scenario_progress,
    grade_answer,
    load_question_bank,
    shuffle_preserving_case_studies,
    strip_option_prefix,
)

EXAM_DURATION_SECONDS = 165 * 60  # 2.75 hours


def render_copyable_prompt(prompt_text: str, key_suffix: str = "main") -> None:
    """Render a one-click clipboard copy button via embedded HTML/JS."""
    prompt_json = json.dumps(prompt_text)
    copy_button_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <style>
            body {{
                margin: 0; padding: 0; background: transparent;
                font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            }}
            .container {{ display: flex; align-items: center; gap: 12px; padding: 4px 0; }}
            #copy-btn-{key_suffix} {{
                background-color: #ff4b4b; color: white; border: none;
                padding: 8px 16px; font-size: 0.9rem; font-weight: 600;
                border-radius: 6px; cursor: pointer; display: inline-flex;
                align-items: center; gap: 6px;
            }}
            #copy-btn-{key_suffix}:hover {{ opacity: 0.9; }}
            #copy-msg-{key_suffix} {{ font-size: 0.88rem; color: #28a745; font-weight: 500; display: none; }}
        </style>
    </head>
    <body>
        <div class="container">
            <button id="copy-btn-{key_suffix}" onclick="copyPrompt_{key_suffix}()">
                📋 Copy Prompt to Clipboard
            </button>
            <span id="copy-msg-{key_suffix}">✓ Copied!</span>
        </div>
        <script>
        function copyPrompt_{key_suffix}() {{
            const text = {prompt_json};
            if (navigator.clipboard && window.isSecureContext) {{
                navigator.clipboard.writeText(text).then(showSuccess).catch(fallbackCopy);
            }} else {{
                fallbackCopy();
            }}
            function fallbackCopy() {{
                const ta = document.createElement("textarea");
                ta.value = text;
                ta.style.position = "fixed";
                ta.style.left = "-999999px";
                document.body.appendChild(ta);
                ta.focus(); ta.select();
                try {{ document.execCommand('copy'); showSuccess(); }} catch (e) {{}}
                document.body.removeChild(ta);
            }}
            function showSuccess() {{
                const btn = document.getElementById("copy-btn-{key_suffix}");
                const msg = document.getElementById("copy-msg-{key_suffix}");
                btn.style.backgroundColor = "#28a745";
                btn.innerText = "✓ Copied!";
                msg.style.display = "inline";
                setTimeout(() => {{
                    btn.style.backgroundColor = "#ff4b4b";
                    btn.innerText = "📋 Copy Prompt to Clipboard";
                    msg.style.display = "none";
                }}, 2200);
            }}
        }}
        </script>
    </body>
    </html>
    """
    components.html(copy_button_html, height=48)


def build_ai_revision_prompt(
    q_data: dict[str, Any],
    user_ans: Any,
    scenario: dict[str, Any] | None = None,
) -> str:
    """Build a structured self-study prompt including Case Study passage if present."""
    correct_ans = q_data["correct_answer"]
    user_str = "\n- ".join(user_ans) if isinstance(user_ans, list) else str(user_ans)
    correct_str = "\n- ".join(correct_ans) if isinstance(correct_ans, list) else str(correct_ans)

    scenario_block = ""
    if scenario:
        scenario_block = f"\n- **Case Study ({scenario.get('title', 'Scenario')}):**\n{scenario.get('body', '')}\n"

    bok_tag = f"{q_data.get('bok_domain', 'General')}"
    if q_data.get("bok_competency"):
        bok_tag += f" ({q_data['bok_competency']})"

    return (
        "I am studying for the IAPP AIGP exam and answered a practice question incorrectly. "
        "Help me understand where my reasoning failed and explain the core concept in depth.\n\n"
        "### Context:\n"
        f"- Section / Module: {q_data.get('section', 'General')} | {q_data.get('module', 'General')}\n"
        f"- BoK Tag: {bok_tag}\n"
        f"{scenario_block}"
        f"- Question: {q_data['question']}\n"
        f"- My Selected Answer(s):\n- {user_str}\n"
        f"- Correct Answer(s):\n- {correct_str}\n"
        f"- Official Explanation: {q_data.get('explanation', 'None provided')}\n\n"
        "### What I need from you:\n"
        "1. Break down why my chosen option/sequence is incorrect or a trap.\n"
        "2. Explain why the correct answer aligns with AIGP governance/legal principles.\n"
        "3. Give a concise rule of thumb to avoid this mistake on exam day.\n"
        "4. Give me 2 new scenario-based follow-up questions to test my understanding."
    )


def reset_quiz_state(
    bank_name: str,
    domain: str = "All",
    module: str = "All",
    q_kind: str = "All",
    missed_only: bool = False,
    shuffle: bool = False,
) -> None:
    """Reset quiz session state cleanly for a new bank or filter configuration."""
    bank = load_question_bank(QUESTION_SETS[bank_name])
    st.session_state.selected_set = bank_name
    st.session_state.bank_data = bank
    st.session_state.question_bank = bank["questions"]
    st.session_state.scenarios = bank.get("scenarios", {})

    missed_ids = st.session_state.get("missed_ids", set()) if missed_only else None
    filtered = filter_questions(
        st.session_state.question_bank,
        domain=domain,
        module=module,
        q_kind=q_kind,
        missed_ids=missed_ids,
    )
    if shuffle and filtered:
        filtered = shuffle_preserving_case_studies(st.session_state.question_bank, filtered)

    st.session_state.order = filtered
    st.session_state.current_pos = 0
    st.session_state.attempts = {}
    st.session_state.draft_choices = {}
    st.session_state.flagged = set()
    st.session_state.review_index = None
    st.session_state.exam_finished = False
    st.session_state.exam_start_ts = time.time()


def render_option_feedback(q_data: dict[str, Any], user_ans: Any, is_correct: bool) -> None:
    """Render clear, color-coded per-option feedback for all 3 question types."""
    q_type = q_data.get("question_type", "multiple_choice_single_answer")
    correct_ans = q_data["correct_answer"]

    if q_type == "ordering":
        clean_correct = [strip_option_prefix(c) for c in correct_ans]
        col_left, col_right = st.columns(2)
        with col_left:
            st.markdown("##### Your Sequence")
            for i, opt in enumerate(user_ans or []):
                match = i < len(clean_correct) and opt.strip() == clean_correct[i]
                cls = "review-correct" if match else "review-incorrect"
                icon = "✅" if match else "❌"
                st.markdown(f"<div class='review-item {cls}'>{icon} <strong>{i+1}.</strong> {opt}</div>", unsafe_allow_html=True)
        with col_right:
            st.markdown("##### Correct Sequence")
            for i, opt in enumerate(clean_correct):
                st.markdown(f"<div class='review-item review-correct'>✅ <strong>{i+1}.</strong> {opt}</div>", unsafe_allow_html=True)
        return

    if q_type == "multi_select":
        user_set = set(user_ans or [])
        corr_set = set(correct_ans)
        for opt in q_data["options"]:
            if opt in corr_set and opt in user_set:
                st.markdown(f"<div class='review-item review-correct'>✅ <strong>{opt}</strong> <em>(Correctly Selected)</em></div>", unsafe_allow_html=True)
            elif opt in corr_set and opt not in user_set:
                st.markdown(f"<div class='review-item review-missed'>⚠️ <strong>{opt}</strong> <em>(Missed Correct Option)</em></div>", unsafe_allow_html=True)
            elif opt not in corr_set and opt in user_set:
                st.markdown(f"<div class='review-item review-incorrect'>❌ <strong>{opt}</strong> <em>(Incorrectly Selected)</em></div>", unsafe_allow_html=True)
            else:
                st.markdown(f"<div class='review-item review-neutral'>{opt}</div>", unsafe_allow_html=True)
        return

    for opt in q_data["options"]:
        if opt == correct_ans:
            st.markdown(f"<div class='review-item review-correct'>✅ <strong>{opt}</strong> <em>(Correct Answer)</em></div>", unsafe_allow_html=True)
        elif opt == user_ans and not is_correct:
            st.markdown(f"<div class='review-item review-incorrect'>❌ <strong>{opt}</strong> <em>(Your Choice)</em></div>", unsafe_allow_html=True)
        else:
            st.markdown(f"<div class='review-item review-neutral'>{opt}</div>", unsafe_allow_html=True)


def render_question_input(q_data: dict[str, Any], orig_idx: int, locked: bool, saved_choice: Any) -> Any:
    """Render native Streamlit input controls for single-choice, multi-select, and ordering."""
    q_type = q_data.get("question_type", "multiple_choice_single_answer")
    options = q_data["options"]

    if q_type == "multiple_choice_single_answer":
        default_idx = options.index(saved_choice) if saved_choice in options else None
        return st.radio(
            "Select one answer:",
            options,
            index=default_idx,
            key=f"q_radio_{orig_idx}",
            label_visibility="collapsed",
            disabled=locked,
        )

    if q_type == "multi_select":
        sc = q_data.get("select_count")
        badge = f"Select exactly **{sc}** options" if sc else "Select **ALL** that apply"
        st.info(f"☑️ **Multi-Select:** {badge}")

        initial = set(saved_choice) if isinstance(saved_choice, list) else set()
        selected: list[str] = []
        for i, opt in enumerate(options):
            checked = st.checkbox(
                opt,
                value=(opt in initial),
                key=f"q_chk_{orig_idx}_{i}",
                disabled=locked,
            )
            if checked:
                selected.append(opt)

        if not locked:
            target_txt = f" / {sc}" if sc else ""
            st.caption(f"Selected: **{len(selected)}{target_txt}**")
        return selected

    # Ordering: native Move Up / Move Down buttons (no 3rd-party component)
    order_key = f"q_order_list_{orig_idx}"
    if order_key not in st.session_state:
        st.session_state[order_key] = list(saved_choice) if isinstance(saved_choice, list) else list(options)

    current_items: list[str] = st.session_state[order_key]
    st.info("🔢 **Ordering:** Arrange the steps from **1 (First)** to **Last** using ▲ / ▼.")

    if not locked:
        for i, item in enumerate(current_items):
            c_num, c_txt, c_up, c_dn = st.columns([0.55, 6.5, 0.85, 0.85], vertical_alignment="center")
            c_num.markdown(f"**{i + 1}.**")
            c_txt.markdown(item)
            if c_up.button("▲", key=f"up_{orig_idx}_{i}", disabled=(i == 0), use_container_width=True):
                current_items[i - 1], current_items[i] = current_items[i], current_items[i - 1]
                st.rerun()
            if c_dn.button("▼", key=f"dn_{orig_idx}_{i}", disabled=(i == len(current_items) - 1), use_container_width=True):
                current_items[i + 1], current_items[i] = current_items[i], current_items[i + 1]
                st.rerun()

        if st.button("↺ Reset Order", key=f"reset_ord_{orig_idx}"):
            st.session_state[order_key] = list(options)
            st.rerun()

    return list(current_items)


# --- Page Config & CSS ---
st.set_page_config(page_title="AIGP Governance Quizzer", page_icon="📝", layout="wide")

st.markdown(
    """
    <style>
    .block-container {
        max-width: 1160px !important;
        padding-top: 1.5rem !important;
        padding-bottom: 3rem !important;
    }
    .scenario-card {
        background-color: rgba(100, 120, 150, 0.08);
        border-left: 4px solid #3b82f6;
        border-radius: 8px;
        padding: 16px 20px;
        max-height: 600px;
        overflow-y: auto;
        line-height: 1.6;
        font-size: 0.98rem;
    }
    .review-item {
        font-size: 1.02rem;
        line-height: 1.45;
        padding: 10px 14px;
        border-radius: 6px;
        margin-bottom: 8px;
    }
    .review-correct { background-color: rgba(40, 167, 69, 0.14); border-left: 4px solid #28a745; }
    .review-incorrect { background-color: rgba(220, 53, 69, 0.14); border-left: 4px solid #dc3545; }
    .review-missed { background-color: rgba(255, 193, 7, 0.18); border-left: 4px solid #e0a800; }
    .review-neutral { background-color: rgba(125, 125, 125, 0.06); border-left: 4px solid transparent; }
    </style>
    """,
    unsafe_allow_html=True,
)


# --- Session State Initialization ---
if "selected_set" not in st.session_state:
    st.session_state.missed_ids = set()
    st.session_state.quiz_mode = "Practice Mode"
    reset_quiz_state(list(QUESTION_SETS.keys())[0])


# --- Sidebar: Bank, Mode, Filters & Navigation ---
with st.sidebar:
    st.markdown("## 📝 AIGP Quizzer")
    st.link_button(
        "✈️ Open Offline iPad / Flight PWA",
        "https://liangleslie.github.io/quizzer/",
        use_container_width=True,
    )
    selected_set = st.selectbox(
        "Question Bank",
        list(QUESTION_SETS.keys()),
        index=list(QUESTION_SETS.keys()).index(st.session_state.selected_set),
    )

    mode = st.radio(
        "Mode",
        ["Practice Mode", "Exam Simulation (165 min)"],
        index=0 if st.session_state.quiz_mode == "Practice Mode" else 1,
    )
    if mode != st.session_state.quiz_mode:
        st.session_state.quiz_mode = mode
        reset_quiz_state(selected_set)
        st.rerun()

    if selected_set != st.session_state.selected_set:
        reset_quiz_state(selected_set)
        st.rerun()

    all_qns = st.session_state.question_bank
    avail_domains = ["All"] + sorted({q.get("bok_domain", "General") for q in all_qns})
    avail_modules = ["All"] + sorted({q.get("module", "General") for q in all_qns})

    with st.expander("🎯 Filters", expanded=False):
        f_dom = st.selectbox("BoK Domain", avail_domains, key="filter_domain")
        f_mod = st.selectbox("Module", avail_modules, key="filter_module")
        f_kind = st.selectbox(
            "Question Type",
            ["All", "Case Studies Only", "Standalone Only", "Multi-Select Only", "Ordering Only"],
            key="filter_kind",
        )
        f_missed = st.checkbox(
            f"Missed Only ({len(st.session_state.missed_ids)})",
            value=False,
            key="filter_missed",
        )
        if st.button("Apply Filters", use_container_width=True):
            reset_quiz_state(
                selected_set,
                domain=f_dom,
                module=f_mod,
                q_kind=f_kind,
                missed_only=f_missed,
            )
            st.rerun()

    col_shuf, col_rst = st.columns(2)
    if col_shuf.button("🔀 Shuffle", use_container_width=True, help="Shuffles standalone items and keeps Case Studies grouped"):
        st.session_state.order = shuffle_preserving_case_studies(all_qns, st.session_state.order)
        st.session_state.current_pos = 0
        st.session_state.attempts = {}
        st.session_state.draft_choices = {}
        st.session_state.flagged = set()
        st.session_state.review_index = None
        st.session_state.exam_finished = False
        st.rerun()
    if col_rst.button("🔄 Restart", use_container_width=True):
        reset_quiz_state(selected_set)
        st.rerun()

    st.divider()
    total_qns = len(st.session_state.order)
    if st.session_state.quiz_mode == "Practice Mode":
        attempted = len(st.session_state.attempts)
        correct = sum(1 for a in st.session_state.attempts.values() if a["is_correct"])
        pct = (correct / attempted * 100) if attempted else 0.0
        st.metric("Score", f"{correct} / {attempted}", f"{pct:.0f}% accuracy")
    else:
        elapsed = int(time.time() - st.session_state.exam_start_ts)
        rem = max(0, EXAM_DURATION_SECONDS - elapsed)
        mins, secs = divmod(rem, 60)
        hrs, mins = divmod(mins, 60)
        st.metric("Time Remaining", f"{hrs}:{mins:02d}:{secs:02d}")
        st.caption(f"Answered: {len(st.session_state.draft_choices)} / {total_qns} • Flagged: {len(st.session_state.flagged)}")
        if not st.session_state.exam_finished and total_qns > 0:
            if st.button("🏁 Finish & Grade Exam", type="primary", use_container_width=True):
                for idx in st.session_state.order:
                    choice = st.session_state.draft_choices.get(idx)
                    is_ok = grade_answer(all_qns[idx], choice) if choice is not None else False
                    st.session_state.attempts[idx] = {"user_choice": choice, "is_correct": is_ok}
                    if not is_ok:
                        st.session_state.missed_ids.add(all_qns[idx]["id"])
                st.session_state.exam_finished = True
                st.rerun()

    if total_qns > 0:
        jump_pos = st.selectbox(
            "Jump to Question",
            options=list(range(total_qns)),
            index=min(st.session_state.current_pos, total_qns - 1),
            format_func=lambda i: (
                f"Q{i + 1}"
                + (" 📌" if st.session_state.order[i] in st.session_state.flagged else "")
                + (
                    " ✅"
                    if st.session_state.order[i] in st.session_state.attempts
                    and st.session_state.attempts[st.session_state.order[i]]["is_correct"]
                    else " ❌"
                    if st.session_state.order[i] in st.session_state.attempts
                    else " •"
                    if st.session_state.order[i] in st.session_state.draft_choices
                    else ""
                )
            ),
        )
        if jump_pos != st.session_state.current_pos:
            st.session_state.current_pos = jump_pos
            st.session_state.review_index = None
            st.rerun()


# --- Main Body ---
bank_meta = st.session_state.bank_data
st.caption(f"**{bank_meta.get('bank_name', st.session_state.selected_set)}** • BoK {bank_meta.get('bok_version', 'v2.1')}")

if not st.session_state.order:
    st.warning("No questions match the current filter criteria. Reset or adjust filters in the sidebar.")
    st.stop()

is_exam_sim = st.session_state.quiz_mode != "Practice Mode"


# --- Exam Simulation Summary Screen ---
if is_exam_sim and st.session_state.exam_finished and st.session_state.review_index is None:
    st.header("🏁 Exam Simulation Results")
    total_q = len(st.session_state.order)
    correct_q = sum(1 for idx in st.session_state.order if st.session_state.attempts.get(idx, {}).get("is_correct"))
    pct = correct_q / total_q * 100.0
    scaled = int(round(100 + (correct_q / total_q) * 400))

    c1, c2, c3 = st.columns(3)
    c1.metric("Raw Score", f"{correct_q} / {total_q}", f"{pct:.1f}%")
    c2.metric("Estimated Scaled (100–500)", f"{scaled}", "Pass >= 300")
    c3.metric("Status", "PASS ✅" if scaled >= 300 else "FAIL ⚠️")

    st.subheader("Domain-by-Domain Breakdown")
    st.table(compute_domain_breakdown(all_qns, st.session_state.attempts, st.session_state.order))

    st.subheader("Review Any Question")
    cols = st.columns(5)
    for i, orig_idx in enumerate(st.session_state.order):
        att = st.session_state.attempts.get(orig_idx, {})
        icon = "✅" if att.get("is_correct") else "❌"
        if cols[i % 5].button(f"{icon} Q{i + 1}", key=f"exam_rev_{orig_idx}", use_container_width=True):
            st.session_state.review_index = orig_idx
            st.rerun()
    st.stop()


# --- Review Mode (from Exam Summary) ---
if st.session_state.review_index is not None:
    rev_idx = st.session_state.review_index
    q_data = all_qns[rev_idx]
    att = st.session_state.attempts.get(rev_idx, {"user_choice": None, "is_correct": False})
    scenario = st.session_state.scenarios.get(q_data.get("scenario_id")) if q_data.get("scenario_id") else None

    if st.button("⬅ Back to Exam Summary"):
        st.session_state.review_index = None
        st.rerun()

    st.caption(
        f"Review • {q_data.get('bok_domain', 'General')} ({q_data.get('bok_competency') or '-'}) • {q_data.get('module', 'General')}"
    )
    if scenario:
        st.markdown(
            f"<div class='scenario-card'><h4>📋 {scenario['title']}</h4>"
            + "".join(f"<p>{p}</p>" for p in scenario["body"].split("\n\n"))
            + "</div>",
            unsafe_allow_html=True,
        )
        st.write("")

    st.markdown(f"### {q_data['question']}")
    render_option_feedback(q_data, att["user_choice"], att["is_correct"])
    if q_data.get("explanation"):
        st.info(f"**Explanation:** {q_data['explanation']}")

    with st.expander("🤖 AI Revision Prompt"):
        prompt = build_ai_revision_prompt(q_data, att["user_choice"], scenario)
        render_copyable_prompt(prompt, key_suffix=f"rev_{rev_idx}")
        st.text_area("Prompt", value=prompt, height=200, disabled=True, label_visibility="collapsed")
    st.stop()


# --- Active Question View ---
pos = st.session_state.current_pos
total_qns = len(st.session_state.order)
orig_idx = st.session_state.order[pos]
q_data = all_qns[orig_idx]
scenario_id = q_data.get("scenario_id")
scenario = st.session_state.scenarios.get(scenario_id) if scenario_id else None
sc_prog = get_scenario_progress(all_qns, st.session_state.order, pos)

is_answered = (orig_idx in st.session_state.attempts) and not is_exam_sim
saved_choice = (
    st.session_state.attempts[orig_idx]["user_choice"]
    if orig_idx in st.session_state.attempts
    else st.session_state.draft_choices.get(orig_idx)
)

# Header bar
h_left, h_right = st.columns([3, 1], vertical_alignment="center")
comp_str = f" ({q_data['bok_competency']})" if q_data.get("bok_competency") else ""
case_badge = f" • 📋 Case Study Q{sc_prog[0]}/{sc_prog[1]}" if sc_prog else ""
h_left.markdown(
    f"**Question {pos + 1} of {total_qns}** &nbsp;|&nbsp; "
    f"`{q_data.get('bok_domain', 'General')}{comp_str}` &nbsp;|&nbsp; "
    f"`{q_data.get('module', 'General')}`{case_badge}"
)
if is_exam_sim:
    is_flagged = orig_idx in st.session_state.flagged
    if h_right.button("📌 Unflag" if is_flagged else "📌 Flag for Review", use_container_width=True):
        if is_flagged:
            st.session_state.flagged.discard(orig_idx)
        else:
            st.session_state.flagged.add(orig_idx)
        st.rerun()

st.progress((pos + 1) / total_qns)


def render_active_question_block() -> None:
    st.markdown(f"### {q_data['question']}")

    if not is_answered:
        choice = render_question_input(q_data, orig_idx, locked=False, saved_choice=saved_choice)
        if is_exam_sim:
            if choice is not None and choice != []:
                st.session_state.draft_choices[orig_idx] = choice
            else:
                st.session_state.draft_choices.pop(orig_idx, None)
    else:
        att = st.session_state.attempts[orig_idx]
        if att["is_correct"]:
            st.success("✅ **Correct!**")
        else:
            st.error("❌ **Incorrect.**")
        render_option_feedback(q_data, att["user_choice"], att["is_correct"])
        if q_data.get("explanation"):
            st.info(f"**Explanation:** {q_data['explanation']}")

        with st.expander("🤖 AI Revision Prompt", expanded=not att["is_correct"]):
            prompt = build_ai_revision_prompt(q_data, att["user_choice"], scenario)
            render_copyable_prompt(prompt, key_suffix=f"act_{orig_idx}")
            st.text_area("Prompt", value=prompt, height=180, disabled=True, label_visibility="collapsed")

    st.write("")
    nav_prev, nav_mid, nav_next = st.columns([1, 1.4, 1])
    if nav_prev.button("⬅ Previous", disabled=(pos == 0), use_container_width=True):
        st.session_state.current_pos -= 1
        st.rerun()

    if not is_exam_sim and not is_answered:
        if nav_mid.button("Submit Answer", type="primary", use_container_width=True):
            # Validate non-empty selection
            if q_data.get("question_type") == "multiple_choice_single_answer" and choice is None:
                st.warning("Please select an option before submitting.")
            elif q_data.get("question_type") == "multi_select" and not choice:
                st.warning("Please select at least one option before submitting.")
            else:
                is_ok = grade_answer(q_data, choice)
                st.session_state.attempts[orig_idx] = {"user_choice": choice, "is_correct": is_ok}
                if not is_ok:
                    st.session_state.missed_ids.add(q_data["id"])
                else:
                    st.session_state.missed_ids.discard(q_data["id"])
                st.rerun()

    if nav_next.button("Next ➡", disabled=(pos >= total_qns - 1), type=("primary" if is_answered or is_exam_sim else "secondary"), use_container_width=True):
        st.session_state.current_pos += 1
        st.rerun()


if scenario:
    left_col, right_col = st.columns([1.05, 1.15], gap="large")
    with left_col:
        st.markdown(
            f"<div class='scenario-card'><h4>📋 {scenario['title']}</h4>"
            + "".join(f"<p>{p}</p>" for p in scenario["body"].split("\n\n"))
            + "</div>",
            unsafe_allow_html=True,
        )
    with right_col:
        render_active_question_block()
else:
    render_active_question_block()
