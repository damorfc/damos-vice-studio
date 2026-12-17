const state = {
  activeSlot: null,
  summary: null,
  meta: null,
  keysLoaded: false,
  dirtyStats: {},
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

// Save files, cloud metadata, and release notes are external input. Escape every value
// before placing it into an HTML template; use textContent for plain-text DOM updates.
function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[ch]);
}

function showToast(msg, isError = false) {
  const el = $("#toast");
  el.textContent = msg;
  el.className = isError ? "toast error" : "toast";
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.add("hidden"), 4200);
}

async function api(path, options = {}) {
  let res;
  try { res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  } catch (e) { throw new Error("Cannot reach the local editor server. Keep the launcher window open and restart the editor if needed."); }
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result || "");
      resolve(result.includes(",") ? result.split(",")[1] : result);
    };
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

const premiumSession = {
  unlocked: false,
  unlimited: false,
  expiresAt: null,
  timerHandle: null,
};

function formatRemaining(sec) {
  const s = Math.max(0, Math.floor(sec));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  return `${String(h).padStart(2, "0")}h ${String(m).padStart(2, "0")}m ${String(r).padStart(2, "0")}s`;
}

function updatePremiumLockBadge() {
  const badge = $("#premium-lock-badge");
  if (badge) badge.textContent = premiumSession.unlocked ? "🔓" : "🔒";
  const pill = $("#prem-timer-pill");
  if (pill) {
    if (premiumSession.unlocked && premiumSession.unlimited) {
      pill.textContent = "∞ Unlimited VIP";
    } else if (premiumSession.unlocked && premiumSession.expiresAt) {
      const rem = premiumSession.expiresAt - Math.floor(Date.now() / 1000);
      pill.textContent = `⏱ ${formatRemaining(rem)} left`;
    } else {
      pill.textContent = "🔒 Locked";
    }
  }
}

function startPremiumCountdown() {
  clearInterval(premiumSession.timerHandle);
  if (!premiumSession.unlocked || premiumSession.unlimited || !premiumSession.expiresAt) return;
  premiumSession.timerHandle = setInterval(() => {
    const rem = premiumSession.expiresAt - Math.floor(Date.now() / 1000);
    if (rem <= 0) {
      clearInterval(premiumSession.timerHandle);
      premiumSession.unlocked = false;
      premiumSession.expiresAt = null;
      updatePremiumLockBadge();
      if ($("#tab-premium").classList.contains("active")) {
        switchTab("connect");
        showToast("Your 24-hour Premium code has expired.", true);
      }
      return;
    }
    updatePremiumLockBadge();
  }, 1000);
}

async function syncPremiumStatus() {
  try {
    const res = await api("/api/premium/status");
    premiumSession.unlocked = Boolean(res.unlocked);
    premiumSession.unlimited = Boolean(res.unlimited);
    premiumSession.expiresAt = res.expiresAt || null;
    updatePremiumLockBadge();
    startPremiumCountdown();
  } catch (_) {}
}

function openPremiumModal() {
  $("#premium-code-error").textContent = "";
  $("#premium-code-input").value = "";
  $("#premium-code-modal").classList.remove("hidden");
  setTimeout(() => $("#premium-code-input").focus(), 30);
}

