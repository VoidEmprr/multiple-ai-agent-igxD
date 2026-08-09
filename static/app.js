const CHARACTERS = {
  agent_0: {
    name: "AGENT 0 (STRATEGIST)", short: "AGENT 0", color: "#a855f7",
    idle: "https://api.dicebear.com/7.x/pixel-art/svg?seed=LeaderIdle&backgroundColor=3b0764",
    talking: "https://api.dicebear.com/7.x/pixel-art/svg?seed=LeaderAction&backgroundColor=a855f7&glasses=sunglasses",
  },
  agent_a: {
    name: "AGENT A (BUILDER)", short: "AGENT A", color: "#00ffcc",
    idle: "https://api.dicebear.com/7.x/pixel-art/svg?seed=ArchIdle&backgroundColor=064e3b",
    talking: "https://api.dicebear.com/7.x/pixel-art/svg?seed=ArchAction&backgroundColor=00ffcc&mouth=openSmile",
  },
  agent_b: {
    name: "AGENT B (CRITIC)", short: "AGENT B", color: "#ff0055",
    idle: "https://api.dicebear.com/7.x/pixel-art/svg?seed=CritIdle&backgroundColor=881337",
    talking: "https://api.dicebear.com/7.x/pixel-art/svg?seed=CritAction&backgroundColor=ff0055&eyes=variant04",
  },
  agent_c: {
    name: "AGENT C (JUDGE)", short: "AGENT C", color: "#ffcc00",
    idle: "https://api.dicebear.com/7.x/pixel-art/svg?seed=JudgeIdle&backgroundColor=78350f",
    talking: "https://api.dicebear.com/7.x/pixel-art/svg?seed=JudgeAction&backgroundColor=ffcc00&glasses=compact",
  },
};
const AGENT_ORDER = ["agent_0", "agent_a", "agent_b", "agent_c"];
const RANK_LABELS = ["I", "II", "III", "IV", "V"];

const state = {
  saveId: null,
  title: "Untitled",
  day: 1,
  trust: { agent_0: 0, agent_a: 0, agent_b: 0, agent_c: 0 },
  messages: [],
  model: "llama-3.3-70b-versatile",
  maxRetries: 2,
  soundOn: true,
  apiKeyOverride: "",
  busy: false,
  currentMode: "Debate", 
  scenes: [],
  currentSceneIdx: 0,
  isTyping: false,
  typingTimer: null
};

const el = (id) => document.getElementById(id);
const screenTitle = el("screen-title");
const screenGame = el("screen-game");
const savesList = el("saves-list");
const envHint = el("env-hint");
const dayBannerText = el("day-banner-text");
const gachaStage = el("gacha-stage");
const statusLine = el("status-line");
const dialogueArea = el("dialogue-area");
const chatForm = el("chat-form");
const chatInput = el("chat-input");
const btnSend = el("btn-send");

const settingsDrawer = el("settings-drawer");
const historyDrawer = el("history-drawer");
const drawerBackdrop = el("drawer-backdrop");
const historyList = el("history-list");

let audioCtx = null;
let lastBlipAt = 0;

function ensureAudio() {
  if (!audioCtx) {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (Ctx) audioCtx = new Ctx();
  }
  if (audioCtx && audioCtx.state === "suspended") audioCtx.resume();
}

function playBlip() {
  if (!state.soundOn || !audioCtx) return;
  const now = performance.now();
  if (now - lastBlipAt < 45) return;
  lastBlipAt = now;
  const osc = audioCtx.createOscillator();
  const gain = audioCtx.createGain();
  osc.type = "square";
  osc.frequency.value = 550 + Math.random() * 200;
  gain.gain.setValueAtTime(0.1, audioCtx.currentTime);
  gain.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + 0.04);
  osc.connect(gain).connect(audioCtx.destination);
  osc.start();
  osc.stop(audioCtx.currentTime + 0.04);
}

function toast(message, type = "info") {
  const t = document.createElement("div");
  t.className = `toast ${type}`;
  t.textContent = message;
  el("toast-stack").appendChild(t);
  setTimeout(() => t.remove(), 4100);
}

function showScreen(name) {
  screenTitle.classList.toggle("active", name === "title");
  screenGame.classList.toggle("active", name === "game");
}

function getRank(trust) {
  const idx = Math.min(Math.floor(trust / 25), RANK_LABELS.length - 1);
  return { num: idx + 1, label: RANK_LABELS[idx] };
}

