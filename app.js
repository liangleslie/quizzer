/* AIGP Governance Quizzer — Client-Side Offline-First Engine & UI */

(() => {
  "use strict";

  const QUESTION_SETS = [
    { name: "AIGP 2026 Mock Exam 1 (BoK v2.1)", file: "./question_bank_2026_mock_1.json" },
    { name: "AIGP 2026 Mock Exam 2 (BoK v2.1)", file: "./question_bank_2026_mock_2.json" },
    { name: "AIGP 2026 Mock Exam 3 (BoK v2.1)", file: "./question_bank_2026_mock_3.json" },
    { name: "AIGP 2024 Official Practice Exam", file: "./question_bank_2024.json" },
    { name: "Straits Interactive", file: "./question_bank_straits_interactive.json" },
    { name: "Online Sourced", file: "./question_bank_online_sourced.json" }
  ];

  const LS_BANKS_KEY = "aigp_offline_banks_v1";
  const LS_STATE_KEY = "aigp_quiz_state_v1";
  const CACHE_NAME = "aigp-quizzer-v1";
  const EXAM_DURATION_MS = 165 * 60 * 1000;

  const state = {
    selectedBank: QUESTION_SETS[0].name,
    bankData: null,
    mode: "practice", // "practice" | "exam"
    order: [],
    currentPos: 0,
    attempts: {},       // { [origIdx]: { userChoice, isCorrect } }
    draftChoices: {},   // { [origIdx]: choice }
    orderingDrafts: {}, // { [origIdx]: string[] }
    flagged: new Set(),
    missedIds: new Set(),
    examFinished: false,
    examStartTs: Date.now(),
    reviewIndex: null,
    filters: { domain: "All", module: "All", kind: "All", missedOnly: false }
  };

  let timerHandle = null;

  // --- Utilities ---
  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function stripOptionPrefix(text) {
    return String(text ?? "").replace(/^[A-Z][\.\-\)]\s*/, "").trim();
  }

  function readLocalBanks() {
    try {
      const raw = localStorage.getItem(LS_BANKS_KEY);
      return raw ? JSON.parse(raw) : {};
    } catch {
      return {};
    }
  }

  function writeLocalBanks(map) {
    try {
      localStorage.setItem(LS_BANKS_KEY, JSON.stringify(map));
      return true;
    } catch {
      return false;
    }
  }

  function saveProgress() {
    try {
      const payload = {
        selectedBank: state.selectedBank,
        mode: state.mode,
        order: state.order,
        currentPos: state.currentPos,
        attempts: state.attempts,
        draftChoices: state.draftChoices,
        flagged: Array.from(state.flagged),
        missedIds: Array.from(state.missedIds),
        examFinished: state.examFinished,
        examStartTs: state.examStartTs,
        filters: state.filters
      };
      localStorage.setItem(LS_STATE_KEY, JSON.stringify(payload));
    } catch {
      // Ignore quota errors
    }
  }

  function loadProgress() {
    try {
      const raw = localStorage.getItem(LS_STATE_KEY);
      if (!raw) return false;
      const saved = JSON.parse(raw);
      if (saved.selectedBank && QUESTION_SETS.some((s) => s.name === saved.selectedBank)) {
        state.selectedBank = saved.selectedBank;
      }
      if (saved.mode === "practice" || saved.mode === "exam") state.mode = saved.mode;
      if (Array.isArray(saved.order)) state.order = saved.order;
      if (typeof saved.currentPos === "number") state.currentPos = saved.currentPos;
      if (saved.attempts && typeof saved.attempts === "object") state.attempts = saved.attempts;
      if (saved.draftChoices && typeof saved.draftChoices === "object") state.draftChoices = saved.draftChoices;
      if (Array.isArray(saved.flagged)) state.flagged = new Set(saved.flagged);
      if (Array.isArray(saved.missedIds)) state.missedIds = new Set(saved.missedIds);
      state.examFinished = Boolean(saved.examFinished);
      if (typeof saved.examStartTs === "number") state.examStartTs = saved.examStartTs;
      if (saved.filters) state.filters = { ...state.filters, ...saved.filters };
      return true;
    } catch {
      return false;
    }
  }

  // --- Bank Loading (Network -> Cache API -> localStorage fallback) ---
  async function fetchBankJson(file) {
    const localMap = readLocalBanks();
    try {
      const res = await fetch(file);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      localMap[file] = data;
      writeLocalBanks(localMap);
      return data;
    } catch (err) {
      if (localMap[file]) return localMap[file];
      throw err;
    }
  }

  // --- Engine Logic (mirrors quiz_engine.py) ---
  function buildAtomicUnits(questions, indices) {
    const target = indices ?? questions.map((_, i) => i);
    const units = [];
    const scenarioPos = new Map();
    for (const idx of target) {
      const sid = questions[idx].scenario_id;
      if (!sid) {
        units.push([idx]);
      } else if (scenarioPos.has(sid)) {
        units[scenarioPos.get(sid)].push(idx);
      } else {
        scenarioPos.set(sid, units.length);
        units.push([idx]);
      }
    }
    return units;
  }

  function shufflePreservingCaseStudies(questions, indices) {
    const units = buildAtomicUnits(questions, indices);
    for (let i = units.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [units[i], units[j]] = [units[j], units[i]];
    }
    return units.flat();
  }

  function filterQuestions(questions, filters) {
    const matched = [];
    questions.forEach((q, idx) => {
      if (filters.domain !== "All" && (q.bok_domain || "General") !== filters.domain) return;
      if (filters.module !== "All" && (q.module || "General") !== filters.module) return;
      if (filters.kind === "Case Studies Only" && !q.scenario_id) return;
      if (filters.kind === "Standalone Only" && q.scenario_id != null) return;
      if (filters.kind === "Multi-Select Only" && q.question_type !== "multi_select") return;
      if (filters.kind === "Ordering Only" && q.question_type !== "ordering") return;
      if (filters.missedOnly && !state.missedIds.has(q.id)) return;
      matched.push(idx);
    });
    return buildAtomicUnits(questions, matched).flat();
  }

  function gradeAnswer(q, userChoice) {
    const qType = q.question_type || "multiple_choice_single_answer";
    const correct = q.correct_answer;

    if (qType === "multi_select") {
      if (!Array.isArray(userChoice) || userChoice.length === 0) return false;
      const uSet = new Set(userChoice);
      const cSet = new Set(correct);
      if (uSet.size !== cSet.size) return false;
      for (const item of cSet) if (!uSet.has(item)) return false;
      return true;
    }

    if (qType === "ordering") {
      if (!Array.isArray(userChoice) || userChoice.length !== correct.length) return false;
      if (userChoice.every((v, i) => v === correct[i])) return true;
      return userChoice.every((v, i) => v.trim() === stripOptionPrefix(correct[i]));
    }

    return userChoice === correct;
  }

  function getScenarioProgress(questions, activeOrder, pos) {
    if (pos < 0 || pos >= activeOrder.length) return null;
    const origIdx = activeOrder[pos];
    const sid = questions[origIdx].scenario_id;
    if (!sid) return null;
    const siblings = activeOrder.filter((i) => questions[i].scenario_id === sid);
    return [siblings.indexOf(origIdx) + 1, siblings.length];
  }

  function computeDomainBreakdown(questions, attempts, order) {
    const stats = {};
    for (const idx of order) {
      const dom = questions[idx].bok_domain || "General";
      if (!stats[dom]) stats[dom] = { total: 0, attempted: 0, correct: 0 };
      stats[dom].total += 1;
      if (attempts[idx]) {
        stats[dom].attempted += 1;
        if (attempts[idx].is_correct) stats[dom].correct += 1;
      }
    }
    return Object.keys(stats).sort().map((dom) => {
      const s = stats[dom];
      const acc = s.attempted > 0 ? Math.round((s.correct / s.attempted) * 100) : 0;
      return { domain: dom, total: s.total, attempted: s.attempted, correct: s.correct, accuracy: `${acc}%` };
    });
  }

  function buildAiPrompt(qData, userChoice, scenario) {
    const corr = qData.correct_answer;
    const userStr = Array.isArray(userChoice) ? userChoice.join("\n- ") : String(userChoice ?? "(No answer)");
    const corrStr = Array.isArray(corr) ? corr.join("\n- ") : String(corr);
    const scenarioBlock = scenario
      ? `\n- Case Study (${scenario.title}):\n${scenario.body}\n`
      : "";
    const bokTag = `${qData.bok_domain || "General"}${qData.bok_competency ? ` (${qData.bok_competency})` : ""}`;
    return (
      "I am studying for the IAPP AIGP exam and answered a practice question incorrectly. " +
      "Help me understand where my reasoning failed and explain the core concept in depth.\n\n" +
      "### Context:\n" +
      `- Section / Module: ${qData.section || "General"} | ${qData.module || "General"}\n` +
      `- BoK Tag: ${bokTag}\n` +
      scenarioBlock +
      `- Question: ${qData.question}\n` +
      `- My Selected Answer(s):\n- ${userStr}\n` +
      `- Correct Answer(s):\n- ${corrStr}\n` +
      `- Official Explanation: ${qData.explanation || "None provided"}\n\n` +
      "### What I need from you:\n" +
      "1. Break down why my chosen option/sequence is incorrect or a trap.\n" +
      "2. Explain why the correct answer aligns with AIGP governance/legal principles.\n" +
      "3. Give a concise rule of thumb to avoid this mistake on exam day.\n" +
      "4. Give me 2 new scenario-based follow-up questions to test my understanding."
    );
  }

  // --- Offline Status & Preloading ---
  function updateNetworkBadge() {
    const el = document.getElementById("networkBadge");
    if (navigator.onLine) {
      el.textContent = "🟢 Online";
      el.className = "badge badge-ok";
    } else {
      el.textContent = "✈️ Offline (Flight Mode)";
      el.className = "badge badge-warn";
    }
  }

  async function refreshOfflineStatus() {
    const badge = document.getElementById("offlineReadyBadge");
    const localMap = readLocalBanks();
    let cachedBanks = 0;

    if ("caches" in window) {
      try {
        const cache = await caches.open(CACHE_NAME);
        for (const s of QUESTION_SETS) {
          const m = await cache.match(s.file, { ignoreSearch: true });
          if (m || localMap[s.file]) cachedBanks += 1;
        }
      } catch {
        cachedBanks = QUESTION_SETS.filter((s) => Boolean(localMap[s.file])).length;
      }
    } else {
      cachedBanks = QUESTION_SETS.filter((s) => Boolean(localMap[s.file])).length;
    }

    if (cachedBanks === QUESTION_SETS.length) {
      let totalQs = 0;
      for (const s of QUESTION_SETS) {
        totalQs += localMap[s.file]?.questions?.length || 0;
      }
      badge.textContent = totalQs > 0
        ? `✅ Offline Ready: ${cachedBanks}/${QUESTION_SETS.length} banks (${totalQs} Qs)`
        : `✅ Offline Ready: ${cachedBanks}/${QUESTION_SETS.length} banks`;
      badge.className = "badge badge-ok";
    } else {
      badge.textContent = `⚠️ Cached: ${cachedBanks}/${QUESTION_SETS.length} banks`;
      badge.className = "badge badge-warn";
    }
  }

  async function preloadAllForOffline() {
    const btn = document.getElementById("preloadBtn");
    btn.disabled = true;
    btn.textContent = "⏳ Downloading 6 banks…";

    try {
      const localMap = readLocalBanks();
      for (const s of QUESTION_SETS) {
        const res = await fetch(s.file, { cache: "reload" });
        if (!res.ok) throw new Error(`${s.name}: HTTP ${res.status}`);
        localMap[s.file] = await res.json();
      }
      writeLocalBanks(localMap);

      if ("serviceWorker" in navigator) {
        const reg = await navigator.serviceWorker.ready;
        if (reg && reg.active) {
          await new Promise((resolve) => {
            const mc = new MessageChannel();
            const timeout = setTimeout(resolve, 10000);
            mc.port1.onmessage = () => {
              clearTimeout(timeout);
              resolve();
            };
            reg.active.postMessage({ type: "PRELOAD_ALL" }, [mc.port2]);
          });
        }
      }
      await refreshOfflineStatus();
      btn.textContent = "✅ Saved to Device";
      setTimeout(() => {
        btn.textContent = "✈️ Download for Offline";
        btn.disabled = false;
      }, 2000);
    } catch (err) {
      alert(`Offline download failed: ${err.message}`);
      btn.textContent = "✈️ Download for Offline";
      btn.disabled = false;
    }
  }

  // --- Rendering ---
  function populateSelectors() {
    const bankSel = document.getElementById("bankSelect");
    bankSel.innerHTML = QUESTION_SETS.map(
      (s) => `<option value="${escapeHtml(s.name)}" ${s.name === state.selectedBank ? "selected" : ""}>${escapeHtml(s.name)}</option>`
    ).join("");

    document.getElementById("modeSelect").value = state.mode;

    const qns = state.bankData?.questions || [];
    const domains = ["All", ...Array.from(new Set(qns.map((q) => q.bok_domain || "General"))).sort()];
    const modules = ["All", ...Array.from(new Set(qns.map((q) => q.module || "General"))).sort()];

    const domSel = document.getElementById("filterDomain");
    domSel.innerHTML = domains.map((d) => `<option value="${escapeHtml(d)}">${escapeHtml(d)}</option>`).join("");
    domSel.value = domains.includes(state.filters.domain) ? state.filters.domain : "All";

    const modSel = document.getElementById("filterModule");
    modSel.innerHTML = modules.map((m) => `<option value="${escapeHtml(m)}">${escapeHtml(m)}</option>`).join("");
    modSel.value = modules.includes(state.filters.module) ? state.filters.module : "All";

    document.getElementById("filterKind").value = state.filters.kind;
    document.getElementById("filterMissed").checked = state.filters.missedOnly;
    document.getElementById("missedCountLabel").textContent = `Missed Only (${state.missedIds.size})`;
  }

  function updateStatusStrip() {
    const pill = document.getElementById("scoreOrTimer");
    const finishBtn = document.getElementById("finishExamBtn");
    const total = state.order.length;

    if (state.mode === "practice") {
      finishBtn.classList.add("hidden");
      const attempted = Object.keys(state.attempts).length;
      const correct = Object.values(state.attempts).filter((a) => a.is_correct).length;
      const pct = attempted > 0 ? Math.round((correct / attempted) * 100) : 0;
      pill.textContent = `Score: ${correct} / ${attempted} (${pct}%)`;
    } else {
      if (!state.examFinished && total > 0) finishBtn.classList.remove("hidden");
      else finishBtn.classList.add("hidden");
      const remMs = Math.max(0, EXAM_DURATION_MS - (Date.now() - state.examStartTs));
      const totalSec = Math.floor(remMs / 1000);
      const hrs = Math.floor(totalSec / 3600);
      const mins = Math.floor((totalSec % 3600) / 60);
      const secs = totalSec % 60;
      const pad = (n) => String(n).padStart(2, "0");
      const ansCount = Object.keys(state.draftChoices).length;
      pill.textContent = `⏱ ${hrs}:${pad(mins)}:${pad(secs)} • Answered: ${ansCount}/${total} • Flagged: ${state.flagged.size}`;
    }

    const jumpSel = document.getElementById("jumpSelect");
    jumpSel.innerHTML = state.order.map((origIdx, i) => {
      const flag = state.flagged.has(origIdx) ? " 📌" : "";
      const att = state.attempts[origIdx];
      const mark = att ? (att.is_correct ? " ✅" : " ❌") : (state.draftChoices[origIdx] != null ? " •" : "");
      return `<option value="${i}" ${i === state.currentPos ? "selected" : ""}>Q${i + 1}${flag}${mark}</option>`;
    }).join("");
  }

  function renderFeedbackHtml(qData, userChoice, isCorrect) {
    const qType = qData.question_type || "multiple_choice_single_answer";
    const corr = qData.correct_answer;

    if (qType === "ordering") {
      const cleanCorr = corr.map(stripOptionPrefix);
      const userList = Array.isArray(userChoice) ? userChoice : [];
      const left = userList.map((opt, i) => {
        const ok = i < cleanCorr.length && opt.trim() === cleanCorr[i];
        return `<div class="review-item ${ok ? "review-correct" : "review-incorrect"}">${ok ? "✅" : "❌"} <strong>${i + 1}.</strong> ${escapeHtml(opt)}</div>`;
      }).join("");
      const right = cleanCorr.map((opt, i) =>
        `<div class="review-item review-correct">✅ <strong>${i + 1}.</strong> ${escapeHtml(opt)}</div>`
      ).join("");
      return `<div class="split-grid has-scenario"><div><h4>Your Sequence</h4>${left}</div><div><h4>Correct Sequence</h4>${right}</div></div>`;
    }

    if (qType === "multi_select") {
      const uSet = new Set(Array.isArray(userChoice) ? userChoice : []);
      const cSet = new Set(corr);
      return qData.options.map((opt) => {
        if (cSet.has(opt) && uSet.has(opt)) {
          return `<div class="review-item review-correct">✅ <strong>${escapeHtml(opt)}</strong> <em>(Correctly Selected)</em></div>`;
        }
        if (cSet.has(opt) && !uSet.has(opt)) {
          return `<div class="review-item review-missed">⚠️ <strong>${escapeHtml(opt)}</strong> <em>(Missed Correct Option)</em></div>`;
        }
        if (!cSet.has(opt) && uSet.has(opt)) {
          return `<div class="review-item review-incorrect">❌ <strong>${escapeHtml(opt)}</strong> <em>(Incorrectly Selected)</em></div>`;
        }
        return `<div class="review-item review-neutral">${escapeHtml(opt)}</div>`;
      }).join("");
    }

    return qData.options.map((opt) => {
      if (opt === corr) {
        return `<div class="review-item review-correct">✅ <strong>${escapeHtml(opt)}</strong> <em>(Correct Answer)</em></div>`;
      }
      if (opt === userChoice && !isCorrect) {
        return `<div class="review-item review-incorrect">❌ <strong>${escapeHtml(opt)}</strong> <em>(Your Choice)</em></div>`;
      }
      return `<div class="review-item review-neutral">${escapeHtml(opt)}</div>`;
    }).join("");
  }

  function renderScenarioCard(scenario) {
    const paras = String(scenario.body || "").split(/\n\s*\n/).map((p) => `<p>${escapeHtml(p)}</p>`).join("");
    return `<aside class="scenario-card" tabindex="0" aria-label="Case Study Passage"><h2>📋 ${escapeHtml(scenario.title)}</h2>${paras}</aside>`;
  }

  function renderPromptSection(qData, userChoice, scenario, openByDefault) {
    const prompt = buildAiPrompt(qData, userChoice, scenario);
    return `
      <details class="inline-details" style="margin-top:0.85rem;" ${openByDefault ? "open" : ""}>
        <summary>🤖 AI Revision Prompt</summary>
        <div style="margin-top:0.5rem;">
          <button type="button" class="btn btn-primary copy-prompt-btn">📋 Copy Prompt</button>
          <span class="copy-status subtle" style="margin-left:0.5rem;"></span>
          <textarea class="prompt-preview" readonly>${escapeHtml(prompt)}</textarea>
        </div>
      </details>
    `;
  }

  function bindPromptCopy(container) {
    const btn = container.querySelector(".copy-prompt-btn");
    const ta = container.querySelector(".prompt-preview");
    const status = container.querySelector(".copy-status");
    if (!btn || !ta) return;
    btn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(ta.value);
        status.textContent = "✓ Copied!";
      } catch {
        ta.select();
        document.execCommand("copy");
        status.textContent = "✓ Copied!";
      }
      setTimeout(() => { status.textContent = ""; }, 2000);
    });
  }

  function renderMain() {
    updateStatusStrip();
    const container = document.getElementById("mainContent");
    const qns = state.bankData?.questions || [];
    const scenarios = state.bankData?.scenarios || {};

    document.getElementById("bankMetaLine").textContent =
      `${state.bankData?.bank_name || state.selectedBank} • BoK ${state.bankData?.bok_version || "2.1.0"}`;

    if (state.order.length === 0) {
      container.innerHTML = `<div class="card"><p>No questions match your current filters. Reset filters to continue.</p></div>`;
      return;
    }

    // Exam Simulation Results
    if (state.mode === "exam" && state.examFinished && state.reviewIndex === null) {
      const totalQ = state.order.length;
      const correctQ = state.order.filter((idx) => state.attempts[idx]?.is_correct).length;
      const pct = ((correctQ / totalQ) * 100).toFixed(1);
      const scaled = Math.round(100 + (correctQ / totalQ) * 400);
      const breakdown = computeDomainBreakdown(qns, state.attempts, state.order);

      container.innerHTML = `
        <div class="card">
          <h2>🏁 Exam Simulation Results</h2>
          <div class="summary-metrics">
            <div class="summary-box"><div class="label">Raw Score</div><div class="val">${correctQ} / ${totalQ} (${pct}%)</div></div>
            <div class="summary-box"><div class="label">Estimated Scaled (100–500)</div><div class="val">${scaled}</div></div>
            <div class="summary-box"><div class="label">Status (Pass &ge; 300)</div><div class="val">${scaled >= 300 ? "PASS ✅" : "FAIL ⚠️"}</div></div>
          </div>
          <h3>Domain-by-Domain Breakdown</h3>
          <div class="table-scroll">
            <table>
              <thead><tr><th>Domain</th><th>Total</th><th>Attempted</th><th>Correct</th><th>Accuracy</th></tr></thead>
              <tbody>${breakdown.map((r) => `<tr><td>${escapeHtml(r.domain)}</td><td>${r.total}</td><td>${r.attempted}</td><td>${r.correct}</td><td>${r.accuracy}</td></tr>`).join("")}</tbody>
            </table>
          </div>
          <h3>Review Any Question</h3>
          <div class="review-grid">
            ${state.order.map((origIdx, i) => {
              const ok = state.attempts[origIdx]?.is_correct;
              return `<button type="button" class="btn exam-rev-btn" data-orig="${origIdx}">${ok ? "✅" : "❌"} Q${i + 1}</button>`;
            }).join("")}
          </div>
        </div>
      `;
      container.querySelectorAll(".exam-rev-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          state.reviewIndex = Number(btn.dataset.orig);
          renderMain();
        });
      });
      return;
    }

    // Exam Review Single Question
    if (state.mode === "exam" && state.reviewIndex !== null) {
      const revIdx = state.reviewIndex;
      const qData = qns[revIdx];
      const att = state.attempts[revIdx] || { user_choice: null, is_correct: false };
      const scenario = qData.scenario_id ? scenarios[qData.scenario_id] : null;
      const comp = qData.bok_competency ? ` (${qData.bok_competency})` : "";

      container.innerHTML = `
        <div style="margin-bottom:0.75rem;"><button id="backSummaryBtn" type="button" class="btn">⬅ Back to Exam Summary</button></div>
        <div class="split-grid ${scenario ? "has-scenario" : ""}">
          ${scenario ? renderScenarioCard(scenario) : ""}
          <div class="card">
            <div class="q-meta"><span>Review • ${escapeHtml(qData.bok_domain || "General")}${escapeHtml(comp)} • ${escapeHtml(qData.module || "General")}</span></div>
            <div class="q-stem">${escapeHtml(qData.question)}</div>
            ${renderFeedbackHtml(qData, att.user_choice, att.is_correct)}
            ${qData.explanation ? `<div class="explanation-box"><strong>Explanation:</strong> ${escapeHtml(qData.explanation)}</div>` : ""}
            ${renderPromptSection(qData, att.user_choice, scenario, false)}
          </div>
        </div>
      `;
      document.getElementById("backSummaryBtn").addEventListener("click", () => {
        state.reviewIndex = null;
        renderMain();
      });
      bindPromptCopy(container);
      return;
    }

    // Active Question
    const pos = Math.min(state.currentPos, state.order.length - 1);
    state.currentPos = pos;
    const origIdx = state.order[pos];
    const qData = qns[origIdx];
    const scenario = qData.scenario_id ? scenarios[qData.scenario_id] : null;
    const scProg = getScenarioProgress(qns, state.order, pos);
    const isExam = state.mode === "exam";
    const isAnswered = !isExam && Boolean(state.attempts[origIdx]);
    const savedChoice = state.attempts[origIdx]?.user_choice ?? state.draftChoices[origIdx] ?? null;
    const comp = qData.bok_competency ? ` (${qData.bok_competency})` : "";
    const caseBadge = scProg ? ` • 📋 Case Study Q${scProg[0]}/${scProg[1]}` : "";
    const pctDone = ((pos + 1) / state.order.length) * 100;

    let bodyHtml = "";
    if (!isAnswered) {
      const qType = qData.question_type || "multiple_choice_single_answer";
      if (qType === "multiple_choice_single_answer") {
        bodyHtml = `<div class="options-list">${qData.options.map((opt, i) => `
          <label class="option-label">
            <input type="radio" name="activeRadio" value="${i}" ${savedChoice === opt ? "checked" : ""}>
            <span>${escapeHtml(opt)}</span>
          </label>
        `).join("")}</div>`;
      } else if (qType === "multi_select") {
        const sc = qData.select_count;
        const selSet = new Set(Array.isArray(savedChoice) ? savedChoice : []);
        const badgeTxt = sc ? `Select exactly <strong>${sc}</strong> options` : "Select <strong>ALL</strong> that apply";
        bodyHtml = `
          <div class="info-banner">☑️ <strong>Multi-Select:</strong> ${badgeTxt}</div>
          <div class="options-list">${qData.options.map((opt, i) => `
            <label class="option-label">
              <input type="checkbox" class="activeCheck" value="${i}" ${selSet.has(opt) ? "checked" : ""}>
              <span>${escapeHtml(opt)}</span>
            </label>
          `).join("")}</div>
          <p id="multiCounter" class="subtle" style="margin-top:0.5rem;">Selected: <strong>${selSet.size}${sc ? ` / ${sc}` : ""}</strong></p>
        `;
      } else {
        if (!state.orderingDrafts[origIdx]) {
          state.orderingDrafts[origIdx] = Array.isArray(savedChoice) ? [...savedChoice] : [...qData.options];
        }
        const items = state.orderingDrafts[origIdx];
        bodyHtml = `
          <div class="info-banner">🔢 <strong>Ordering:</strong> Arrange steps from <strong>1 (First)</strong> to <strong>Last</strong> using ▲ / ▼.</div>
          <div class="options-list">${items.map((item, i) => `
            <div class="order-row">
              <strong>${i + 1}.</strong>
              <span>${escapeHtml(item)}</span>
              <button type="button" class="btn ord-up" data-idx="${i}" ${i === 0 ? "disabled" : ""} aria-label="Move item ${i + 1} up">▲</button>
              <button type="button" class="btn ord-dn" data-idx="${i}" ${i === items.length - 1 ? "disabled" : ""} aria-label="Move item ${i + 1} down">▼</button>
            </div>
          `).join("")}</div>
          <div style="margin-top:0.5rem;"><button type="button" id="resetOrderBtn" class="btn">↺ Reset Order</button></div>
        `;
      }
    } else {
      const att = state.attempts[origIdx];
      bodyHtml = `
        <div class="info-banner" style="border-left-color:${att.is_correct ? "#28a745" : "#dc3545"};">
          ${att.is_correct ? "✅ <strong>Correct!</strong>" : "❌ <strong>Incorrect.</strong>"}
        </div>
        ${renderFeedbackHtml(qData, att.user_choice, att.is_correct)}
        ${qData.explanation ? `<div class="explanation-box"><strong>Explanation:</strong> ${escapeHtml(qData.explanation)}</div>` : ""}
        ${renderPromptSection(qData, att.user_choice, scenario, !att.is_correct)}
      `;
    }

    container.innerHTML = `
      <div class="split-grid ${scenario ? "has-scenario" : ""}">
        ${scenario ? renderScenarioCard(scenario) : ""}
        <article class="card">
          <div class="q-meta">
            <span><strong>Question ${pos + 1} of ${state.order.length}</strong> | <code>${escapeHtml(qData.bok_domain || "General")}${escapeHtml(comp)}</code> | <code>${escapeHtml(qData.module || "General")}</code>${escapeHtml(caseBadge)}</span>
            ${isExam ? `<button type="button" id="flagBtn" class="btn">${state.flagged.has(origIdx) ? "📌 Unflag" : "📌 Flag"}</button>` : ""}
          </div>
          <div class="progress-track"><div class="progress-fill" style="width:${pctDone}%"></div></div>
          <div class="q-stem">${escapeHtml(qData.question)}</div>
          ${bodyHtml}
          <div class="nav-row">
            <button type="button" id="prevBtn" class="btn" ${pos === 0 ? "disabled" : ""}>⬅ Previous</button>
            ${!isExam && !isAnswered ? `<button type="button" id="submitBtn" class="btn btn-primary">Submit Answer</button>` : ""}
            <button type="button" id="nextBtn" class="btn ${isAnswered || isExam ? "btn-primary" : ""}" ${pos >= state.order.length - 1 ? "disabled" : ""}>Next ➡</button>
          </div>
        </article>
      </div>
    `;

    // Bind question input events
    const qType = qData.question_type || "multiple_choice_single_answer";
    if (!isAnswered) {
      if (qType === "multiple_choice_single_answer") {
        container.querySelectorAll('input[name="activeRadio"]').forEach((r) => {
          r.addEventListener("change", () => {
            if (isExam) {
              state.draftChoices[origIdx] = qData.options[Number(r.value)];
              saveProgress();
              updateStatusStrip();
            }
          });
        });
      } else if (qType === "multi_select") {
        const updateMulti = () => {
          const checked = Array.from(container.querySelectorAll(".activeCheck:checked")).map((c) => qData.options[Number(c.value)]);
          const sc = qData.select_count;
          const ctr = document.getElementById("multiCounter");
          if (ctr) ctr.innerHTML = `Selected: <strong>${checked.length}${sc ? ` / ${sc}` : ""}</strong>`;
          if (isExam) {
            if (checked.length > 0) state.draftChoices[origIdx] = checked;
            else delete state.draftChoices[origIdx];
            saveProgress();
            updateStatusStrip();
          }
        };
        container.querySelectorAll(".activeCheck").forEach((c) => c.addEventListener("change", updateMulti));
      } else {
        const items = state.orderingDrafts[origIdx];
        container.querySelectorAll(".ord-up").forEach((b) => {
          b.addEventListener("click", () => {
            const i = Number(b.dataset.idx);
            [items[i - 1], items[i]] = [items[i], items[i - 1]];
            if (isExam) state.draftChoices[origIdx] = [...items];
            saveProgress();
            renderMain();
          });
        });
        container.querySelectorAll(".ord-dn").forEach((b) => {
          b.addEventListener("click", () => {
            const i = Number(b.dataset.idx);
            [items[i + 1], items[i]] = [items[i], items[i + 1]];
            if (isExam) state.draftChoices[origIdx] = [...items];
            saveProgress();
            renderMain();
          });
        });
        const rst = document.getElementById("resetOrderBtn");
        if (rst) {
          rst.addEventListener("click", () => {
            state.orderingDrafts[origIdx] = [...qData.options];
            if (isExam) state.draftChoices[origIdx] = [...qData.options];
            saveProgress();
            renderMain();
          });
        }
      }
    } else {
      bindPromptCopy(container);
    }

    const flagBtn = document.getElementById("flagBtn");
    if (flagBtn) {
      flagBtn.addEventListener("click", () => {
        if (state.flagged.has(origIdx)) state.flagged.delete(origIdx);
        else state.flagged.add(origIdx);
        saveProgress();
        renderMain();
      });
    }

    document.getElementById("prevBtn").addEventListener("click", () => {
      if (state.currentPos > 0) {
        state.currentPos -= 1;
        saveProgress();
        renderMain();
      }
    });

    document.getElementById("nextBtn").addEventListener("click", () => {
      if (state.currentPos < state.order.length - 1) {
        state.currentPos += 1;
        saveProgress();
        renderMain();
      }
    });

    const submitBtn = document.getElementById("submitBtn");
    if (submitBtn) {
      submitBtn.addEventListener("click", () => {
        let choice = null;
        if (qType === "multiple_choice_single_answer") {
          const r = container.querySelector('input[name="activeRadio"]:checked');
          if (!r) { alert("Please select an option before submitting."); return; }
          choice = qData.options[Number(r.value)];
        } else if (qType === "multi_select") {
          choice = Array.from(container.querySelectorAll(".activeCheck:checked")).map((c) => qData.options[Number(c.value)]);
          if (choice.length === 0) { alert("Please select at least one option before submitting."); return; }
        } else {
          choice = [...state.orderingDrafts[origIdx]];
        }

        const isOk = gradeAnswer(qData, choice);
        state.attempts[origIdx] = { user_choice: choice, is_correct: isOk };
        if (isOk) state.missedIds.delete(qData.id);
        else state.missedIds.add(qData.id);

        document.getElementById("missedCountLabel").textContent = `Missed Only (${state.missedIds.size})`;
        saveProgress();
        renderMain();
      });
    }
  }

  // --- Bank Switching & Initialization ---
  async function switchBank(bankName, preserveSavedOrder = false) {
    const entry = QUESTION_SETS.find((s) => s.name === bankName) || QUESTION_SETS[0];
    state.selectedBank = entry.name;
    try {
      state.bankData = await fetchBankJson(entry.file);
    } catch (err) {
      document.getElementById("mainContent").innerHTML =
        `<div class="card"><p>Unable to load <strong>${escapeHtml(entry.name)}</strong> offline yet (${escapeHtml(err.message)}). Connect to Wi-Fi and tap <strong>✈️ Download for Offline</strong>.</p></div>`;
      return;
    }

    if (!preserveSavedOrder) {
      state.filters = { domain: "All", module: "All", kind: "All", missedOnly: false };
      state.order = state.bankData.questions.map((_, i) => i);
      state.currentPos = 0;
      state.attempts = {};
      state.draftChoices = {};
      state.orderingDrafts = {};
      state.flagged = new Set();
      state.examFinished = false;
      state.examStartTs = Date.now();
      state.reviewIndex = null;
    } else if (!Array.isArray(state.order) || state.order.length === 0) {
      state.order = filterQuestions(state.bankData.questions, state.filters);
    }

    populateSelectors();
    saveProgress();
    renderMain();
    refreshOfflineStatus();
  }

  function bindGlobalEvents() {
    document.getElementById("preloadBtn").addEventListener("click", preloadAllForOffline);

    document.getElementById("bankSelect").addEventListener("change", (e) => {
      switchBank(e.target.value, false);
    });

    document.getElementById("modeSelect").addEventListener("change", (e) => {
      state.mode = e.target.value;
      state.attempts = {};
      state.draftChoices = {};
      state.orderingDrafts = {};
      state.flagged = new Set();
      state.examFinished = false;
      state.examStartTs = Date.now();
      state.reviewIndex = null;
      state.currentPos = 0;
      saveProgress();
      renderMain();
    });

    document.getElementById("jumpSelect").addEventListener("change", (e) => {
      state.currentPos = Number(e.target.value);
      state.reviewIndex = null;
      saveProgress();
      renderMain();
    });

    document.getElementById("shuffleBtn").addEventListener("click", () => {
      const qns = state.bankData?.questions || [];
      state.order = shufflePreservingCaseStudies(qns, state.order);
      state.currentPos = 0;
      state.attempts = {};
      state.draftChoices = {};
      state.orderingDrafts = {};
      state.flagged = new Set();
      state.examFinished = false;
      state.reviewIndex = null;
      saveProgress();
      renderMain();
    });

    document.getElementById("restartBtn").addEventListener("click", () => {
      switchBank(state.selectedBank, false);
    });

    document.getElementById("applyFiltersBtn").addEventListener("click", () => {
      state.filters = {
        domain: document.getElementById("filterDomain").value,
        module: document.getElementById("filterModule").value,
        kind: document.getElementById("filterKind").value,
        missedOnly: document.getElementById("filterMissed").checked
      };
      state.order = filterQuestions(state.bankData.questions, state.filters);
      state.currentPos = 0;
      state.attempts = {};
      state.draftChoices = {};
      state.orderingDrafts = {};
      state.reviewIndex = null;
      saveProgress();
      renderMain();
    });

    document.getElementById("clearFiltersBtn").addEventListener("click", () => {
      state.filters = { domain: "All", module: "All", kind: "All", missedOnly: false };
      populateSelectors();
      state.order = state.bankData.questions.map((_, i) => i);
      state.currentPos = 0;
      state.attempts = {};
      state.draftChoices = {};
      state.orderingDrafts = {};
      state.reviewIndex = null;
      saveProgress();
      renderMain();
    });

    document.getElementById("finishExamBtn").addEventListener("click", () => {
      const qns = state.bankData.questions;
      for (const idx of state.order) {
        const choice = state.draftChoices[idx] ?? null;
        const isOk = choice !== null ? gradeAnswer(qns[idx], choice) : false;
        state.attempts[idx] = { user_choice: choice, is_correct: isOk };
        if (isOk) state.missedIds.delete(qns[idx].id);
        else state.missedIds.add(qns[idx].id);
      }
      state.examFinished = true;
      state.reviewIndex = null;
      saveProgress();
      renderMain();
    });

    window.addEventListener("online", updateNetworkBadge);
    window.addEventListener("offline", updateNetworkBadge);
  }

  async function init() {
    updateNetworkBadge();
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("./sw.js").catch((err) => {
        console.warn("SW registration failed:", err);
      });
    }

    const hadSaved = loadProgress();
    bindGlobalEvents();
    await switchBank(state.selectedBank, hadSaved);

    if (timerHandle) clearInterval(timerHandle);
    timerHandle = setInterval(() => {
      if (state.mode === "exam" && !state.examFinished) updateStatusStrip();
    }, 1000);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