function switchTab(tabId) {
  if (tabId === "premium" && !premiumSession.unlocked) {
    openPremiumModal();
    return;
  }
  $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabId));
  $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tabId}`));
  if (tabId === "backups") refreshBackups();
}

let _autoKeyFetchTried = false;

async function refreshStatus() {
  const data = await api("/api/status");
  state.keysLoaded = data.keysLoaded;
  const pill = $("#key-pill");
  if (data.keysLoaded) {
    pill.textContent = "Keys: Loaded";
    pill.className = "pill pill-ok";
  } else {
    pill.textContent = "Keys: Not Loaded";
    pill.className = "pill pill-warn";
    if (!_autoKeyFetchTried) {
      _autoKeyFetchTried = true;
      pill.textContent = "Keys: Auto-loading...";
      api("/api/keys/fetch", { method: "POST", body: "{}" })
        .then(() => {
          state.keysLoaded = true;
          pill.textContent = "Keys: Loaded";
          pill.className = "pill pill-ok";
          showToast("Encryption keys auto-loaded & verified!");
        })
        .catch(() => {
          pill.textContent = "Keys: Not Loaded";
          pill.className = "pill pill-warn";
        });
    }
  }
  renderSlotList(data.slots || []);
}

function renderSlotList(slots) {
  const el = $("#slot-list");
  if (!slots.length) {
    el.innerHTML = `<div class="muted small">No saves loaded yet.</div>`;
    return;
  }
  el.innerHTML = slots
    .map(
      (s) => {
        const mission = escapeHtml(s.mission || s.title || "Story Save");
        const pct = typeof s.percent === "number" ? `${s.percent.toFixed(1)}%` : "Progress N/A";
        const type = escapeHtml(s.saveType || "Story Save");
        return `
        <button class="slot-item ${s.slot === state.activeSlot ? "active" : ""}" data-slot="${escapeHtml(s.slot)}">
          <div><strong>${mission}</strong></div>
          <div class="muted small">${type} · <span style="color:#7dd3fc; font-weight:600;">${escapeHtml(pct)}</span></div>
        </button>`;
      }
    )
    .join("");
  el.querySelectorAll(".slot-item").forEach((btn) => {
    btn.onclick = () => selectSlot(btn.dataset.slot);
  });
}

function renderActiveSaveBanner() {
  const el = $("#active-save-banner");
  if (!state.meta) {
    el.classList.add("hidden");
    return;
  }
  const mission = escapeHtml(state.meta.mission || state.meta.title || "Story Save");
  const type = escapeHtml(state.meta.saveType || "Story Save");
  const pct = typeof state.meta.percent === "number" ? state.meta.percent : 0;
  el.classList.remove("hidden");
  el.innerHTML = `
    <div>
      <div class="muted small" style="text-transform:uppercase; letter-spacing:0.06em;">Current Mission (${type})</div>
      <div style="font-size:19px; font-weight:700; color:#f0f9ff;">${mission}</div>
    </div>
    <div style="display:flex; align-items:center; gap:14px;">
      <div style="text-align:right;">
        <div style="font-size:16px; font-weight:700; color:#7dd3fc;">${pct.toFixed(1)}% Complete</div>
        <div class="progress-bar-wrap"><div class="progress-bar-fill" style="width:${Math.min(100, Math.max(0, pct))}%"></div></div>
      </div>
      <button id="btn-extract-clean-zip" class="btn btn-secondary" title="Download untouched pre-cheat save as a .zip">📦 Extract Clean ZIP</button>
    </div>`;
  const cleanBtn = $("#btn-extract-clean-zip");
  if (cleanBtn) {
    cleanBtn.onclick = () => {
      if (!state.activeSlot) return;
      window.location.href = `/api/slot/${encodeURIComponent(state.activeSlot)}/export?format=xbox&original=1`;
      showToast(`📦 Extracting clean pre-cheat ZIP for ${state.activeSlot}...`);
    };
  }
}

async function selectSlot(slot) {
  const data = await api(`/api/slot/${encodeURIComponent(slot)}`);
  state.activeSlot = slot;
  state.meta = data.meta;
  state.summary = data.summary;
  state.dirtyStats = {};
  $("#btn-export").disabled = false;
  $("#btn-goto-send").disabled = false;
  $("#btn-super-boost").disabled = false;
  $("#btn-restore-original").disabled = false;
  $("#btn-cloud-upload").disabled = false;
  $("#btn-save-disk").disabled = false;
  $("#btn-open-outbox").disabled = false;
  $("#btn-send-download").disabled = false;
  $("#btn-send-cloud-now").disabled = false;
  renderActiveSaveBanner();
  renderSaveAndSend();
  renderMissionEditor();
  await refreshStatus();
  renderAllEditors();
}

const GTA6_MISSIONS = [
  // Prologue & Chapter 1: Just Like Paradise
  { ch: "Chapter 1: Just Like Paradise", name: "Prologue", pct: 0.0 },
  { ch: "Chapter 1: Just Like Paradise", name: "Gone Fishing", pct: 1.2 },
  { ch: "Chapter 1: Just Like Paradise", name: "Gear Up", pct: 2.4 },
  { ch: "Chapter 1: Just Like Paradise", name: "Just a Scratch", pct: 3.6 },
  { ch: "Chapter 1: Just Like Paradise", name: "Lab Fees", pct: 4.8 },
  { ch: "Chapter 1: Just Like Paradise", name: "Unwanted Attention", pct: 6.0 },
  { ch: "Chapter 1: Just Like Paradise", name: "Pipework", pct: 7.2 },
  { ch: "Chapter 1: Just Like Paradise", name: "Hey Arnold!", pct: 8.4 },
  { ch: "Chapter 1: Just Like Paradise", name: "Island Dreams", pct: 9.6 },
  { ch: "Chapter 1: Just Like Paradise", name: "Feng Shui", pct: 10.8 },
  { ch: "Chapter 1: Just Like Paradise", name: "Coming Home", pct: 12.0 },
  { ch: "Chapter 1: Just Like Paradise", name: "Buck Me", pct: 13.2 },
  { ch: "Chapter 1: Just Like Paradise", name: "Clean Up After Donnie", pct: 14.4 },
  { ch: "Chapter 1: Just Like Paradise", name: "Down to Earth", pct: 15.6 },
  { ch: "Chapter 1: Just Like Paradise", name: "Building a Life", pct: 16.8 },
  { ch: "Chapter 1: Just Like Paradise", name: "Clear Skies", pct: 18.0 },
  { ch: "Chapter 1: Just Like Paradise", name: "Day Release", pct: 19.2 },
  { ch: "Chapter 1: Just Like Paradise", name: "Swamped", pct: 20.4 },
  { ch: "Chapter 1: Just Like Paradise", name: "Don Gone", pct: 21.6 },
  { ch: "Chapter 1: Just Like Paradise", name: "Recalibration", pct: 22.8 },
  { ch: "Chapter 1: Just Like Paradise", name: "Tourist Trap", pct: 23.8 },
  { ch: "Chapter 1: Just Like Paradise", name: "Home Sweet Home", pct: 24.8 },
  { ch: "Chapter 1: Just Like Paradise", name: "Discharge Time", pct: 25.8 },

  // Chapter 2: Paradise Lost
  { ch: "Chapter 2: Paradise Lost", name: "What's in the Bag?", pct: 26.9 },
  { ch: "Chapter 2: Paradise Lost", name: "Ambulance Chaser", pct: 28.0 },
  { ch: "Chapter 2: Paradise Lost", name: "Just Moved In", pct: 29.1 },
  { ch: "Chapter 2: Paradise Lost", name: "Girls' Trip", pct: 30.2 },
  { ch: "Chapter 2: Paradise Lost", name: "Moses", pct: 31.3 },
  { ch: "Chapter 2: Paradise Lost", name: "Daily Driver", pct: 32.4 },
  { ch: "Chapter 2: Paradise Lost", name: "Slam Dunk", pct: 33.5 },
  { ch: "Chapter 2: Paradise Lost", name: "Breakfast Run", pct: 34.6 },
  { ch: "Chapter 2: Paradise Lost", name: "Coffee Break", pct: 35.6 },
  { ch: "Chapter 2: Paradise Lost", name: "Afternoon Delight", pct: 36.6 },
  { ch: "Chapter 2: Paradise Lost", name: "Thrillbillies", pct: 37.5 },
  { ch: "Chapter 2: Paradise Lost", name: "Checking Out", pct: 38.4 },

  // Chapter 3: Tits, Ass, Drug Money
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Welcome to Vice City", pct: 39.4 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Dealer's Choice", pct: 40.3 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Meet the Heders", pct: 41.2 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Dubious Provenance", pct: 42.1 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Mami Knows Best", pct: 43.0 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "South Leonida Real Estate", pct: 43.8 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Tyrone", pct: 44.7 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Here, Kitty Kitty", pct: 45.5 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Car Service", pct: 46.8 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Top Billing", pct: 48.0 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Boobie Time", pct: 49.2 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "First Impressions", pct: 50.5 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Caught Slipping", pct: 51.7 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Crosstown Traffic", pct: 52.9 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Credit Check", pct: 54.1 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Steal the Zorrusso for Randy", pct: 55.4 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Sinfrontera National Bank", pct: 56.6 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Security Expert", pct: 57.8 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Ride or Die", pct: 59.0 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Company Property", pct: 60.2 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "The Missing Link", pct: 61.4 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Safe Word", pct: 62.5 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Cooties", pct: 63.5 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Bricked Up", pct: 64.5 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "Hidden Charges", pct: 65.5 },
  { ch: "Chapter 3: Tits, Ass, Drug Money", name: "The Cartel Heist", pct: 66.5 },

  // Chapter 4: Vice City, Baby
  { ch: "Chapter 4: Vice City, Baby", name: "Ocean Beach", pct: 67.5 },
  { ch: "Chapter 4: Vice City, Baby", name: "Another Life", pct: 68.4 },
  { ch: "Chapter 4: Vice City, Baby", name: "Pool Day", pct: 69.2 },
  { ch: "Chapter 4: Vice City, Baby", name: "Company Cars", pct: 70.0 },
  { ch: "Chapter 4: Vice City, Baby", name: "Lawyer Up", pct: 70.9 },
  { ch: "Chapter 4: Vice City, Baby", name: "Party Hard", pct: 71.7 },
  { ch: "Chapter 4: Vice City, Baby", name: "Heavy Lifting", pct: 72.5 },
  { ch: "Chapter 4: Vice City, Baby", name: "Photo/Shoot", pct: 73.3 },
  { ch: "Chapter 4: Vice City, Baby", name: "Making Gainz", pct: 74.0 },
  { ch: "Chapter 4: Vice City, Baby", name: "Too Much Baggage", pct: 74.6 },
  { ch: "Chapter 4: Vice City, Baby", name: "Watch It", pct: 75.2 },
  { ch: "Chapter 4: Vice City, Baby", name: "Cash Injections", pct: 76.2 },
  { ch: "Chapter 4: Vice City, Baby", name: "Amateur Hour", pct: 77.2 },
  { ch: "Chapter 4: Vice City, Baby", name: "Dirty Work", pct: 78.2 },
  { ch: "Chapter 4: Vice City, Baby", name: "Adventures in Babysitting", pct: 79.2 },
  { ch: "Chapter 4: Vice City, Baby", name: "Fresh Evidence", pct: 80.2 },
  { ch: "Chapter 4: Vice City, Baby", name: "Power Play", pct: 81.2 },
  { ch: "Chapter 4: Vice City, Baby", name: "Child's Play", pct: 82.1 },
  { ch: "Chapter 4: Vice City, Baby", name: "Headliners", pct: 83.1 },
  { ch: "Chapter 4: Vice City, Baby", name: "Close Surveillance", pct: 84.1 },
  { ch: "Chapter 4: Vice City, Baby", name: "Delivery Method", pct: 85.1 },
  { ch: "Chapter 4: Vice City, Baby", name: "Team Building", pct: 86.1 },
  { ch: "Chapter 4: Vice City, Baby", name: "Fully Catered", pct: 87.1 },
  { ch: "Chapter 4: Vice City, Baby", name: "VCIA Takedown", pct: 88.1 },
  { ch: "Chapter 4: Vice City, Baby", name: "Tie Up Loose Ends", pct: 89.0 },
  { ch: "Chapter 4: Vice City, Baby", name: "Sunset", pct: 89.9 },
  { ch: "Chapter 4: Vice City, Baby", name: "Starting From Zero", pct: 90.8 },

  // Chapter 5: Top of the World, Ma!
  { ch: "Chapter 5: Top of the World, Ma!", name: "Bird in the Hand", pct: 91.9 },
  { ch: "Chapter 5: Top of the World, Ma!", name: "Taking Liberties", pct: 93.0 },
  { ch: "Chapter 5: Top of the World, Ma!", name: "Doggie Bag", pct: 94.1 },
  { ch: "Chapter 5: Top of the World, Ma!", name: "VC Baby", pct: 95.2 },
  { ch: "Chapter 5: Top of the World, Ma!", name: "Operation Savage Glory", pct: 96.3 },
  { ch: "Chapter 5: Top of the World, Ma!", name: "Honest Abe", pct: 97.4 },
  { ch: "Chapter 5: Top of the World, Ma!", name: "Unfinished Business", pct: 98.4 },
  { ch: "Chapter 5: Top of the World, Ma!", name: "Protective Custody", pct: 99.2 },
  { ch: "Chapter 5: Top of the World, Ma!", name: "The End of the Road", pct: 100.0 },
];

function populateMissionDropdown(query = "") {
  const sel = $("#ms-preset-select");
  if (!sel) return;
  const q = query.trim().toLowerCase();
  const filtered = q
    ? GTA6_MISSIONS.filter((m) => m.name.toLowerCase().includes(q) || m.ch.toLowerCase().includes(q))
    : GTA6_MISSIONS;
  const groups = new Map();
  for (const m of filtered) {
    if (!groups.has(m.ch)) groups.set(m.ch, []);
    groups.get(m.ch).push(m);
  }
  let html = `<option value="">-- Choose a mission (${filtered.length} shown) --</option>`;
  for (const [ch, list] of groups.entries()) {
    html += `<optgroup label="${escapeHtml(ch)}">` +
      list.map((m) => `<option value="${escapeHtml(m.name)}" data-pct="${m.pct}">${escapeHtml(m.name)} — ${m.pct.toFixed(1)}%</option>`).join("") +
      `</optgroup>`;
  }
  sel.innerHTML = html;
}

function renderMissionEditor() {
  populateMissionDropdown($("#ms-search-input")?.value || "");
  if (!state.meta) return;
  const mission = state.meta.mission || state.meta.title || "";
  const pct = typeof state.meta.percent === "number" ? state.meta.percent : 0;
  const nameInp = $("#ms-name-input");
  const pctInp = $("#ms-pct-input");
  const pctRng = $("#ms-pct-range");
  const sel = $("#ms-preset-select");
  if (nameInp) nameInp.value = mission;
  if (pctInp) pctInp.value = pct;
  if (pctRng) pctRng.value = pct;
  if (sel) sel.value = Array.from(sel.options).some((o) => o.value === mission) ? mission : "";
}

function renderSaveAndSend() {
  const card = $("#send-summary-card");
  if (!card || !state.meta) return;
  const mission = escapeHtml(state.meta.mission || state.meta.title || "Story Save");
  const type = escapeHtml(state.meta.saveType || "Story Save");
  const pct = typeof state.meta.percent === "number" ? `${state.meta.percent.toFixed(1)}%` : "N/A";
  card.innerHTML = `
    <div class="panel-header" style="margin-bottom:0;">
      <div>
        <h3>Ready to Send: ${mission} (${type} · ${pct})</h3>
        <div class="muted small">Slot <code>${escapeHtml(state.meta.slot)}</code> · SHA-256 <code>${(state.meta.sha256 || "").slice(0, 14)}…</code></div>
      </div>
      <div class="row-actions" style="margin:0;">
        <span class="pill pill-ok">Original Backup Verified ✓</span>
        <span class="pill ${state.keysLoaded ? "pill-ok" : "pill-warn"}">${state.keysLoaded ? "Xbox ASAV Encryption Ready" : "Load Key File for Xbox Encryption"}</span>
      </div>
    </div>`;
}

function renderAllEditors() {
  if (!state.summary) return;
  renderMoney();
  renderAmmo();
  renderWorld();
  renderSkills();
  document.dispatchEvent(new Event("slot-render"));
  renderGarage();
  renderPremium();
  renderCheats();
  renderStats(state.summary.stats.rows || []);
  renderSections(state.summary.sections || []);
}

function populatePremiumCharacters(catalog, query = "") {
  const charSel = $("#prem-char-preset");
  if (!charSel) return;
  const q = query.trim().toLowerCase();
  const filtered = q
    ? catalog.filter((c) => c.name.toLowerCase().includes(q) || (c.category || "").toLowerCase().includes(q) || c.hash.toLowerCase().includes(q))
    : catalog;
  const groups = new Map();
  for (const c of filtered) {
    const cat = c.category || "Characters";
    if (!groups.has(cat)) groups.set(cat, []);
    groups.get(cat).push(c);
  }
  let html = "";
  for (const [cat, list] of groups.entries()) {
    html += `<optgroup label="${escapeHtml(cat)}">` +
      list.map((c) => `<option value="${escapeHtml(c.hash)}" data-name="${escapeHtml(c.name)}">${escapeHtml(c.name)} (${escapeHtml(c.hash)})</option>`).join("") +
      `</optgroup>`;
  }
  charSel.innerHTML = html || `<option value="">No matching characters</option>`;
}

function renderPremium() {
  const pr = state.summary?.premium;
  if (!pr || !pr.available) return;

  const searchEl = $("#prem-char-search");
  populatePremiumCharacters(pr.characterCatalog || [], searchEl ? searchEl.value : "");
  if (searchEl) {
    searchEl.oninput = () => populatePremiumCharacters(pr.characterCatalog || [], searchEl.value);
  }
  const objSel = $("#prem-obj-preset");
  if (objSel && !objSel.options.length) {
    objSel.innerHTML = (pr.objectCatalog || [])
      .map((o) => `<option value="${escapeHtml(o.hash)}" data-name="${escapeHtml(o.name)}">${escapeHtml(o.name)} (${escapeHtml(o.hash)})</option>`)
      .join("");
  }

  const st = pr.state || {};
  const tpSel = $("#prem-tp-preset");
  if (tpSel && !tpSel.options.length && (pr.teleportCatalog || []).length) {
    const groups = new Map();
    for (const loc of pr.teleportCatalog) {
      const reg = loc.region || "Leonida";
      if (!groups.has(reg)) groups.set(reg, []);
      groups.get(reg).push(loc);
    }
    let html = "";
    for (const [reg, list] of groups.entries()) {
      html += `<optgroup label="${escapeHtml(reg)}">` +
        list.map((l) => `<option value="${escapeHtml(l.id)}" data-x="${Number(l.x)}" data-y="${Number(l.y)}" data-z="${Number(l.z)}" data-name="${escapeHtml(l.name)}">${escapeHtml(l.name)} (${Number(l.x).toFixed(1)}, ${Number(l.y).toFixed(1)}, ${Number(l.z).toFixed(1)})</option>`).join("") +
        `</optgroup>`;
    }
    tpSel.innerHTML = html;
  }
  const curCoords = pr.currentCoords;
  const tpCurEl = $("#prem-tp-current");
  if (tpCurEl) {
    tpCurEl.textContent = curCoords
      ? `Current: X ${curCoords.x.toFixed(2)}, Y ${curCoords.y.toFixed(2)}, Z ${curCoords.z.toFixed(2)}`
      : "Current: --";
  }
  if (curCoords && $("#prem-tp-x") && $("#prem-tp-x").value === "") {
    $("#prem-tp-x").value = curCoords.x.toFixed(2);
    $("#prem-tp-y").value = curCoords.y.toFixed(2);
    $("#prem-tp-z").value = curCoords.z.toFixed(2);
  }

  const badges = [];
  if (st.vipOverdriveApplied) badges.push(`<span class="pill pill-gold">VIP Overdrive Active ✓</span>`);
  if (st.characterSwaps?.lucia) badges.push(`<span class="pill pill-ok">Lucia → ${escapeHtml(st.characterSwaps.lucia.name)}</span>`);
  if (st.characterSwaps?.jason) badges.push(`<span class="pill pill-ok">Jason → ${escapeHtml(st.characterSwaps.jason.name)}</span>`);
  if (st.objectSwaps?.length) badges.push(`<span class="pill pill-tag">${st.objectSwaps.length} Object-Swapped Car(s)</span>`);
  if (st.lastTeleport?.name) badges.push(`<span class="pill pill-ok">📍 ${escapeHtml(st.lastTeleport.name)}</span>`);
  if (st.allGunAttachments) badges.push(`<span class="pill pill-ok">🔫 All Gun Attachments ✓</span>`);
  if (st.allClothesUnlocked) badges.push(`<span class="pill pill-ok">👕 All Clothes ✓</span>`);
  if (st.allItemsUnlocked) badges.push(`<span class="pill pill-ok">🎒 Every Game Item ✓</span>`);
  if (st.unlimitedZombix) badges.push(`<span class="pill pill-gold">🧟 Unlimited Zombix ✓</span>`);
  if (st.unlimitedAdrenaline) badges.push(`<span class="pill pill-gold">💉 Unlimited Adrenaline ✓</span>`);
  const badgeEl = $("#prem-active-badges");
  if (badgeEl) badgeEl.innerHTML = badges.join("") || `<span class="muted small">No Premium Lab mods applied to this slot yet.</span>`;

  const unlockEl = $("#prem-unlock-status");
  if (unlockEl) {
    unlockEl.innerHTML = [
      `<span class="pill ${st.allGunAttachments ? "pill-ok" : "pill-tag"}">Gun Attachments: ${st.allGunAttachments ? "ALL UNLOCKED" : "Standard"}</span>`,
      `<span class="pill ${st.allClothesUnlocked ? "pill-ok" : "pill-tag"}">Clothes &amp; Outfits: ${st.allClothesUnlocked ? "ALL UNLOCKED" : "Standard"}</span>`,
      `<span class="pill ${st.allItemsUnlocked ? "pill-ok" : "pill-tag"}">All Game Items: ${st.allItemsUnlocked ? "ALL UNLOCKED" : "Standard"}</span>`,
      `<span class="pill ${st.unlimitedZombix ? "pill-gold" : "pill-tag"}">Zombix: ${st.unlimitedZombix ? "∞ UNLIMITED" : "Standard"}</span>`,
      `<span class="pill ${st.unlimitedAdrenaline ? "pill-gold" : "pill-tag"}">Adrenaline: ${st.unlimitedAdrenaline ? "∞ UNLIMITED" : "Standard"}</span>`,
    ].join("");
  }

  const objList = $("#prem-obj-list");
  if (objList) {
    const swaps = st.objectSwaps || [];
    objList.innerHTML = swaps.length
      ? swaps.map((s) => `<div class="section-btn"><strong>Slot #${s.slotIndex + 1}</strong> → ${escapeHtml(s.name)} <code>${escapeHtml(s.hash)}</code></div>`).join("")
      : `<div class="muted small">No cars replaced with objects yet.</div>`;
  }
}

