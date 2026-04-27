// Quiplash × Neuro overlay client.
// Connects to /ws/overlay, renders state on every snapshot.
//
// Render strategy: full re-render only when `phase` changes. While a phase
// is running, server pushes a fresh snapshot every ~0.5s; we patch the
// volatile bits (timer, submission counter, vote tallies, winner, leaderboard)
// in place so the layout doesn't flash.

const PHASE_LABELS = {
  idle: "waiting",
  prompt: "writing prompt",
  collect: "answers open",
  shortlist: "shortlist",
  neuro_pick: "neuro picks",
  read: "reading",
  vote: "voting",
  results: "results",
};

const RING_LEN = 175.92;

const phasePill = document.getElementById("phase-pill");
const phaseLabel = phasePill.querySelector(".phase-label");
const stage = document.getElementById("main-stage");
const ringFg = document.getElementById("ring-fg");
const timerNum = document.getElementById("timer-num");
const ticker = document.getElementById("ticker");
const notice = document.getElementById("notice");

// View groups — phases inside the same group share markup, so transitions
// inside a group are class-toggle patches, not innerHTML swaps. `read` and
// `vote` both show the same picks grid (vote bars hidden during read).
const VIEW_GROUP = {
  idle: "idle",
  prompt: "prompt",
  collect: "collect",
  shortlist: "neuro_pick",
  neuro_pick: "neuro_pick",
  read: "picks",
  vote: "picks",
  results: "results",
};

let lastPhase = null;
let lastView = null;
let lastRoundId = null;
let liveDeadline = null; // performance.now() at which timer hits 0
let liveTotal = null;    // total seconds in this phase (for ring)
let lastState = null;
let isFirstRender = true; // fade-in only on initial page load

function ts() {
  return performance.now();
}

function fmtSec(s) {
  if (s == null || !isFinite(s)) return "—";
  if (s <= 0) return "0";
  if (s >= 100) return Math.round(s).toString();
  return s.toFixed(0);
}