function renderStage(activeId = null) {
  gachaStage.innerHTML = "";
  AGENT_ORDER.forEach((id) => {
    const data = CHARACTERS[id];
    const isActive = id === activeId;
    const trust = state.trust[id] || 0;
    const rank = getRank(trust);
    const pct = trust >= 100 ? 100 : (trust % 25) / 25 * 100;

    const card = document.createElement("div");
    card.className = "char-card" + (isActive ? " active" : "");
    card.style.color = data.color;
    card.innerHTML = `
      <img class="sprite-img" src="${isActive ? data.talking : data.idle}" onerror="this.style.display='none';">
      <div class="char-tag">${data.short}</div>
      <div class="trust-wrap">
        <div class="trust-rank">RANK ${rank.label}</div>
        <div class="trust-track"><div class="trust-fill" style="width:${pct}%;"></div></div>
      </div>`;
    gachaStage.appendChild(card);
  });
}

function renderDayBanner() {
  dayBannerText.innerHTML = `<span>📅 DAY ${state.day} — ${escapeHtml(state.title)}</span>`;
}

function renderAll() {
  renderDayBanner();
  renderStage(null);
  dialogueArea.innerHTML = `<p class="muted" style="text-align:center;">Masukkan pertanyaan atau draft masalah teknis kamu di bawah untuk memulai debat!</p>`;
  statusLine.textContent = "";
  renderHistory();
}

function escapeHtml(str) {
  const d = document.createElement("div");
  d.textContent = str ?? "";
  return d.innerHTML;
}