function renderCheats() {
  const ch = state.summary?.cheats;
  const grid = $("#dm-cheats-grid");
  const pre = $("#dm-pre-story");
  const unlockButton = $("#btn-cheats-unlock-all");
  const saveButton = $("#btn-cheats-save");
  if (!grid) return;
  if (!ch || !ch.available) {
    grid.innerHTML = `<div class="muted small">Story-cheat data is not present in this save.</div>`;
    if (pre) { pre.checked = false; pre.disabled = true; }
    if (unlockButton) unlockButton.disabled = true;
    if (saveButton) saveButton.disabled = true;
    return;
  }
  if (pre) { pre.checked = Boolean(ch.preStoryEnabled); pre.disabled = false; }
  if (unlockButton) unlockButton.disabled = !state.activeSlot;
  if (saveButton) saveButton.disabled = !state.activeSlot;
  grid.innerHTML = (ch.catalog || [])
    .map(
      (c) => `
      <label class="inline-check">
        <input type="checkbox" class="dm-cheat-chk" data-id="${escapeHtml(c.id)}" ${c.unlocked ? "checked" : ""} />
        <span><strong>${escapeHtml(c.name)}</strong> <span class="muted small">(${escapeHtml(c.category)})</span></span>
      </label>`
    )
    .join("") || `<div class="muted small">No known story-cheat flags are listed for this save.</div>`;
}

function charHeaderHtml(who, suffix = "") {
  const rawWho = String(who ?? "");
  const label = rawWho.charAt(0).toUpperCase() + rawWho.slice(1);
  const img = rawWho === "lucia" ? "/art/lucia.svg" : "/art/jason.svg";
  return `<div class="char-header"><img class="char-avatar" src="${img}" alt="${escapeHtml(label)}" /><h3>${escapeHtml(label)}${escapeHtml(suffix)}</h3></div>`;
}

function renderMoney() {
  const m = state.summary.money;
  if (!m || !m.available) {
    $("#money-content").innerHTML = `<div class="card muted">Money section not available in this save.</div>`;
    return;
  }
  const chars = m.characters || {};
  $("#money-content").innerHTML = Object.entries(chars)
    .map(([who, c]) => {
      const label = who.charAt(0).toUpperCase() + who.slice(1);
      if (c.checkingMax === 0 && c.savingsMax === 0 && c.cashMax === 0) {
        return `
        <div class="card">
          ${charHeaderHtml(who)}
          <p class="muted small">BuckMe Checking and Family Savings are <strong>shared accounts</strong> edited on Lucia's card. ${escapeHtml(label)} has no separate pocket cash row in this save slot.</p>
        </div>`;
      }
      return `
      <div class="card">
        ${charHeaderHtml(who, who === "lucia" ? " (Shared BuckMe Accounts)" : "")}
        ${c.checkingMax > 0 ? `<label>BuckMe Checking (max $${Number(c.checkingMax).toLocaleString()})
          <input type="number" id="m-${escapeHtml(who)}-checking" min="0" max="${Number(c.checkingMax)}" value="${Number(c.checking) || 0}" />
        </label>` : ""}
        ${c.savingsMax > 0 ? `<label>Family Savings (max $${Number(c.savingsMax).toLocaleString()})
          <input type="number" id="m-${escapeHtml(who)}-savings" min="0" max="${Number(c.savingsMax)}" value="${Number(c.savings) || 0}" />
        </label>` : ""}
        <label>Pocket Cash ${c.cashMax > 0 ? `(max $${Number(c.cashMax).toLocaleString()})` : "(not in this save slot)"}
          <input type="number" id="m-${escapeHtml(who)}-cash" min="0" max="${Number(c.cashMax) || 0}" value="${Number(c.cash) || 0}" ${c.cashMax > 0 ? "" : "disabled"} />
        </label>
      </div>`;
    })
    .join("");
}

function renderAmmo() {
  const a = state.summary.ammo;
  if (!a || !a.available) {
    $("#ammo-content").innerHTML = `<div class="card muted">Ammo section not available.</div>`;
    return;
  }
  $("#ammo-content").innerHTML = Object.entries(a.characters || {})
    .map(
      ([who, rows]) => `
      <div class="card">
        ${charHeaderHtml(who)}
        ${
          rows.length
            ? rows
                .map(
                  (r) => `
              <label>${escapeHtml(r.label)} (game full load: ${Number(r.full)})
                <input type="number" class="ammo-input" data-who="${escapeHtml(who)}" data-key="${escapeHtml(r.key)}" min="0" value="${Number(r.quantity) || 0}" />
              </label>`
                )
                .join("")
            : `<div class="muted small">No ammo rows carried.</div>`
        }
      </div>`
    )
    .join("");
}

let activeWorldSubtab = "world";

function switchWorldSubtab(name) {
  activeWorldSubtab = name;
  $$("#world-subtabs .subtab-btn").forEach((b) => b.classList.toggle("active", b.dataset.wtab === name));
  $$("#world-content .wpanel").forEach((p) => p.classList.toggle("hidden", p.id !== `wpanel-${name}`));
}

function sliderFieldHtml(label, cls, attrs, min, max, val) {
  const safeVal = Number.isFinite(Number(val)) ? Number(val) : min;
  const rngMax = Math.max(max, safeVal);
  return `
    <label>${label}
      <div class="slider-row">
        <input type="range" class="${cls}-rng" ${attrs} min="${min}" max="${rngMax}" value="${safeVal}" />
        <input type="number" class="${cls}" ${attrs} min="${min}" max="${max}" value="${safeVal}" />
      </div>
    </label>`;
}

function bindSliderPairs(container, cls, onChange) {
  container.querySelectorAll(`.${cls}-rng`).forEach((rng) => {
    const num = rng.parentElement.querySelector(`.${cls}`);
    if (!num) return;
    rng.oninput = () => {
      num.value = rng.value;
      if (onChange) onChange(num);
    };
    num.oninput = () => {
      const v = Number(num.value);
      if (Number.isFinite(v)) {
        if (v > Number(rng.max)) rng.max = v;
        rng.value = v;
      }
      if (onChange) onChange(num);
    };
  });
}