function escapeHTML(s) {
  return String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function totalVotes(picks) {
  return picks.reduce((s, p) => s + (p.votes || 0), 0);
}

function refreshTimerSeed(phase, roundId, timeRemaining) {
  const phaseChanged = phase !== lastPhase || roundId !== lastRoundId;
  if (phaseChanged) {
    liveTotal = timeRemaining;
  } else if (timeRemaining > (liveTotal || 0)) {
    liveTotal = timeRemaining;
  }
  liveDeadline = ts() + timeRemaining * 1000;
}

function tickTimer() {
  if (liveDeadline == null) {
    timerNum.textContent = "—";
    ringFg.style.strokeDashoffset = RING_LEN;
    return;
  }
  const remainingMs = Math.max(0, liveDeadline - ts());
  const remaining = remainingMs / 1000;
  timerNum.textContent = fmtSec(remaining);
  if (liveTotal && liveTotal > 0) {
    const frac = Math.max(0, Math.min(1, remaining / liveTotal));
    ringFg.style.strokeDashoffset = RING_LEN * (1 - frac);
  } else {
    ringFg.style.strokeDashoffset = RING_LEN;
  }
}
setInterval(tickTimer, 1000 / 30);

function setPhase(phase) {
  phasePill.dataset.phase = phase;
  phaseLabel.textContent = PHASE_LABELS[phase] || phase;
}

// ---------- Phase markup (rendered once per phase enter) ----------------

function renderIdle() {
  return `<div class="connect-state"><p>Waiting for round…</p></div>`;
}

function renderPrompt(state) {
  return `
    <div class="prompt-card fade-enter">
      <div class="prompt-eyebrow">Neuro is writing the prompt</div>
      <div class="prompt-text" id="dyn-prompt">…</div>
    </div>`;
}

function renderCollect(state) {
  return `
    <div class="prompt-card fade-enter">
      <div class="prompt-eyebrow">Quiplash · Round ${state.round_id ?? "?"}</div>
      <div class="prompt-text" id="dyn-prompt">${escapeHTML(state.prompt)}</div>
      <div class="prompt-meta">
        Answer in chat with <code>!q your answer</code> ·
        <span class="sub-count" id="dyn-subcount">${state.submission_count} submissions</span>
      </div>
    </div>`;
}

function renderNeuroPick(state) {
  return `
    <div class="prompt-card fade-enter">
      <div class="prompt-eyebrow">Neuro is choosing</div>
      <div class="prompt-text" id="dyn-prompt">${escapeHTML(state.prompt)}</div>
      <div class="prompt-meta" id="dyn-notice">${escapeHTML(state.notice || "")}</div>
    </div>`;
}

function renderPicks(state) {
  const picks = state.picks || [];
  const showBars = state.phase === "vote";
  const total = totalVotes(picks);
  const cards = picks
    .map((p) => {
      const pct = total > 0 ? (100 * (p.votes || 0)) / total : 0;
      return `
        <div class="pick" data-sid="${p.submission_id}">
          <div class="pick-num-row">
            <span class="pick-num">${p.index}</span>
            <span class="pick-author">${escapeHTML(p.user)}</span>
          </div>
          <div class="pick-text">${escapeHTML(p.text)}</div>
          <div class="pick-bar">
            <div class="pick-bar-track">
              <div class="pick-bar-fill" data-fill="${p.submission_id}" style="width:${showBars ? pct : 0}%"></div>
            </div>
            <div class="pick-meta">
              <span class="pick-votes" data-votes="${p.submission_id}">${p.votes || 0}</span>
              <span>${p.votes === 1 ? "vote" : "votes"}</span>
            </div>
          </div>
        </div>`;
    })
    .join("");
  const eyebrow =
    state.phase === "read"
      ? `Round ${state.round_id ?? ""} · Neuro is reading…`
      : `Round ${state.round_id ?? ""} · Vote with <code>!v 1–${picks.length}</code>`;
  return `
    <div class="prompt-card fade-enter" style="margin-bottom:1.25rem">
      <div class="prompt-eyebrow" id="dyn-eyebrow">${eyebrow}</div>
      <div class="prompt-text" id="dyn-prompt" style="font-size:clamp(1.4rem,2.4vw,2.4rem)">${escapeHTML(state.prompt)}</div>
    </div>
    <div class="picks-grid stagger" id="dyn-picks-grid" data-phase="${state.phase}">${cards}</div>`;
}

function renderResults(state) {
  const picks = state.picks || [];
  const total = totalVotes(picks);
  const winner = state.winner;
  const lb = state.leaderboard || [];
  const lbRows = lb
    .slice(0, 10)
    .map(
      (r, i) =>
        `<div class="lb-row">
          <span class="lb-rank">${i + 1}</span>
          <span class="lb-name">${escapeHTML(r.display_name)}</span>
          <span class="lb-elo">${r.elo}</span>
        </div>`,
    )
    .join("");

  const winnerHTML = winner
    ? `
      <div class="winner-card fade-enter">
        <div class="winner-eyebrow">Round winner</div>
        <div class="winner-text">${escapeHTML(winner.text)}</div>
        <div class="winner-meta">
          <span class="winner-author">${escapeHTML(winner.user)}</span>
          ${
            state.deltas && state.deltas[winner.user]
              ? `<span class="winner-delta">+${state.deltas[winner.user]} ELO</span>`
              : ""
          }
          <span style="margin-left:auto;color:var(--ink-faint)">${winner.votes}/${total} votes</span>
        </div>
      </div>`
    : `
      <div class="winner-card fade-enter" style="border-color:var(--rule);background:var(--bg)">
        <div class="winner-eyebrow">No winner</div>
        <div class="winner-text">No votes were cast this round.</div>
      </div>`;

  return `
    <div class="results-wrap">
      ${winnerHTML}
      <div class="leaderboard fade-enter" id="dyn-leaderboard">
        <h3>Top Quipsters</h3>
        ${lbRows || '<div class="lb-row"><span class="lb-name">no entries yet</span></div>'}
      </div>
    </div>`;
}

function renderForPhase(state) {
  let html;
  switch (state.phase) {
    case "prompt":     html = renderPrompt(state); break;
    case "collect":    html = renderCollect(state); break;
    case "shortlist":
    case "neuro_pick": html = renderNeuroPick(state); break;
    case "read":
    case "vote":       html = renderPicks(state); break;
    case "results":    html = renderResults(state); break;
    case "idle":
    default:           html = renderIdle(); break;
  }
  // Only allow the initial page load to fade in. After that, phase swaps
  // appear instantly so the eye isn't yanked around mid-show.
  if (!isFirstRender) {
    html = html
      .replaceAll(" fade-enter", "")
      .replaceAll(" stagger", "");
  }
  return html;
}

// ---------- In-place patching (no reflow flash) -------------------------

function patchInPlace(state) {
  // Prompt text (in case the server updates it mid-phase).
  const promptEl = document.getElementById("dyn-prompt");
  if (promptEl && state.prompt && promptEl.textContent !== state.prompt) {
    promptEl.textContent = state.prompt;
  }

  // Notice (sub-banner during NEURO_PICK / SHORTLIST).
  const noticeEl = document.getElementById("dyn-notice");
  if (noticeEl) noticeEl.textContent = state.notice || "";

  // Submission count chip.
  const sub = document.getElementById("dyn-subcount");
  if (sub) {
    const target = `${state.submission_count} submissions`;
    if (sub.textContent !== target) {
      sub.textContent = target;
      sub.classList.remove("bump");
      // Force reflow so the animation can re-fire next time.
      void sub.offsetWidth;
      sub.classList.add("bump");
    }
  }

  // Vote tallies + bars.
  if (state.picks && state.picks.length) {
    const total = totalVotes(state.picks);
    for (const p of state.picks) {
      const v = document.querySelector(`[data-votes="${p.submission_id}"]`);
      if (v) v.textContent = p.votes || 0;
      const f = document.querySelector(`[data-fill="${p.submission_id}"]`);
      if (f) {
        // Only show fill bars during vote/results — keep at 0 during read.
        const pct =
          (state.phase === "vote" || state.phase === "results") && total > 0
            ? (100 * (p.votes || 0)) / total
            : 0;
        f.style.width = `${pct}%`;
      }
    }
    // Eyebrow flips between "Neuro is reading…" and "Vote with !v …" without
    // re-rendering the grid.
    const eyebrow = document.getElementById("dyn-eyebrow");
    if (eyebrow) {
      eyebrow.innerHTML =
        state.phase === "read"
          ? `Round ${state.round_id ?? ""} · Neuro is reading…`
          : `Round ${state.round_id ?? ""} · Vote with <code>!v 1–${state.picks.length}</code>`;
    }
    const grid = document.getElementById("dyn-picks-grid");
    if (grid) grid.dataset.phase = state.phase;
  }

  // Leaderboard (results phase only).
  if (state.phase === "results" && state.leaderboard && state.leaderboard.length) {
    const lb = document.getElementById("dyn-leaderboard");
    if (lb) {
      const rows = state.leaderboard
        .slice(0, 10)
        .map(
          (r, i) =>
            `<div class="lb-row">
              <span class="lb-rank">${i + 1}</span>
              <span class="lb-name">${escapeHTML(r.display_name)}</span>
              <span class="lb-elo">${r.elo}</span>
            </div>`,
        )
        .join("");
      const newHTML = `<h3>Top Quipsters</h3>${rows}`;
      if (lb.innerHTML !== newHTML) lb.innerHTML = newHTML;
    }
  }
}

// ---------- Master render -----------------------------------------------

function render(state) {
  setPhase(state.phase);
  notice.textContent = state.notice || "";

  if (state.phase !== "idle" && state.time_remaining != null) {
    refreshTimerSeed(state.phase, state.round_id, state.time_remaining);
  } else {
    liveDeadline = null;
    liveTotal = null;
  }

  const view = VIEW_GROUP[state.phase] || state.phase;
  const viewChanged = view !== lastView || state.round_id !== lastRoundId;
  if (viewChanged) {
    stage.innerHTML = renderForPhase(state);
    isFirstRender = false;
  } else {
    patchInPlace(state);
  }
  lastPhase = state.phase;
  lastView = view;
  lastRoundId = state.round_id;

  // Leaderboard ticker (whenever data is present).
  if (state.leaderboard && state.leaderboard.length > 0) {
    const top = state.leaderboard
      .slice(0, 6)
      .map((r, i) => `${i + 1}. ${escapeHTML(r.display_name)} ${r.elo}`)
      .join("  ·  ");
    if (ticker.textContent !== `🏆 ${top}`) {
      ticker.textContent = `🏆 ${top}`;
    }
  }

  lastState = state;
}

// --- WebSocket lifecycle -------------------------------------------------

let ws = null;
let reconnectDelay = 500;

function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws/overlay`);

  ws.addEventListener("open", () => {
    reconnectDelay = 500;
    notice.textContent = "";
  });

  ws.addEventListener("message", (e) => {
    try {
      const state = JSON.parse(e.data);
      render(state);
    } catch (err) {
      console.error("bad WS payload", err);
    }
  });

  ws.addEventListener("close", () => {
    notice.textContent = "Reconnecting…";
    setTimeout(connect, reconnectDelay);
    reconnectDelay = Math.min(reconnectDelay * 1.5, 5000);
  });

  ws.addEventListener("error", () => {
    try {
      ws.close();
    } catch {}
  });
}

connect();