function renderCurrentScene() {
  if (state.scenes.length === 0) return;
  const sc = state.scenes[state.currentSceneIdx];
  const charData = CHARACTERS[sc.agentKey] || { name: "SYSTEM", color: "#94a3b8", talking: "" };
  renderStage(sc.agentKey);

  dialogueArea.innerHTML = "";

  const box = document.createElement("div");
  box.className = `vn-box ${sc.extraClass || ''}`;
  box.style.borderColor = charData.color;
  box.innerHTML = `
    <div class="vn-header" style="color:${charData.color};">
      <img src="${charData.talking}" onerror="this.style.display='none';">
      <span>${charData.name} ${sc.iteration ? `(SIKLUS #${sc.iteration})` : ''}</span>
    </div>
    <div class="vn-body"><span class="text" id="scene-text-target"></span><span class="cursor-blink" id="cursor-elem">▌</span></div>
    <div class="vn-controls" style="display:flex; justify-size:space-between; justify-content:space-between; align-items:center; margin-top:15px; border-top:1px solid #2e3859; padding-top:10px;">
      <button class="btn btn-ghost btn-small" id="nav-prev" onclick="stepScene(-1)" ${state.currentSceneIdx === 0 ? 'disabled' : ''}>◀ PREV</button>
      <span class="pixel" style="font-size:8px; color:#7e8bb3;">ADEGAN ${state.currentSceneIdx + 1} / ${state.scenes.length}</span>
      <button class="btn btn-primary btn-small" id="nav-next" style="width:auto;" onclick="stepScene(1)" ${state.currentSceneIdx === state.scenes.length - 1 ? 'disabled' : ''}>NEXT ▶</button>
    </div>
  `;

  dialogueArea.appendChild(box);

  typewriterEffect(sc.text);
}

function typewriterEffect(fullText) {
  if (state.typingTimer) clearInterval(state.typingTimer);
  
  const target = el("scene-text-target");
  const cursor = el("cursor-elem");
  if (!target) return;

  target.textContent = "";
  let i = 0;
  state.isTyping = true;

  state.typingTimer = setInterval(() => {
    if (i < fullText.length) {
      target.textContent += fullText.charAt(i);
      i++;
      playBlip();
    } else {
      clearInterval(state.typingTimer);
      state.isTyping = false;
      if (cursor) cursor.remove();
    }
  }, 18); 
}

function stepScene(dir) {

  if (state.isTyping) {
    clearInterval(state.typingTimer);
    state.isTyping = false;
    const sc = state.scenes[state.currentSceneIdx];
    const target = el("scene-text-target");
    const cursor = el("cursor-elem");
    if (target) target.textContent = sc.text;
    if (cursor) cursor.remove();
    return;
  }

  const nextIdx = state.currentSceneIdx + dir;
  if (nextIdx >= 0 && nextIdx < state.scenes.length) {
    state.currentSceneIdx = nextIdx;
    renderCurrentScene();
  }
}


async function sendMessage(text) {
  if (state.busy) return;
  state.busy = true;
  btnSend.disabled = true;
  ensureAudio();

  state.messages.push({ role: "user", content: text });
  renderHistory();

  statusLine.textContent = " Mengontak Agen & Memulai Arena Debat...";
  dialogueArea.innerHTML = `<p class="muted" style="text-align:center;"><i>Para agen sedang menyusun perdebatan teknis. Mohon tunggu...</i></p>`;

  state.scenes = [];
  let tempBuffer = "";
  let currentPhase = null;
  let currentIteration = null;

  try {
    const resp = await fetch("/api/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        save_id: state.saveId,
        message: text,
        model: state.model,
        mode: state.currentMode,
        max_retries: state.maxRetries,
        api_key: state.apiKeyOverride,
        history: state.messages.slice(-4),
        trust: state.trust,
      }),
    });

    if (!resp.ok || !resp.body) {
      toast("Gagal terhubung ke server.", "error");
      state.busy = false;
      btnSend.disabled = false;
      return;
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buffer.indexOf("\n\n")) >= 0) {
        const rawEvent = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        parseSSEEvent(rawEvent);
      }
    }
  } catch (e) {
    toast("Koneksi streaming terputus.", "error");
  } finally {
    state.busy = false;
    btnSend.disabled = false;
    statusLine.textContent = "";

    if (state.scenes.length > 0) {
      state.currentSceneIdx = 0;
      renderCurrentScene();
    }
  }

  function parseSSEEvent(raw) {
    let eventName = "message";
    let dataStr = "";
    for (const line of raw.split("\n")) {
      if (line.startsWith("event:")) eventName = line.slice(6).trim();
      else if (line.startsWith("data:")) dataStr += line.slice(5).trim();
    }
    if (!dataStr) return;
    try {
      const data = JSON.parse(dataStr);
      
      if (eventName === "phase_start") {
        currentPhase = data.phase === "final" ? "agent_0" : data.phase;
        currentIteration = data.iteration || null;
        tempBuffer = "";
      } else if (eventName === "agent_done") {
        const agentKey = data.phase === "final" ? "agent_0" : data.phase;
        const extraClass = data.phase === "final" ? "final" : "";
        state.scenes.push({
          agentKey: agentKey,
          text: data.text,
          iteration: currentIteration,
          extraClass: extraClass
        });
      } else if (eventName === "clarification") {
        state.scenes.push({
          agentKey: "agent_a",
          text: data.text,
          extraClass: "clarification"
        });
      } else if (eventName === "complete") {
        state.trust = data.trust || state.trust;
        state.day += data.day_increment || 0;
        renderDayBanner();
        renderStage(null);

        (data.rank_ups || []).forEach((r) => {
          toast(`🌟 Bond dengan ${CHARACTERS[r.agent].short} naik ke RANK ${r.rank}!`, "rankup");
        });

        state.messages.push({
          role: "assistant",
          content: data.final || data.agent_a || "",
        });
        renderHistory();
        persistState();
      } else if (eventName === "error") {
        toast(data.message || "Terjadi error.", "error");
      }
    } catch (err) {}
  }
}

async function refreshSavesList() {
  savesList.innerHTML = `<p class="muted">Memuat daftar cerita...</p>`;
  try {
    const res = await fetch("/api/saves");
    const saves = await res.json();
    if (!saves.length) {
      savesList.innerHTML = `<p class="muted">Belum ada cerita tersimpan.</p>`;
      return;
    }
    savesList.innerHTML = "";
    saves.forEach((s) => {
      const item = document.createElement("div");
      item.className = "save-item";
      item.innerHTML = `
        <div class="save-item-meta">
          <span class="save-item-title">${escapeHtml(s.title)}</span>
          <span class="save-item-sub">Day ${s.day} · ${escapeHtml(s.updated || "")}</span>
        </div>
        <div class="save-item-actions">
          <button class="btn btn-primary btn-small" data-action="continue" data-id="${s.id}">▶ Lanjut</button>
          <button class="btn btn-danger btn-small" data-action="delete" data-id="${s.id}">🗑</button>
        </div>`;
      savesList.appendChild(item);
    });
  } catch (e) {
    savesList.innerHTML = `<p class="muted">Gagal memuat daftar cerita.</p>`;
  }
}

savesList.addEventListener("click", async (e) => {
  const btn = e.target.closest("button[data-action]");
  if (!btn) return;
  const id = btn.dataset.id;
  if (btn.dataset.action === "continue") {
    await continueGame(id);
  } else if (btn.dataset.action === "delete") {
    await fetch(`/api/saves/${id}`, { method: "DELETE" });
    refreshSavesList();
  }
});

async function newGame(title) {
  ensureAudio();
  const res = await fetch("/api/saves", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title }),
  });
  const data = await res.json();
  applyState(data);
  showScreen("game");
  renderAll();
}

async function continueGame(id) {
  ensureAudio();
  const res = await fetch(`/api/saves/${id}`);
  if (!res.ok) {
    toast("Gagal memuat cerita.", "error");
    return;
  }
  const data = await res.json();
  applyState(data);
  showScreen("game");
  renderAll();
}

function applyState(data) {
  state.saveId = data.id;
  state.title = data.title || "Untitled";
  state.day = data.day || 1;
  state.trust = data.trust || { agent_0: 0, agent_a: 0, agent_b: 0, agent_c: 0 };
  state.messages = data.messages || [];
}

async function persistState() {
  if (!state.saveId) return;
  await fetch(`/api/saves/${state.saveId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      title: state.title, day: state.day, trust: state.trust, messages: state.messages,
    }),
  });
}