function renderWorld() {
  const w = state.summary.world;
  if (!w || !w.available) {
    $("#world-content").innerHTML = `<div class="card muted">World section not available.</div>`;
    return;
  }
  const clk = w.clock || { hour: 12, minute: 0, day: 1, month: 1, year: 2026 };
  const wx = state.summary?.premium?.state?.worldExtras || {
    weather: "Clear & Sunny",
    wantedLevel: 0,
    neverWanted: false,
    freezeTime: false,
  };
  const skChars = state.summary?.skills?.characters || {};
  const tuned = state.summary?.premium?.state?.characterTuning || {};
  const defaults = {
    lucia: { strength: 2, cardio: 2, focus: 2, healthBar: 60, staminaBar: 55, meleeBar: 45, focusBar: 50, specialMeter: 40 },
    jason: { strength: 3, cardio: 2, focus: 2, healthBar: 65, staminaBar: 60, meleeBar: 60, focusBar: 45, specialMeter: 35 },
  };
  const maxStr = { lucia: 5, jason: 4 };
  const weathers = [
    "Clear & Sunny",
    "Vice Beach Sunset",
    "Tropical Storm",
    "Hurricane Rain",
    "Foggy Grassrivers",
    "Overcast",
  ];

  const buildCharPanel = (who) => {
    const c = Object.assign({}, defaults[who], skChars[who] || {}, tuned[who] || {});
    const ms = maxStr[who] || 4;
    const label = who.charAt(0).toUpperCase() + who.slice(1);
    return `
      <div id="wpanel-${who}" class="wpanel ${activeWorldSubtab === who ? "" : "hidden"}">
        <div class="card">
          <div class="panel-header" style="margin-bottom:10px;">
            ${charHeaderHtml(who, " — All Stats & Bars")}
            <button type="button" class="btn btn-boost btn-max-single-char" data-who="${who}">⚡ Max ${label}</button>
          </div>
          <div class="grid-3">
            ${sliderFieldHtml(`Strength (1–${ms})`, "wchar-inp", `data-who="${who}" data-key="strength"`, 1, ms, c.strength)}
            ${sliderFieldHtml("Cardio (1–4)", "wchar-inp", `data-who="${escapeHtml(who)}" data-key="cardio"`, 1, 4, c.cardio)}
            ${sliderFieldHtml("Focus (1–4)", "wchar-inp", `data-who="${escapeHtml(who)}" data-key="focus"`, 1, 4, c.focus)}
          </div>
          <div class="grid-2 mt">
            ${sliderFieldHtml("Health Bar (0–100)", "wchar-inp", `data-who="${escapeHtml(who)}" data-key="healthBar"`, 0, 100, c.healthBar)}
            ${sliderFieldHtml("Stamina Bar (0–100)", "wchar-inp", `data-who="${escapeHtml(who)}" data-key="staminaBar"`, 0, 100, c.staminaBar)}
            ${sliderFieldHtml("Melee Bar (0–100)", "wchar-inp", `data-who="${escapeHtml(who)}" data-key="meleeBar"`, 0, 100, c.meleeBar)}
            ${sliderFieldHtml("Focus Bar (0–100)", "wchar-inp", `data-who="${escapeHtml(who)}" data-key="focusBar"`, 0, 100, c.focusBar)}
            ${sliderFieldHtml("Special Meter (0–100)", "wchar-inp", `data-who="${escapeHtml(who)}" data-key="specialMeter"`, 0, 100, c.specialMeter)}
          </div>
        </div>
      </div>`;
  };

  $("#world-content").innerHTML = `
    <div id="wpanel-world" class="wpanel ${activeWorldSubtab === "world" ? "" : "hidden"}">
      <div class="grid-2">
        <div class="card">
          <h3>🕒 Time of Day</h3>
          <p class="muted small">Date (${clk.year}-${String(clk.month).padStart(2, "0")}-${String(clk.day).padStart(2, "0")}) is preserved.</p>
          <label>Hour (0–23)
            <div class="slider-row">
              <input type="range" id="w-hour-rng" min="0" max="23" value="${clk.hour}" />
              <input type="number" id="w-hour" min="0" max="23" value="${clk.hour}" />
            </div>
          </label>
          <label>Minute (0–59)
            <div class="slider-row">
              <input type="range" id="w-minute-rng" min="0" max="59" value="${clk.minute}" />
              <input type="number" id="w-minute" min="0" max="59" value="${clk.minute}" />
            </div>
          </label>
          <label class="inline-check mt"><input type="checkbox" id="w-freeze-time" ${wx.freezeTime ? "checked" : ""} /> Freeze Time of Day</label>
        </div>
        <div class="card">
          <h3>🌦️ Weather &amp; Wanted Level</h3>
          <label>Leonida Weather Preset
            <select id="w-weather">
              ${weathers.map((wt) => `<option value="${wt}" ${wt === wx.weather ? "selected" : ""}>${wt}</option>`).join("")}
            </select>
          </label>
          <label>Wanted Level (0–5 Stars)
            <div class="slider-row">
              <input type="range" id="w-wanted-rng" min="0" max="5" value="${wx.wantedLevel || 0}" />
              <input type="number" id="w-wanted" min="0" max="5" value="${wx.wantedLevel || 0}" />
            </div>
          </label>
          <label class="inline-check mt"><input type="checkbox" id="w-never-wanted" ${wx.neverWanted ? "checked" : ""} /> Never Wanted (0 Stars Lock)</label>
        </div>
      </div>
    </div>

    <div id="wpanel-health" class="wpanel ${activeWorldSubtab === "health" ? "" : "hidden"}">
      <div class="grid-2">
        <div class="card">
          <h3>❤️ Player Health</h3>
          <p class="muted small">Drag the slider (1–1,000) or type any value up to <code>999,999,999</code>.</p>
          <label>Player Health
            <div class="slider-row">
              <input type="range" id="w-health-rng" min="1" max="1000" value="${Math.min(1000, Math.round(w.health ?? 100))}" />
              <input type="number" id="w-health" min="1" max="${w.healthMax || 999999999}" step="1" value="${w.health ?? 100}" />
            </div>
          </label>
          <div class="row-actions">
            <button type="button" class="btn btn-secondary" id="btn-normal-health">Normal (100)</button>
            <button type="button" class="btn btn-secondary" id="btn-overpower-health">Overpowered (250)</button>
            <button type="button" class="btn btn-boost" id="btn-god-health">God (999,999,999)</button>
          </div>
        </div>
        <div class="card">
          <h3>🛡️ Body Armour (Both Characters)</h3>
          <p class="muted small">Current total: <strong>${Math.round(w.armour || 0)} / ${Math.round(w.armourMax || 0)}</strong></p>
          <label class="inline-check"><input type="checkbox" id="w-armour-full" /> Refill armour to max for both Lucia &amp; Jason</label>
          <div class="row-actions mt">
            <button type="button" class="btn btn-primary" id="btn-max-health-armour">⚡ Max Health + Full Armour</button>
          </div>
        </div>
      </div>
    </div>

    ${buildCharPanel("lucia")}
    ${buildCharPanel("jason")}
  `;

  $$("#world-subtabs .subtab-btn").forEach((b) => {
    b.onclick = () => switchWorldSubtab(b.dataset.wtab);
  });

  // Sync World/Health sliders
  const syncPair = (rngSel, numSel) => {
    const r = $(rngSel);
    const n = $(numSel);
    if (!r || !n) return;
    r.oninput = () => (n.value = r.value);
    n.oninput = () => {
      const v = Number(n.value);
      if (Number.isFinite(v)) r.value = Math.min(Number(r.max), Math.max(Number(r.min), v));
    };
  };
  syncPair("#w-hour-rng", "#w-hour");
  syncPair("#w-minute-rng", "#w-minute");
  syncPair("#w-wanted-rng", "#w-wanted");
  syncPair("#w-health-rng", "#w-health");
  bindSliderPairs($("#world-content"), "wchar-inp");

  const normBtn = $("#btn-normal-health");
  if (normBtn) normBtn.onclick = () => { $("#w-health").value = 100; $("#w-health-rng").value = 100; };
  const opBtn = $("#btn-overpower-health");
  if (opBtn) opBtn.onclick = () => { $("#w-health").value = 250; $("#w-health-rng").value = 250; };
  const godBtn = $("#btn-god-health");
  if (godBtn) godBtn.onclick = () => { $("#w-health").value = 999999999; $("#w-health-rng").value = 1000; };
  const maxHABtn = $("#btn-max-health-armour");
  if (maxHABtn) {
    maxHABtn.onclick = () => {
      $("#w-health").value = 999999999;
      $("#w-health-rng").value = 1000;
      $("#w-armour-full").checked = true;
      $("#btn-save-world").click();
    };
  }
  $$(".btn-max-single-char").forEach((btn) => {
    btn.onclick = () => {
      const who = btn.dataset.who;
      $$(`.wchar-inp[data-who="${who}"]`).forEach((inp) => {
        inp.value = inp.max;
        const rng = inp.parentElement.querySelector(".wchar-inp-rng");
        if (rng) rng.value = inp.max;
      });
      showToast(`Set all ${who.charAt(0).toUpperCase() + who.slice(1)} sliders to MAX — click Save to apply!`);
    };
  });
}

function renderSkills() {
  const s = state.summary.skills;
  if (!s || !s.available) {
    $("#skills-content").innerHTML = `<div class="card muted">Character skills section not present in this save (use the Lucia &amp; Jason tabs inside World &amp; Health).</div>`;
    return;
  }
  const maxStr = { lucia: 5, jason: 4 };
  $("#skills-content").innerHTML = Object.entries(s.characters || {})
    .map(
      ([who, c]) => `
      <div class="card">
        ${charHeaderHtml(who)}
        <div class="grid-3">
          ${sliderFieldHtml(`Strength (1–${maxStr[who] || 4})`, "skill-inp", `data-who="${escapeHtml(who)}" data-key="strength"`, 1, maxStr[who] || 4, c.strength)}
          ${sliderFieldHtml("Cardio (1–4)", "skill-inp", `data-who="${escapeHtml(who)}" data-key="cardio"`, 1, 4, c.cardio)}
          ${sliderFieldHtml("Focus (1–4)", "skill-inp", `data-who="${escapeHtml(who)}" data-key="focus"`, 1, 4, c.focus)}
        </div>
        <div class="grid-2 mt">
          ${sliderFieldHtml("Health Bar (0–100)", "skill-inp", `data-who="${escapeHtml(who)}" data-key="healthBar"`, 0, 100, c.healthBar)}
          ${sliderFieldHtml("Stamina Bar (0–100)", "skill-inp", `data-who="${escapeHtml(who)}" data-key="staminaBar"`, 0, 100, c.staminaBar)}
          ${sliderFieldHtml("Melee Bar (0–100)", "skill-inp", `data-who="${escapeHtml(who)}" data-key="meleeBar"`, 0, 100, c.meleeBar)}
          ${sliderFieldHtml("Focus Bar (0–100)", "skill-inp", `data-who="${escapeHtml(who)}" data-key="focusBar"`, 0, 100, c.focusBar)}
          ${sliderFieldHtml("Special Meter (0–100)", "skill-inp", `data-who="${escapeHtml(who)}" data-key="specialMeter"`, 0, 100, c.specialMeter)}
        </div>
      </div>`
    )
    .join("");
  bindSliderPairs($("#skills-content"), "skill-inp");
}

function loadLocalGarage() {
  try {
    const raw = JSON.parse(localStorage.getItem("damos_midnight_garage_v1") || "[]");
    return Array.isArray(raw) ? raw : [];
  } catch {
    return [];
  }
}

function saveLocalGarage(list) {
  try {
    localStorage.setItem("damos_midnight_garage_v1", JSON.stringify(list));
  } catch {}
}

function renderLocalGarageCards(container) {
  const list = loadLocalGarage();
  if (!list.length) {
    container.innerHTML = `<div class="card muted">This GTA VI save doesn't expose an editable parked-car section (only the sample save has one). Use <strong>＋ Add to Garage</strong> above to build your Midnight Customs personal garage list safely without risking save corruption.</div>`;
    return;
  }
  container.innerHTML = list
    .map(
      (v, idx) => `
      <div class="card">
        <div class="panel-header">
          <div>
            <h3>${escapeHtml(v.name)}</h3>
            <div class="muted small">${escapeHtml(v.garage || "Vice Beach Safehouse")} · Studio Garage</div>
          </div>
          <span class="plate-preview">${escapeHtml(v.plate || "DAMO VI")}</span>
        </div>
        <div class="row-actions" style="margin-top:8px;">
          <span class="pill pill-ok">Mod Shop Ready</span>
          <span class="pill pill-ok">🛡️ Bulletproof</span>
        </div>
        <div class="row-actions" style="margin-top:10px;">
          <button class="btn btn-primary local-veh-replace" data-idx="${idx}" type="button">Replace with Selected Car</button>
          ${v.id ? `<button class="btn btn-secondary local-veh-view" data-id="${escapeHtml(v.id)}" type="button">View in 3D</button>` : ""}
          <button class="btn btn-secondary local-veh-del" data-idx="${idx}" type="button">Remove</button>
        </div>
      </div>`
    )
    .join("");
  container.querySelectorAll(".local-veh-replace").forEach((btn) => {
    btn.onclick = () => {
      const sel = $("#mc-vehicle");
      if (!sel || !sel.value) return showToast("Select a vehicle in Midnight Customs above first.", true);
      const optText = sel.options[sel.selectedIndex]?.textContent || sel.value;
      const parts = optText.split(" · ");
      const vehName = (parts[0] || optText).trim();
      const vehModel = (parts[1] || "").trim();
      const idx = Number(btn.dataset.idx);
      const cur = loadLocalGarage();
      if (!cur[idx]) return;
      const oldName = cur[idx].name;
      cur[idx].id = sel.value;
      cur[idx].name = vehName;
      cur[idx].model = vehModel;
      saveLocalGarage(cur);
      renderGarage();
      showToast(`Replaced ${oldName} with ${vehName}!`);
    };
  });
  container.querySelectorAll(".local-veh-view").forEach((btn) => {
    btn.onclick = () => {
      const sel = $("#mc-vehicle");
      if (sel && btn.dataset.id) {
        sel.value = btn.dataset.id;
        sel.dispatchEvent(new Event("change"));
        $("#midnight-studio")?.scrollIntoView({ behavior: "smooth" });
      }
    };
  });
  container.querySelectorAll(".local-veh-del").forEach((btn) => {
    btn.onclick = () => {
      const cur = loadLocalGarage();
      cur.splice(Number(btn.dataset.idx), 1);
      saveLocalGarage(cur);
      renderGarage();
      showToast("Removed car from Studio Garage.");
    };
  });
}

function renderGarage() {
  const g = state.summary?.garage;
  const container = $("#garage-content");
  if (!container) return;
  if (!g || !g.available) {
    renderLocalGarageCards(container);
    return;
  }
  const styles = g.plateStyles || [];
  container.innerHTML = (g.vehicles || [])
    .map(
      (v, idx) => `
      <div class="card">
        <div class="panel-header">
          <div>
            <h3>${escapeHtml(v.name)}</h3>
            <div class="muted small">${escapeHtml(v.garage || "Garage")}</div>
          </div>
          <span class="plate-preview">${escapeHtml(v.plate || "NO PLATE")}</span>
        </div>
        <label>Custom License Plate (1-8 chars)
          <input type="text" maxlength="8" class="veh-plate" data-idx="${idx}" value="${escapeHtml(v.plate || "")}" />
        </label>
        <label>Plate Style
          <select class="veh-style" data-idx="${idx}">
            ${styles.map((st) => `<option value="${escapeHtml(st)}" ${st === v.plateStyle ? "selected" : ""}>${escapeHtml(st)}</option>`).join("")}
          </select>
        </label>
        <label class="inline-check">
          <input type="checkbox" class="veh-tracker" data-idx="${idx}" ${v.hasTracker ? "checked" : ""} />
          Vehicle has tracker ${v.hasTracker ? '<span class="pill pill-warn">Tracked</span>' : '<span class="pill pill-ok">Mod Shop Ready</span>'}
        </label>
        <label class="inline-check">
          <input type="checkbox" class="veh-bp-tires" data-idx="${idx}" ${v.bulletproofTires ? "checked" : ""} />
          Bulletproof Tires ${v.bulletproofTires ? '<span class="pill pill-ok">🛡️ Bulletproof</span>' : '<span class="muted small">Standard</span>'}
        </label>
        <label class="inline-check">
          <input type="checkbox" class="veh-bp-windows" data-idx="${idx}" ${v.bulletproofWindows ? "checked" : ""} />
          Bulletproof Windows ${v.bulletproofWindows ? '<span class="pill pill-ok">🛡️ Armored Glass</span>' : '<span class="muted small">Standard</span>'}
        </label>
        <div class="row-actions" style="margin-top:10px;">
          <button class="btn btn-primary veh-replace-selected" data-idx="${idx}" type="button">Replace with Selected Car</button>
        </div>
      </div>`
    )
    .join("");
  container.querySelectorAll(".veh-replace-selected").forEach((btn) => {
    btn.onclick = async () => {
      if (!state.activeSlot) return showToast("Load a save first.", true);
      const sel = $("#mc-vehicle");
      if (!sel || !sel.value) return showToast("Select a vehicle in Midnight Customs above first.", true);
      const optText = sel.options[sel.selectedIndex]?.textContent || sel.value;
      const parts = optText.split(" · ");
      const vehName = (parts[0] || optText).trim();
      const vehModel = (parts[1] || "").trim();
      const idx = Number(btn.dataset.idx);
      try {
        const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/edit`, {
          method: "POST",
          body: JSON.stringify({
            garage: {
              replaceVehicle: {
                index: idx,
                id: sel.value,
                name: vehName,
                model: vehModel,
              },
            },
          }),
        });
        state.summary = res.summary;
        renderAllEditors();
        showToast(`Replaced garage slot #${idx + 1} with ${vehName}!`);
      } catch (e) {
        showToast(e.message, true);
      }
    };
  });
}

function renderStats(rows) {
  const tbody = $("#stats-tbody");
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="4" class="muted">No matching stats.</td></tr>`;
    return;
  }
  tbody.innerHTML = rows
    .map(
      (r) => {
        const cur = Number(r.value) || 0;
        const sliderMin = cur < 0 ? Math.min(cur * 2, -100) : 0;
        const sliderMax = Math.max(100, Math.ceil(Math.abs(cur) * 2), cur + 100);
        return `
      <tr>
        <td>${escapeHtml(r.baseId)}</td>
        <td>${escapeHtml(r.name)}</td>
        <td>${escapeHtml(r.owner)}</td>
        <td>
          <div class="slider-row" style="margin-top:0;">
            <input type="range" class="stat-slider" data-index="${Number(r.index)}" min="${sliderMin}" max="${sliderMax}" value="${cur}" />
            <input type="number" class="stat-input" data-index="${Number(r.index)}" value="${cur}" />
          </div>
        </td>
      </tr>`;
      }
    )
    .join("");
  tbody.querySelectorAll(".stat-slider").forEach((rng) => {
    const inp = rng.parentElement.querySelector(".stat-input");
    rng.oninput = () => {
      if (inp) inp.value = rng.value;
      state.dirtyStats[rng.dataset.index] = Number(rng.value);
    };
  });
  tbody.querySelectorAll(".stat-input").forEach((inp) => {
    const rng = inp.parentElement.querySelector(".stat-slider");
    inp.oninput = () => {
      const v = Number(inp.value);
      if (Number.isFinite(v)) {
        if (rng) {
          if (v > Number(rng.max)) rng.max = v;
          if (v < Number(rng.min)) rng.min = v;
          rng.value = v;
        }
        state.dirtyStats[inp.dataset.index] = v;
      }
    };
  });
}

function renderSections(sections) {
  const el = $("#section-list");
  el.innerHTML = sections
    .map(
      (s) => `
      <button class="section-btn" data-hash="${escapeHtml(s.hash)}">
        <div><strong>${escapeHtml(s.name)}</strong></div>
        <div class="muted small">${escapeHtml(s.hash)} · ${Number(s.size).toLocaleString()} bytes</div>
      </button>`
    )
    .join("");
  el.querySelectorAll(".section-btn").forEach((btn) => {
    btn.onclick = async () => {
      const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/section/${btn.dataset.hash}`);
      $("#section-viewer-title").textContent = `Section ${res.section}`;
      $("#section-json").textContent = JSON.stringify(res.data, null, 2);
      $("#raw-section").value = res.section;
    };
  });
}

async function refreshBackups() {
  const res = await api("/api/backups");
  const rows = res.backups || [];
  for (const id of ["compare-first", "compare-second"]) {
    const select = document.getElementById(id);
    select.replaceChildren(...rows.map(b => new Option(`${b.slot} — ${b.created_at} — ${b.label}`, b.backup_id)));
  }
  if (rows.length > 1) $("#compare-second").selectedIndex = 1;
  $("#compare-run").disabled = rows.length < 2;
  $("#compare-result").textContent = "";
  const tbody = $("#backups-tbody");
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted">No backups yet.</td></tr>`;
    return;
  }
  tbody.innerHTML = rows
    .map(
      (b) => `
      <tr>
        <td>${escapeHtml(b.created_at)}</td>
        <td><strong>${escapeHtml(b.slot)}</strong></td>
        <td>${escapeHtml(b.label)}${b.is_original ? ' <span class="pill pill-ok">Original</span>' : ""}</td>
        <td>${b.size.toLocaleString()} B</td>
        <td><code>${escapeHtml(String(b.sha256 || "").slice(0, 14))}…</code></td>
      </tr>`
    )
    .join("");
}

// Event wiring
$$(".nav-item").forEach((btn) => (btn.onclick = () => switchTab(btn.dataset.tab)));

$$(".time-preset").forEach((btn) => {
  btn.onclick = () => {
    const h = $("#w-hour"), m = $("#w-minute");
    if (h && m) {
      h.value = btn.dataset.h;
      m.value = btn.dataset.m;
      showToast(`Time preset set to ${String(btn.dataset.h).padStart(2, "0")}:${String(btn.dataset.m).padStart(2, "0")} — click Save World Edits.`);
    }
  };
});

$("#btn-open-xbox").onclick = async () => {
  try {
    await api("/api/xbox/open", { method: "POST", body: "{}" });
    showToast("Launching Xbox App — keep it open while scanning or syncing!");
  } catch (e) {
    showToast(e.message, true);
  }
};

$("#btn-fetch-key").onclick = async () => {
  const btn = $("#btn-fetch-key");
  const prev = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Downloading & verifying...";
  try {
    await api("/api/keys/fetch", { method: "POST", body: "{}" });
    showToast("Pinned community key source downloaded & verified!");
    await refreshStatus();
  } catch (e) {
    showToast(e.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = prev;
  }
};

$("#btn-upload-key").onclick = async () => {
  const f = $("#key-file-input").files[0];
  if (!f) return showToast("Choose a key file first.", true);
  try {
    const content = await f.text();
    await api("/api/keys", { method: "POST", body: JSON.stringify({ content, verify: true }) });
    showToast("Encryption keys loaded & verified!");
    await refreshStatus();
  } catch (e) {
    showToast(e.message, true);
  }
};

$("#btn-import-save").onclick = async () => {
  const f = $("#save-file-input").files[0];
  if (!f) return showToast("Choose a save file or Xbox ZIP first.", true);
  try {
    const dataB64 = await fileToBase64(f);
    const res = await api("/api/import", {
      method: "POST",
      body: JSON.stringify({ filename: f.name, dataB64 }),
    });
    const first = res.imported[0];
    showToast(`Imported ${res.imported.length} save slot(s) with automatic backup!`);
    await selectSlot(first.slot);
    switchTab("money");
  } catch (e) {
    showToast(e.message, true);
  }
};

$("#btn-load-demo").onclick = async () => {
  try {
    const res = await api("/api/demo", { method: "POST", body: JSON.stringify({ slot: "STUDIO-DEMO" }) });
    showToast("Loaded sample Leonida save into STUDIO-DEMO.");
    await selectSlot(res.meta.slot);
    switchTab("money");
  } catch (e) {
    showToast(e.message, true);
  }
};

function buildMaxMoneyPayload() {
  const money = {};
  for (const [who, c] of Object.entries(state.summary?.money?.characters || {})) {
    const entry = {};
    if (c.checkingMax > 0) entry.checking = c.checkingMax;
    if (c.savingsMax > 0) entry.savings = c.savingsMax;
    if (c.cashMax > 0) entry.cash = c.cashMax;
    if (Object.keys(entry).length) money[who] = entry;
  }
  return money;
}

$("#btn-super-boost").onclick = async () => {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  const payload = {
    money: buildMaxMoneyPayload(),
    ammo: { refillAll: true },
    world: { health: 250, armour: "full" },
  };
  if (state.summary?.skills?.available) payload.skills = { maxAll: true };
  if (state.summary?.garage?.available) payload.garage = { removeAllTrackers: true };

  try {
    const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/edit`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    state.summary = res.summary;
    renderAllEditors();
    showToast(`⚡ Maxed BOTH Lucia & Jason! Applied ${res.changes.length} upgrade(s).`);
  } catch (e) {
    showToast(e.message, true);
  }
};

function addChecking(delta) {
  const chars = state.summary?.money?.characters || {};
  for (const [who, c] of Object.entries(chars)) {
    const chk = $(`#m-${who}-checking`);
    if (chk) chk.value = Math.min(c.checkingMax, Number(chk.value || 0) + delta);
  }
}

$("#btn-add-100k").onclick = () => addChecking(100000);
$("#btn-add-500k").onclick = () => addChecking(500000);

$("#btn-max-money").onclick = async () => {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  const chars = state.summary?.money?.characters || {};
  for (const [who, c] of Object.entries(chars)) {
    const chk = $(`#m-${who}-checking`);
    const sav = $(`#m-${who}-savings`);
    const csh = $(`#m-${who}-cash`);
    if (chk) chk.value = c.checkingMax;
    if (sav) sav.value = c.savingsMax;
    if (csh) csh.value = c.cashMax;
  }
  try {
    const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/edit`, {
      method: "POST",
      body: JSON.stringify({ money: buildMaxMoneyPayload() }),
    });
    state.summary = res.summary;
    renderAllEditors();
    showToast(`💰 Maxed spendable money for BOTH Lucia & Jason (${res.changes.length} change(s))!`);
  } catch (e) {
    showToast(e.message, true);
  }
};

$("#btn-save-money").onclick = async () => {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  const money = {};
  for (const [who, c] of Object.entries(state.summary.money.characters || {})) {
    const entry = {};
    if (c.checkingMax > 0 && $(`#m-${who}-checking`)) entry.checking = Number($(`#m-${who}-checking`).value);
    if (c.savingsMax > 0 && $(`#m-${who}-savings`)) entry.savings = Number($(`#m-${who}-savings`).value);
    if (c.cashMax > 0 && $(`#m-${who}-cash`)) entry.cash = Number($(`#m-${who}-cash`).value);
    if (Object.keys(entry).length) money[who] = entry;
  }
  try {
    const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/edit`, {
      method: "POST",
      body: JSON.stringify({ money }),
    });
    state.summary = res.summary;
    renderAllEditors();
    showToast(`Saved ${res.changes.length} money change(s)!`);
  } catch (e) {
    showToast(e.message, true);
  }
};

$("#btn-refill-ammo").onclick = async () => {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  try {
    const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/edit`, {
      method: "POST",
      body: JSON.stringify({ ammo: { refillAll: true } }),
    });
    state.summary = res.summary;
    renderAllEditors();
    showToast(`Refilled ${res.changes.length} ammo type(s) to full load!`);
  } catch (e) {
    showToast(e.message, true);
  }
};