el("btn-new-game").addEventListener("click", () => {
  const title = el("new-title-input").value.trim();
  if (!title) {
    toast("Isi judul cerita dulu ya.", "error");
    return;
  }
  newGame(title);
});

el("btn-save-exit").addEventListener("click", async () => {
  await persistState();
  showScreen("title");
  refreshSavesList();
});

el("btn-reset-story").addEventListener("click", async () => {
  if (!confirm("Reset cerita ini? Semua riwayat akan dihapus.")) return;
  state.day = 1;
  state.trust = { agent_0: 0, agent_a: 0, agent_b: 0, agent_c: 0 };
  state.messages = [];
  await persistState();
  renderAll();
  closeDrawers();
});

function renderHistory() {
  if (!state.messages.length) {
    historyList.innerHTML = `<p class="muted">Belum ada riwayat.</p>`;
    return;
  }
  historyList.innerHTML = "";
  state.messages.forEach((m) => {
    const div = document.createElement("div");
    div.className = "history-entry";
    if (m.role === "user") {
      div.innerHTML = `<div class="hu">💬 ${escapeHtml(m.content || "")}</div>`;
    } else {
      const final = m.content || "";
      div.innerHTML = `<div class="ha">🤖 ${escapeHtml(final.slice(0, 140))}${final.length > 140 ? "..." : ""}</div>`;
    }
    historyList.appendChild(div);
  });
}

chatForm.addEventListener("submit", (e) => {
  e.preventDefault();
  const text = chatInput.value.trim();
  if (!text) return;
  chatInput.value = "";
  sendMessage(text);
});

function openDrawer(drawer) {
  drawer.classList.add("open");
  drawerBackdrop.classList.add("active");
}
function closeDrawers() {
  settingsDrawer.classList.remove("open");
  historyDrawer.classList.remove("open");
  drawerBackdrop.classList.remove("active");
}
el("btn-settings").addEventListener("click", () => openDrawer(settingsDrawer));
el("btn-close-settings").addEventListener("click", closeDrawers);
el("btn-history").addEventListener("click", () => {
  renderHistory();
  openDrawer(historyDrawer);
});
el("btn-close-history").addEventListener("click", closeDrawers);
drawerBackdrop.addEventListener("click", closeDrawers);

el("api-key-input").addEventListener("input", (e) => { state.apiKeyOverride = e.target.value; });
el("model-select").addEventListener("change", (e) => { state.model = e.target.value; });
el("max-retries-slider").addEventListener("input", (e) => {
  state.maxRetries = parseInt(e.target.value, 10);
  el("max-retries-value").textContent = state.maxRetries;
});
el("sound-toggle").addEventListener("change", (e) => {
  state.soundOn = e.target.checked;
  if (state.soundOn) ensureAudio();
});
document.querySelectorAll(".mode-btn").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".mode-btn").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    state.currentMode = btn.dataset.mode;
    toast(`Mode: ${btn.textContent}`, "info");
  });
});

(function init() {
  const hasEnvKey = document.getElementById("api-key-input").placeholder.includes("default");
  envHint.textContent = hasEnvKey
    ? "✅ apinya nyambung bos."
    : "⚠️ apinya rusak.";
  el("model-select").value = state.model;
  refreshSavesList();
  showScreen("title");
})();