$("#btn-save-ammo").onclick = async () => {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  const ammo = {};
  $$(".ammo-input").forEach((inp) => {
    ammo[inp.dataset.who] = ammo[inp.dataset.who] || {};
    ammo[inp.dataset.who][inp.dataset.key] = Number(inp.value);
  });
  try {
    const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/edit`, {
      method: "POST",
      body: JSON.stringify({ ammo }),
    });
    state.summary = res.summary;
    renderAllEditors();
    showToast(`Saved ${res.changes.length} ammo edit(s)!`);
  } catch (e) {
    showToast(e.message, true);
  }
};

$("#btn-save-world").onclick = async () => {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  const world = {
    time: { hour: Number($("#w-hour").value), minute: Number($("#w-minute").value), second: 0 },
    health: Number($("#w-health").value),
  };
  if ($("#w-armour-full")?.checked) world.armour = "full";

  const charTuning = {};
  $$(".wchar-inp").forEach((inp) => {
    charTuning[inp.dataset.who] = charTuning[inp.dataset.who] || {};
    charTuning[inp.dataset.who][inp.dataset.key] = Number(inp.value);
  });

  const payload = {
    world,
    premium: {
      worldExtras: {
        weather: $("#w-weather")?.value || "Clear & Sunny",
        wantedLevel: Number($("#w-wanted")?.value || 0),
        neverWanted: Boolean($("#w-never-wanted")?.checked),
        freezeTime: Boolean($("#w-freeze-time")?.checked),
      },
      characterTuning: charTuning,
    },
  };
  if (state.summary?.skills?.available && Object.keys(charTuning).length) {
    payload.skills = charTuning;
  }

  try {
    const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/edit`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    state.summary = res.summary;
    renderAllEditors();
    showToast(`Saved ${res.changes.length} World, Health & Character edit(s)!`);
  } catch (e) {
    showToast(e.message, true);
  }
};

$("#btn-max-skills").onclick = async () => {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  try {
    const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/edit`, {
      method: "POST",
      body: JSON.stringify({ skills: { maxAll: true } }),
    });
    state.summary = res.summary;
    renderAllEditors();
    showToast(`Maxed skills & bars for BOTH Lucia & Jason (${res.changes.length} change(s))!`);
  } catch (e) {
    showToast(e.message, true);
  }
};

$("#btn-save-skills").onclick = async () => {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  const skills = {};
  const inputs = $$(".skill-inp").filter(inp=>!inp.closest(".card").hidden);
  if (!inputs.length) return showToast("No skills available for this character.", true);
  if (inputs.some(inp=>!inp.value || !inp.checkValidity())) return showToast("Check skill values before saving.", true);
  inputs.forEach((inp) => {
    skills[inp.dataset.who] = skills[inp.dataset.who] || {};
    skills[inp.dataset.who][inp.dataset.key] = Number(inp.value);
  });
  try {
    const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/edit`, {
      method: "POST",
      body: JSON.stringify({ skills }),
    });
    state.summary = res.summary;
    renderAllEditors();
    showToast(`Saved ${res.changes.length} skill edit(s)!`);
  } catch (e) {
    showToast(e.message, true);
  }
};

$("#btn-bulletproof-all").onclick = async () => {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  try {
    const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/edit`, {
      method: "POST",
      body: JSON.stringify({ garage: { bulletproofAll: true } }),
    });
    state.summary = res.summary;
    renderAllEditors();
    showToast(`🛡️ Made all garage vehicles bulletproof (${res.changes.length} upgrade(s))!`);
  } catch (e) {
    showToast(e.message, true);
  }
};

$("#btn-remove-trackers").onclick = async () => {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  try {
    const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/edit`, {
      method: "POST",
      body: JSON.stringify({ garage: { removeAllTrackers: true } }),
    });
    state.summary = res.summary;
    renderAllEditors();
    showToast(`Removed tracker from ${res.changes.length} vehicle(s)!`);
  } catch (e) {
    showToast(e.message, true);
  }
};

$("#btn-save-garage").onclick = async () => {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  const vehicles = [];
  $$(".veh-plate").forEach((inp) => {
    const idx = Number(inp.dataset.idx);
    const styleEl = $(`.veh-style[data-idx="${idx}"]`);
    const trackerEl = $(`.veh-tracker[data-idx="${idx}"]`);
    const bpTiresEl = $(`.veh-bp-tires[data-idx="${idx}"]`);
    const bpWinEl = $(`.veh-bp-windows[data-idx="${idx}"]`);
    vehicles.push({
      index: idx,
      plate: inp.value,
      plateStyle: styleEl ? styleEl.value : undefined,
      hasTracker: trackerEl ? trackerEl.checked : undefined,
      bulletproofTires: bpTiresEl ? bpTiresEl.checked : undefined,
      bulletproofWindows: bpWinEl ? bpWinEl.checked : undefined,
    });
  });
  try {
    const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/edit`, {
      method: "POST",
      body: JSON.stringify({ garage: { vehicles } }),
    });
    state.summary = res.summary;
    renderAllEditors();
    showToast(`Saved ${res.changes.length} garage change(s)!`);
  } catch (e) {
    showToast(e.message, true);
  }
};

const btnMcAddGarage = $("#btn-mc-add-garage");
if (btnMcAddGarage) {
  btnMcAddGarage.onclick = async () => {
    const sel = $("#mc-vehicle");
    if (!sel || !sel.value) return showToast("Select a vehicle in Midnight Customs first.", true);
    const optText = sel.options[sel.selectedIndex]?.textContent || sel.value;
    const parts = optText.split(" · ");
    const vehName = (parts[0] || optText).trim();
    const vehModel = (parts[1] || "").trim();
    const plate = ($("#mc-plate")?.value || "DAMO VI").trim().toUpperCase().slice(0, 8) || "DAMO VI";
    const garageLoc = $("#mc-garage-loc")?.value || "Vice Beach Safehouse";
    const carData = {
      id: sel.value,
      name: vehName,
      model: vehModel,
      plate,
      garage: garageLoc,
      hasTracker: false,
      bulletproofTires: true,
      bulletproofWindows: true,
    };

    // If the loaded save has a native editable garage section (e.g. STUDIO-DEMO), write directly to it
    if (state.activeSlot && state.summary?.garage?.available) {
      try {
        const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/edit`, {
          method: "POST",
          body: JSON.stringify({ garage: { addVehicle: carData } }),
        });
        state.summary = res.summary;
        renderAllEditors();
        showToast(`Added ${vehName} [${plate}] to ${garageLoc}!`);
        const st = $("#mc-status");
        if (st) st.textContent = `Added ${vehName} to ${garageLoc} (saved to slot ${state.activeSlot}).`;
        return;
      } catch (e) {
        showToast(e.message, true);
        return;
      }
    }

    // Otherwise save safely to Midnight Customs Studio Garage without injecting unsafe sections into a real save
    const list = loadLocalGarage();
    list.push(carData);
    saveLocalGarage(list);
    renderGarage();
    showToast(`Added ${vehName} [${plate}] to Studio Garage (${garageLoc})!`);
    const st = $("#mc-status");
    if (st) st.textContent = `Added ${vehName} to Studio Garage (real GTA VI saves kept untouched & safe).`;
  };
}

$("#stats-search").oninput = async (e) => {
  if (!state.activeSlot) return;
  const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/stats?q=${encodeURIComponent(e.target.value)}`);
  renderStats(res.rows || []);
};

$("#btn-save-stats").onclick = async () => {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  const stats = Object.entries(state.dirtyStats).map(([index, value]) => ({ index: Number(index), value }));
  if (!stats.length) return showToast("No stat values changed.");
  try {
    const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/edit`, {
      method: "POST",
      body: JSON.stringify({ stats }),
    });
    state.dirtyStats = {};
    state.summary = res.summary;
    renderAllEditors();
    showToast(`Saved ${res.changes.length} stat edit(s)!`);
  } catch (e) {
    showToast(e.message, true);
  }
};

$("#btn-raw-patch").onclick = async () => {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  const section = $("#raw-section").value.trim();
  const path = $("#raw-path").value.split(",").map((p) => {
    const t = p.trim();
    return /^\d+$/.test(t) ? Number(t) : t;
  }).filter((p) => p !== "");
  const rawStr = $("#raw-value").value.trim();
  let value;
  if (rawStr === "true") value = true;
  else if (rawStr === "false") value = false;
  else if (rawStr !== "" && !Number.isNaN(Number(rawStr))) value = Number(rawStr);
  else return showToast("Value must be a number, true, or false.", true);

  try {
    const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/edit`, {
      method: "POST",
      body: JSON.stringify({ raw: [{ section, path, value }] }),
    });
    state.summary = res.summary;
    renderAllEditors();
    showToast("Applied inline raw patch!");
  } catch (e) {
    showToast(e.message, true);
  }
};

async function sendPremiumEdit(premiumPayload, doneMsg) {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  try {
    const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/edit`, {
      method: "POST",
      body: JSON.stringify({ premium: premiumPayload }),
    });
    state.summary = res.summary;
    renderAllEditors();
    showToast(doneMsg || `👑 Applied ${res.changes.length} Premium Lab change(s)!`);
  } catch (e) {
    showToast(e.message, true);
  }
}

async function saveStoryCheats(unlockAll = false) {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  if (!state.summary?.cheats?.available) return showToast("Story-cheat data is not present in this save.", true);
  const preStoryEnabled = Boolean($("#dm-pre-story")?.checked);
  let cheats;
  if (unlockAll) {
    cheats = { unlockAll: true, preStoryEnabled };
  } else {
    const enable = [];
    const disable = [];
    for (const item of state.summary.cheats.catalog || []) {
      const input = Array.from($$(".dm-cheat-chk")).find((el) => el.dataset.id === item.id);
      if (!input) continue;
      if (input.checked && !item.unlocked) enable.push(item.id);
      if (!input.checked && item.unlocked) disable.push(item.id);
    }
    cheats = { enable, disable, preStoryEnabled };
  }
  try {
    const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/edit`, {
      method: "POST",
      body: JSON.stringify({ cheats }),
    });
    state.summary = res.summary;
    renderAllEditors();
    showToast(unlockAll ? "Unlocked all listed story cheats." : `Saved ${res.changes.length} story-cheat change(s).`);
  } catch (e) {
    showToast(e.message, true);
  }
}

$("#btn-cheats-unlock-all").onclick = () => saveStoryCheats(true);
$("#btn-cheats-save").onclick = () => saveStoryCheats(false);

$("#btn-prem-overdrive").onclick = () =>
  sendPremiumEdit({ vipOverdrive: true, superAmmoAmount: Number($("#prem-super-ammo")?.value || 999999) }, "👑 VIP Overdrive applied!");

$("#btn-prem-overdrive-custom").onclick = () =>
  sendPremiumEdit({ vipOverdrive: true, superAmmoAmount: Number($("#prem-super-ammo")?.value || 999999) }, "⚡ Custom VIP Overdrive applied!");

$("#btn-prem-char-apply").onclick = () => {
  const who = $("#prem-char-who").value;
  const sel = $("#prem-char-preset");
  const customHash = $("#prem-char-hash").value.trim();
  const opt = sel.options[sel.selectedIndex];
  const hash = customHash || sel.value;
  const name = customHash ? `Custom (${customHash})` : (opt?.dataset.name || hash);
  sendPremiumEdit({ characterSwap: { character: who, hash, name } }, `🎭 Swapped ${who} to ${name}!`);
};

$("#btn-prem-char-restore").onclick = () => {
  const who = $("#prem-char-who").value;
  sendPremiumEdit({ characterSwap: { character: who, restore: true } }, `Restored ${who}'s original model!`);
};

$("#btn-prem-obj-apply").onclick = () => {
  const slotIndex = Number($("#prem-obj-slot").value);
  const sel = $("#prem-obj-preset");
  const customHash = $("#prem-obj-hash").value.trim();
  const opt = sel.options[sel.selectedIndex];
  const hash = customHash || sel.value;
  const name = customHash ? `Custom Object (${customHash})` : (opt?.dataset.name || hash);
  sendPremiumEdit({ objectSwap: { slotIndex, hash, name } }, `🛸 Replaced Garage Slot #${slotIndex + 1} with ${name}!`);
};

$("#btn-prem-obj-clear").onclick = () =>
  sendPremiumEdit({ clearObjectSwaps: true }, "Cleared all garage object swaps!");

$("#btn-prem-plate-stamp").onclick = () => {
  const plate = $("#prem-plate-text").value.trim();
  const style = $("#prem-plate-style").value;
  sendPremiumEdit({ stampAllPlates: { plate, style } }, `🎨 Stamped all garage plates with "${plate}"!`);
};

$("#btn-prem-unlock-everything").onclick = () =>
  sendPremiumEdit({ unlockEverythingMega: true }, "👑 Unlocked ALL Gun Attachments, Clothes, Game Items + Unlimited Zombix & Adrenaline!");

$("#btn-prem-attachments").onclick = () =>
  sendPremiumEdit({ unlockAllAttachments: true }, "🔫 All Gun Attachments unlocked!");

$("#btn-prem-clothes").onclick = () =>
  sendPremiumEdit({ unlockAllClothes: true }, "👕 All Clothes & Outfits unlocked!");

$("#btn-prem-all-items").onclick = () =>
  sendPremiumEdit({ unlockAllItems: true }, "🎒 Every Item in the Game unlocked!");

$("#btn-prem-zombix").onclick = () =>
  sendPremiumEdit({ unlimitedZombix: true }, "🧟 Unlimited Zombix (999,999,999) enabled!");

$("#btn-prem-adrenaline").onclick = () =>
  sendPremiumEdit({ unlimitedAdrenaline: true }, "💉 Unlimited Adrenaline (999,999,999) enabled!");

$("#prem-tp-preset").onchange = () => {
  const sel = $("#prem-tp-preset");
  const opt = sel.options[sel.selectedIndex];
  if (!opt) return;
  $("#prem-tp-x").value = Number(opt.dataset.x).toFixed(2);
  $("#prem-tp-y").value = Number(opt.dataset.y).toFixed(2);
  $("#prem-tp-z").value = Number(opt.dataset.z).toFixed(2);
};

$("#btn-prem-tp-apply").onclick = () => {
  const x = Number($("#prem-tp-x").value);
  const y = Number($("#prem-tp-y").value);
  const z = Number($("#prem-tp-z").value);
  if ([x, y, z].some((n) => Number.isNaN(n))) return showToast("Enter valid X, Y, Z coordinates.", true);
  const sel = $("#prem-tp-preset");
  const opt = sel.options[sel.selectedIndex];
  const matchesPreset = opt && Math.abs(Number(opt.dataset.x) - x) < 0.05 && Math.abs(Number(opt.dataset.y) - y) < 0.05 && Math.abs(Number(opt.dataset.z) - z) < 0.05;
  const name = matchesPreset ? opt.dataset.name : `Custom (${x.toFixed(1)}, ${y.toFixed(1)}, ${z.toFixed(1)})`;
  sendPremiumEdit({ teleport: { x, y, z, name } }, `📍 Teleported save to ${name}!`);
};

$("#btn-prem-tp-skydrop").onclick = () => {
  const cur = state.summary?.premium?.currentCoords;
  const x = Number($("#prem-tp-x").value || cur?.x || -1027.2);
  const y = Number($("#prem-tp-y").value || cur?.y || -204.46);
  const baseZ = Number($("#prem-tp-z").value || cur?.z || 3.0);
  const z = Number((baseZ + 300).toFixed(2));
  $("#prem-tp-x").value = x.toFixed(2);
  $("#prem-tp-y").value = y.toFixed(2);
  $("#prem-tp-z").value = z.toFixed(2);
  sendPremiumEdit({ teleport: { x, y, z, name: `Sky Drop (+300m Z)` } }, `🪂 Sky Drop set at Z = ${z}m!`);
};

$("#ms-search-input").oninput = (e) => populateMissionDropdown(e.target.value);
$("#ms-preset-select").onchange = (e) => {
  const name = e.target.value;
  if (!name) return;
  $("#ms-name-input").value = name;
  const match = GTA6_MISSIONS.find((m) => m.name === name);
  if (match) {
    $("#ms-pct-input").value = match.pct.toFixed(1);
    $("#ms-pct-range").value = match.pct;
  }
};
populateMissionDropdown();
$("#ms-pct-range").oninput = (e) => ($("#ms-pct-input").value = e.target.value);
$("#ms-pct-input").oninput = (e) => ($("#ms-pct-range").value = e.target.value);
$$(".ms-pct-quick").forEach((b) => {
  b.onclick = () => {
    $("#ms-pct-input").value = b.dataset.pct;
    $("#ms-pct-range").value = b.dataset.pct;
  };
});

$("#btn-save-mission").onclick = async () => {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  try {
    const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/mission`, {
      method: "POST",
      body: JSON.stringify({
        mission: $("#ms-name-input").value.trim(),
        percent: Number($("#ms-pct-input").value),
      }),
    });
    state.meta = res.meta;
    renderActiveSaveBanner();
    renderSaveAndSend();
    await refreshStatus();
    showToast(`Updated mission to "${res.meta.mission}" (${res.meta.percent.toFixed(1)}%)!`);
  } catch (e) {
    showToast(e.message, true);
  }
};

$("#btn-ms-refresh-checkpoints").onclick = () => {
  switchTab("connect");
  $("#btn-cloud-list").focus();
};

// Populate Mobile Browser URL pill when LAN mode is active
(async () => {
  try {
    const info = await api("/api/network-info");
    const pill = $("#mobile-url-pill");
    if (pill && info?.lanEnabled && Array.isArray(info.urls) && info.urls.length) {
      const phoneUrl = info.urls[0];
      pill.hidden = false;
      pill.textContent = `📱 Phone: ${phoneUrl.replace(/^http:\/\//, "")}`;
      pill.onclick = async () => {
        try {
          await navigator.clipboard.writeText(phoneUrl);
          showToast(`Copied mobile URL: ${phoneUrl}`);
        } catch {
          window.prompt("Open this URL on your phone (same Wi-Fi):", phoneUrl);
        }
      };
    }
  } catch {}
})();

$("#btn-goto-send").onclick = () => {
  renderSaveAndSend();
  switchTab("saveandSend");
};

$("#btn-save-disk").onclick = async () => {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  const btn = $("#btn-save-disk");
  const prev = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Encrypting & saving...";
  try {
    const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/saveback`, { method: "POST", body: "{}" });
    $("#send-disk-result").innerHTML = `Saved <strong>${Number(res.files.length)} file(s)</strong> (${escapeHtml(res.mode)}) to <code>${escapeHtml(res.folder)}</code>`;
    showToast(`💾 Saved ready-to-send package (${res.mode})!`);
  } catch (e) {
    showToast(e.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = prev;
  }
};

$("#btn-open-outbox").onclick = async () => {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  try {
    await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/open-folder`, { method: "POST", body: "{}" });
    showToast("Opened Ready-to-Send folder in File Explorer!");
  } catch (e) {
    showToast(e.message, true);
  }
};

$("#btn-send-download").onclick = () => {
  if (!state.activeSlot) return;
  const fmt = state.keysLoaded ? "xbox" : "jsav";
  window.location.href = `/api/slot/${encodeURIComponent(state.activeSlot)}/export?format=${fmt}`;
};

async function sendActiveSlotToXboxCloud(triggerBtn) {
  if (!state.activeSlot) return showToast("Load a save first.", true);
  if (!state.keysLoaded) {
    return showToast("Encryption keys not loaded yet — wait a moment or load keys in Xbox Cloud Saves.", true);
  }
  const ok = window.confirm(
    `Send edited save "${state.activeSlot}" to Xbox Cloud?\n\n` +
    `• Close GTA VI completely on your Xbox first.\n` +
    `• A fresh cloud backup will be saved automatically before uploading.\n` +
    `• Only slot "${state.activeSlot}" will be updated and verified.`
  );
  if (!ok) return;
  const btn = triggerBtn || $("#btn-send-cloud-now");
  const prev = btn ? btn.textContent : "";
  if (btn) {
    btn.disabled = true;
    btn.textContent = "☁ Backing up & sending to Xbox Cloud...";
  }
  const outEl = $("#send-cloud-result");
  if (outEl) outEl.textContent = "Taking fresh cloud backup, locking slot, uploading & verifying...";
  try {
    const res = await api("/api/cloud/upload", {
      method: "POST",
      body: JSON.stringify({ slot: state.activeSlot }),
    });
    const msg = `Sent ${res.slot} to Xbox Cloud${res.verified ? " (verified!)" : ""}! Backup saved to ${res.backupFolder || "native-cloud"}`;
    if (outEl) {
      outEl.innerHTML = `<strong>✅ Sent ${escapeHtml(res.slot)} to Xbox Cloud${res.verified ? " &amp; verified" : ""}!</strong><br>Pre-upload backup: <code>${escapeHtml(res.backupFolder || "")}</code>`;
    }
    showToast(msg);
  } catch (e) {
    if (outEl) outEl.textContent = `Upload failed: ${e.message}`;
    showToast(e.message, true);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = prev;
    }
  }
}

$("#btn-send-cloud-now").onclick = () => sendActiveSlotToXboxCloud($("#btn-send-cloud-now"));
if ($("#btn-cloud-upload")) {
  $("#btn-cloud-upload").onclick = () => sendActiveSlotToXboxCloud($("#btn-cloud-upload"));
}

$("#btn-export").onclick = () => {
  if (!state.activeSlot) return;
  window.location.href = `/api/slot/${encodeURIComponent(state.activeSlot)}/export?format=xbox`;
};

$("#btn-restore-original").onclick = async () => {
  if (!state.activeSlot) return;
  try {
    const res = await api(`/api/slot/${encodeURIComponent(state.activeSlot)}/restore`, { method: "POST", body: "{}" });
    state.summary = res.summary;
    renderAllEditors();
    await refreshBackups();
    showToast("Restored immutable original save!");
  } catch (e) {
    showToast(e.message, true);
  }
};

// Each warning is a separate modal; Escape and No both cancel.
function confirmCloudDelete(title, message) {
  return new Promise((resolve) => {
    const dialog = document.createElement("dialog");
    dialog.className = "delete-warning";
    dialog.innerHTML = `<form method="dialog"><h3></h3><p></p><div class="row-actions"><button class="btn btn-secondary" value="no" autofocus>No</button><button class="btn btn-danger" value="yes">Yes</button></div></form>`;
    dialog.querySelector("h3").textContent = title;
    dialog.querySelector("p").textContent = message;
    dialog.addEventListener("close", () => {
      const yes = dialog.returnValue === "yes";
      dialog.remove();
      resolve(yes);
    }, { once: true });
    document.body.append(dialog);
    dialog.showModal();
  });
}

$("#btn-cloud-list").onclick = async () => {
  const el = $("#cloud-slots"), button = $("#btn-cloud-list");
  button.disabled = true;
  $("#btn-cloud-logout").disabled = true;
  el.textContent = "Connecting to Xbox. Please wait 10 seconds, then press Open Xbox App. Keep the launcher open.";
  const reminder = setTimeout(() => { el.textContent = "Still connecting? Press Open Xbox App now and confirm your Xbox account if prompted."; }, 10000);
  try {
    const res = await api("/api/cloud/list", {method:"POST", body:"{}"});
    el.replaceChildren();
    const status = document.createElement("div");
    status.className = "cloud-status";
    status.textContent = `Connected: ${res.gamertag} · ${res.slots.length} story saves`;
    el.append(status);
    for (const item of res.slots) {
      const b = document.createElement("button");
      b.className = "btn btn-secondary";
      b.textContent = "Edit local copy →";
      const card = document.createElement("article");
      card.className = "cloud-save-card";
      const slot = document.createElement("div"); slot.className = "eyebrow"; slot.textContent = item.slot;
      const title = document.createElement("h4"); title.textContent = item.title;
      const progress = document.createElement("div"); progress.className = "cloud-progress";
      progress.textContent = `${item.percent ?? "?"}% completion`;
      const bar = document.createElement("progress"); bar.max = 100;
      if (typeof item.percent === "number" && Number.isFinite(item.percent)) bar.value = Math.max(0, Math.min(100, item.percent));
      bar.setAttribute("aria-label", "Story completion");
      card.append(slot, title, progress, bar, b);
      b.onclick = async () => {
        try {
          const dl = await api("/api/cloud/download", {method:"POST", body:JSON.stringify({slot:item.slot})});
          await selectSlot(dl.meta.slot); switchTab("money");
        } catch(e) { showToast(e.message,true); }
      };
      el.append(card);
    }
  } catch(e) { el.textContent = `${e.message} — Open Xbox App, check your account, then press Connect again.`; showToast(e.message,true); }
  finally { clearTimeout(reminder); button.disabled = false; $("#btn-cloud-logout").disabled = false; }
};
$("#btn-cloud-upload").disabled = true;

$("#btn-cloud-logout").onclick = async () => {
  if (!await confirmCloudDelete("Disconnect Xbox?", "This clears the editor cloud list. Local saves and backups remain. To change accounts, sign out or switch accounts in the Xbox app before reconnecting.")) return;
  const button = $("#btn-cloud-logout"), connect = $("#btn-cloud-list");
  if (connect.disabled) return;
  button.disabled = connect.disabled = true;
  try {
    await api("/api/cloud/logout", {method:"POST", body:"{}"});
    $("#cloud-slots").textContent = "Disconnected. Switch accounts in the Xbox app if needed, then connect again.";
    switchTab("connect");
    showToast("Xbox disconnected. Local saves and backups retained.");
  } catch(e) { showToast(e.message, true); }
  finally { button.disabled = connect.disabled = false; }
};

$("#btn-quit").onclick = async () => {
  try {
    await api("/api/quit", { method: "POST", body: "{}" });
    showToast("Server stopped. You can close this tab.");
  } catch (_) {}
};

async function tryUnlockPremium() {
  const code = $("#premium-code-input").value.trim();
  $("#premium-code-error").textContent = "";
  try {
    const res = await api("/api/premium/unlock", { method: "POST", body: JSON.stringify({ code }) });
    premiumSession.unlocked = Boolean(res.unlocked);
    premiumSession.unlimited = Boolean(res.unlimited);
    premiumSession.expiresAt = res.expiresAt || null;
    $("#premium-code-modal").classList.add("hidden");
    updatePremiumLockBadge();
    startPremiumCountdown();
    switchTab("premium");
    showToast(
      res.unlimited
        ? "👑 Unlimited VIP unlocked! (Lifetime access)"
        : `👑 Premium Lab unlocked! (${formatRemaining(res.remainingSeconds)} remaining)`
    );
  } catch (e) {
    $("#premium-code-error").textContent = e.message;
  }
}

$("#modal-premium-cancel").onclick = () => $("#premium-code-modal").classList.add("hidden");
$("#modal-premium-unlock").onclick = tryUnlockPremium;
$("#premium-code-input").onkeydown = (e) => {
  if (e.key === "Enter") tryUnlockPremium();
};
$("#btn-prem-lock").onclick = async () => {
  await api("/api/premium/lock", { method: "POST", body: "{}" });
  clearInterval(premiumSession.timerHandle);
  premiumSession.unlocked = false;
  premiumSession.unlimited = false;
  premiumSession.expiresAt = null;
  updatePremiumLockBadge();
  switchTab("connect");
  showToast("🔒 Premium Lab locked (24h timer continues in background).");
};
syncPremiumStatus();

async function syncUpdaterStatus() {
  try {
    const st = await api("/api/updater/status");
    const pill = $("#update-pill");
    const badge = $("#upd-status-badge");
    const urlInp = $("#upd-manifest-url");
    const autoChk = $("#upd-auto-startup");
    if (pill) pill.textContent = `v${st.currentVersion}`;
    if (badge) badge.textContent = `v${st.currentVersion}`;
    if (urlInp && !urlInp.value) urlInp.value = st.manifestUrl || "";
    if (autoChk) autoChk.checked = Boolean(st.autoUpdateOnStartup);
    if (st.configured) {
      checkLiveUpdate(true);
    }
  } catch (_) {}
}

async function checkLiveUpdate(silent = false) {
  const resEl = $("#upd-result");
  const instBtn = $("#btn-upd-install");
  const pill = $("#update-pill");
  const badge = $("#upd-status-badge");
  try {
    const url = $("#upd-manifest-url")?.value.trim() || "";
    const info = await api("/api/updater/check", { method: "POST", body: JSON.stringify({ manifestUrl: url }) });
    if (info.updateAvailable) {
      if (pill) {
        pill.textContent = `⬆ Update v${info.latestVersion}`;
        pill.className = "pill pill-ok";
      }
      if (badge) {
        badge.textContent = `Update Ready: v${info.latestVersion}`;
        badge.className = "pill pill-ok";
      }
      if (instBtn) instBtn.classList.remove("hidden");
      if (resEl) {
        resEl.textContent = `New version v${info.latestVersion} is available!${info.notes ? ` — ${info.notes}` : ""}`;
      }
      if (!silent) showToast(`⬆ Update v${info.latestVersion} is ready to install!`);
    } else {
      if (instBtn) instBtn.classList.add("hidden");
      if (resEl) resEl.textContent = `You are on the latest version (v${info.currentVersion}).`;
      if (!silent) showToast(`You're up to date (v${info.currentVersion})!`);
    }
  } catch (e) {
    if (!silent) {
      if (resEl) resEl.textContent = e.message;
      showToast(e.message, true);
    }
  }
}

$("#update-pill").onclick = () => {
  switchTab("connect");
  const url = $("#upd-manifest-url")?.value.trim();
  if (url) checkLiveUpdate(false);
  else showToast("Set your Update Feed URL under Live Auto-Updates to enable auto-updates.");
};

$("#btn-upd-save").onclick = async () => {
  try {
    const manifestUrl = $("#upd-manifest-url").value.trim();
    const autoUpdateOnStartup = $("#upd-auto-startup").checked;
    await api("/api/updater/config", { method: "POST", body: JSON.stringify({ manifestUrl, autoUpdateOnStartup }) });
    showToast("Saved Live Auto-Update settings!");
  } catch (e) {
    showToast(e.message, true);
  }
};

$("#btn-upd-check").onclick = () => checkLiveUpdate(false);

$("#btn-upd-install").onclick = async () => {
  const btn = $("#btn-upd-install");
  btn.disabled = true;
  btn.textContent = "Downloading & installing...";
  try {
    const url = $("#upd-manifest-url").value.trim();
    const res = await api("/api/updater/apply", { method: "POST", body: JSON.stringify({ manifestUrl: url }) });
    if (res.updated) {
      showToast(`✅ Updated to v${res.toVersion} (${res.filesUpdated} files)! Restarting...`);
      setTimeout(() => window.location.reload(), 2200);
    } else {
      showToast(res.message || "Already up to date.");
      btn.disabled = false;
      btn.textContent = "⬆ Install Update Now";
    }
  } catch (e) {
    showToast(e.message, true);
    btn.disabled = false;
    btn.textContent = "⬆ Install Update Now";
  }
};

syncUpdaterStatus();
refreshStatus().catch(e => showToast(e.message, true));

$("#compare-run").onclick = async () => {
  const output = $("#compare-result");
  const button = $("#compare-run");
  button.disabled = true;
  output.textContent = "Verifying snapshots…";
  try {
    const q = new URLSearchParams({first: $("#compare-first").value, second: $("#compare-second").value});
    const r = await api(`/api/backups/compare?${q}`);
    output.textContent = r.identical ? "Snapshots are byte-identical." : `${r.changedBytes.toLocaleString()} differing bytes in the shared range; ${r.extraBytes.toLocaleString()} extra bytes. Sizes: ${r.firstSize.toLocaleString()} and ${r.secondSize.toLocaleString()} bytes.`;
  } catch (e) { output.textContent = e.message; }
  finally { button.disabled = false; }
};
