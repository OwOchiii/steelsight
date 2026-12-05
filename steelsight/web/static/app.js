/* SteelSight AI v3 — dashboard logic (vanilla JS, không build step) */
"use strict";

const $ = (id) => document.getElementById(id);
const TYPE_LABEL = { missing_helmet: "Thiếu mũ", missing_vest: "Thiếu áo", missing_both: "Thiếu cả hai", intruder: "Người lạ" };

// ---------------------------------------------------------------- auth gate
// === BẢN DEMO: BỎ QUA cổng đăng nhập ở giao diện ===
(function authGate() {
  const chip = $("user-chip");
  if (chip) chip.textContent = "👤 DEMO";
})();
$("logout-btn").addEventListener("click", () => { /* DEMO: vô hiệu hoá đăng xuất */ });

// ---------------------------------------------------------------- state
let snapshot = null;
let camsBuilt = "";          // chữ ký danh sách cam đã dựng DOM
let scanFound = [];

// ---------------------------------------------------------------- tabs
document.querySelectorAll(".tab[data-view]").forEach((t) =>
  t.addEventListener("click", () => {
    const inSettings = !$("view-settings").hidden;
    if (inSettings && t.dataset.view === "settings") return;   // đang ở đây: không nạp đè chỗ đang sửa
    if (inSettings && settingsDirtyCount() > 0 &&
        !confirm("Bạn có thay đổi cài đặt chưa lưu. Rời trang này sẽ bỏ các thay đổi đó?")) return;
    document.querySelectorAll(".tab[data-view]").forEach((x) => x.classList.toggle("active", x === t));
    ["monitor", "workers", "history", "settings"].forEach((v) => ($("view-" + v).hidden = v !== t.dataset.view));
    if (t.dataset.view === "workers") { loadWorkers(); loadAttendance(); }
    if (t.dataset.view === "history") loadHistory();
    if (t.dataset.view === "settings") fillSettings();
  })
);

// Màn hình cổng: cửa sổ riêng (app desktop) hoặc tab riêng (trình duyệt).
$("open-gate").addEventListener("click", async () => {
  try {
    const r = await (await fetch("/api/gate-window", { method: "POST" })).json();
    if (r.ok) return;
    window.open(r.path || "/gate?kiosk=1", "steelsight-gate");
  } catch (_) {
    window.open("/gate?kiosk=1", "steelsight-gate");
  }
});

// ---------------------------------------------------------------- clock
setInterval(() => {
  $("clock").textContent = new Date().toLocaleString("vi-VN", {
    weekday: "long", day: "2-digit", month: "2-digit", year: "numeric",
    hour: "2-digit", minute: "2-digit", second: "2-digit",
  });
}, 1000);

// ---------------------------------------------------------------- camera grid
function buildCameras(cams) {
  const sig = JSON.stringify(cams);
  if (sig === camsBuilt) return;
  camsBuilt = sig;
  const grid = $("cam-grid");
  grid.querySelectorAll("img").forEach((img) => { img.dataset.stop = "1"; img.src = ""; });
  grid.innerHTML = "";
  cams.forEach((c) => {
    const el = document.createElement("div");
    el.className = "cam";
    el.id = "cam-" + c.index;
    el.innerHTML = `
      <div class="placeholder">Đang kết nối ${c.name}...</div>
      <img alt="${c.name}">
      <span class="tag tag-live" id="live-${c.index}">● LIVE</span>
      <span class="tag tag-name">${c.name}</span>
      <span class="tag tag-stat" id="stat-${c.index}">—</span>`;
    el.addEventListener("click", () => openLightbox(c));
    grid.appendChild(el);
    startPreview(el.querySelector("img"), c.index);
  });
}

// Ô xem nhỏ: hỏi từng ảnh (/stream/N/still), ảnh sau chỉ hỏi khi ảnh trước đã về -> không bao giờ
// giữ chỗ kết nối. Luồng MJPEG mở mãi (4 ô + màn hình cổng) làm hết ~6 kết nối / máy chủ của trình
// duyệt -> ô không lên hình. Toàn màn hình vẫn dùng MJPEG (chỉ 1 luồng).
const PREVIEW_MS = 150;            // ~6 hình / giây cho ô nhỏ
function startPreview(img, index) {
  const next = (delay) => setTimeout(() => {
    if (img.dataset.stop || !img.isConnected) return;
    if (document.hidden || !$("lightbox").hidden) { next(500); return; }   // tab ẩn / đang xem to
    img.src = `/stream/${index}/still?t=${Date.now()}`;
  }, delay);
  img.onload = () => {
    if (img.naturalWidth > 1) img.previousElementSibling?.classList?.contains("placeholder") && img.previousElementSibling.remove();
    next(PREVIEW_MS);
  };
  img.onerror = () => next(1000);   // 204 (chưa có hình) / lỗi mạng: thử lại sau 1 giây
  next(0);
}

function updateStats(stats) {
  Object.entries(stats).forEach(([i, st]) => {
    const cam = $("cam-" + i);
    if (!cam) return;
    const live = $("live-" + i), stat = $("stat-" + i);
    if (st.online) { live.textContent = "● LIVE"; live.classList.remove("off"); }
    else { live.textContent = "○ MẤT TÍN HIỆU"; live.classList.add("off"); }
    const bad = st.violations > 0;
    cam.classList.toggle("alert", bad);
    stat.classList.toggle("bad", bad);
    // trễ = tuổi frame khi ảnh sẵn sàng gửi; đọc = frame / giây thật sự lấy được từ camera.
    const lag = st.age_ms != null ? ` · trễ ${st.age_ms} ms` : "";
    const read = st.read_fps ? ` · đọc ${st.read_fps}/s` : "";
    stat.textContent = `${st.persons} người · ${st.violations} vi phạm · ${st.fps} FPS${lag}${read}`;
  });
}

// Số người / người vi phạm đang thấy, gộp theo khu vực ERP mà camera được gán.
function updateZones(zones) {
  const box = $("zones");
  if (!box) return;
  box.hidden = !zones.length;
  box.replaceChildren(...zones.map((z) => {
    const el = document.createElement("div");
    el.className = "zone" + (z.violators > 0 ? " bad" : "") + (z.linked ? "" : " unlinked");
    const name = document.createElement("b");
    name.textContent = z.zone;
    const nums = document.createElement("span");
    nums.className = "zone-nums";
    nums.textContent = `${z.persons} người · ${z.violators} vi phạm`;
    const cams = document.createElement("small");
    cams.textContent = `${z.online}/${z.cameras} camera`;
    el.append(name, nums, cams);
    el.title = z.linked ? "" : "Camera chưa có Mã ERP, hoặc mã chưa được gán khu vực ở trang Khu vực của ERP";
    return el;
  }));
}

// ---------------------------------------------------------------- lightbox
function openLightbox(cam) {
  $("lightbox-title").textContent = cam.name;
  $("lightbox-img").src = "/stream/" + cam.index + "?fs=1";
  $("lightbox").hidden = false;
}
$("lightbox-close").addEventListener("click", () => {
  $("lightbox").hidden = true;
  $("lightbox-img").src = "";          // ngắt stream phụ
});

// ---------------------------------------------------------------- cảnh báo giọng nói AI
// File mp3 cảnh báo sinh sẵn bằng neural TTS vi-VN, đóng gói trong static/audio/.
// Fallback: Web Speech API nếu thiếu file. Nút 🔊/🔇 trên topbar tắt toàn bộ.
const VOICE_FILES = {
  missing_helmet: "/static/audio/alert_helmet.mp3",
  missing_vest: "/static/audio/alert_vest.mp3",
  missing_both: "/static/audio/alert_both.mp3",
};
const VOICE_TEXT = {
  missing_helmet: "Cảnh báo! Có người không đội mũ bảo hộ!",
  missing_vest: "Cảnh báo! Có người không mặc áo bảo hộ!",
  missing_both: "Cảnh báo nghiêm trọng! Có người không đội mũ và không mặc áo bảo hộ!",
};
const VOICE_GAP_MS = 5000;            // cùng loại vi phạm: không lặp câu nói trong 5s
let soundOn = localStorage.getItem("steelsight-sound") !== "off";
let lastVoiceAt = {};
let gestureToastShown = false;
const voicePlayer = new Audio();
voicePlayer.preload = "auto";

function renderSoundBtn() {
  const b = $("sound-toggle");
  b.textContent = soundOn ? "🔊" : "🔇";
  b.classList.toggle("muted", !soundOn);
  b.title = soundOn ? "Đang bật âm thanh cảnh báo AI — bấm để tắt"
                    : "Đã tắt âm — bấm để bật lại";
}
$("sound-toggle").addEventListener("click", () => {
  soundOn = !soundOn;
  localStorage.setItem("steelsight-sound", soundOn ? "on" : "off");
  if (!soundOn) {
    voicePlayer.pause();
    window.speechSynthesis?.cancel();
  } else {
    // Cú click này đồng thời "mở khoá" autoplay của trình duyệt.
    voicePlayer.src = VOICE_FILES.missing_helmet;
    voicePlayer.play().then(() => { voicePlayer.pause(); voicePlayer.currentTime = 0; }).catch(() => {});
    toast("Đã bật âm thanh cảnh báo AI.", "ok");
  }
  renderSoundBtn();
});
renderSoundBtn();

function speakFallback(type) {
  if (!("speechSynthesis" in window)) return;
  const u = new SpeechSynthesisUtterance(VOICE_TEXT[type] || "Cảnh báo vi phạm an toàn!");
  u.lang = "vi-VN";
  speechSynthesis.speak(u);
}

function voiceAlert(v) {
  // Loa máy chủ đã đọc câu cảnh báo có tên/số áo -> trình duyệt không đọc chồng lên.
  if (v.spoken) return;
  if (!soundOn || !VOICE_FILES[v.type]) return;
  const now = Date.now();
  if (now - (lastVoiceAt[v.type] || 0) < VOICE_GAP_MS) return;
  // Đang nói dở: chỉ vi phạm NGHIÊM TRỌNG mới được chen ngang.
  if (!voicePlayer.paused && !voicePlayer.ended && v.severity !== "critical") return;
  lastVoiceAt[v.type] = now;
  voicePlayer.src = VOICE_FILES[v.type];
  voicePlayer.play().catch((err) => {
    if (err && err.name === "NotAllowedError") {
      // Trình duyệt chặn autoplay khi chưa có tương tác — nhắc 1 lần.
      if (!gestureToastShown) {
        gestureToastShown = true;
        toast("Bấm vào nút 🔊 (góc phải) một lần để bật âm thanh cảnh báo.", "danger");
      }
    } else {
      speakFallback(v.type);  // thiếu file mp3 -> đọc bằng giọng hệ thống
    }
  });
}

$("voice-test").addEventListener("click", () => {
  if (!soundOn) { toast("Âm thanh đang tắt — bấm 🔊 trên thanh tiêu đề để bật.", "danger"); return; }
  voicePlayer.src = VOICE_FILES.missing_helmet;
  voicePlayer.play().catch(() => speakFallback("missing_helmet"));
});

function addViolation(v) {
  const list = $("feed-list");
  list.querySelector(".feed-empty")?.remove();
  const el = document.createElement("div");
  el.className = "vcard" + (v.severity === "critical" ? " critical" : "");
  // Tên chỉ là GỢI Ý (khuôn mặt khớp) — HSE xác nhận người trên ERP.
  const who = v.worker_name ? " · Gợi ý: " + esc(v.worker_name) +
              (v.suggestion_similarity != null ? ` (${Math.round(v.suggestion_similarity * 100)}%)` : "")
            : " · Chưa xác định";
  const place = v.camera ? " · " + esc(v.camera) : "";
  el.innerHTML = `
    ${v.evidence ? `<img src="${v.evidence}" loading="lazy">` : `<div class="ph">⚠</div>`}
    <div>
      <b>${v.label}${who}${place}</b>
      <small>${v.time} · ${Math.round(v.confidence * 100)}%</small>
    </div>`;
  list.prepend(el);
  while (list.children.length > 60) list.lastChild.remove();
  voiceAlert(v);
}
$("feed-clear").addEventListener("click", () => {
  $("feed-list").innerHTML = `<div class="feed-empty">Chưa có vi phạm nào.</div>`;
});

// ---------------------------------------------------------------- KPI + snapshot
function applySnapshot(s) {
  snapshot = s;
  buildCameras(s.cameras);

  const k = s.kpi || {};
  const total = Object.values(k).reduce((a, b) => a + b, 0);
  $("kpi-total").textContent = total;
  $("kpi-helmet").textContent = k.missing_helmet || 0;
  $("kpi-vest").textContent = k.missing_vest || 0;

  $("backend-chip").textContent = s.model.ready ? "⚡ " + s.model.backend : "⏳ " + s.model.backend;
  $("device-line").textContent =
    `Thiết bị: ${s.model.backend} · model ${s.model.current} · imgsz ${s.model.imgsz}`;

  const sel = $("model-select");
  const names = s.model.available;
  if (sel.dataset.sig !== JSON.stringify(names)) {
    sel.dataset.sig = JSON.stringify(names);
    sel.innerHTML = names.map((n) => `<option ${n === s.model.current ? "selected" : ""}>${n}</option>`).join("");
  }
  $("export-onnx").disabled = $("export-engine").disabled = s.exporting;
  updateDisk(s.disk);

  // Banner MINH BẠCH: máy con đang báo cáo về máy chủ trung tâm.
  const rep = s.report || {};
  const banner = $("report-banner");
  if (rep.active) {
    banner.hidden = false;
    banner.innerHTML = `📡 Máy này đang báo cáo dữ liệu vi phạm về máy chủ trung tâm: ` +
      `<b>${rep.central_url}</b> &nbsp;·&nbsp; site: <b>${rep.site_name || rep.site_id}</b>` +
      `&nbsp;·&nbsp; đã gửi: <b>${rep.sent || 0}</b>` +
      (rep.send_evidence ? " · kèm ảnh bằng chứng" : " · chỉ metadata") +
      (rep.error ? ` &nbsp;·&nbsp; <span style="color:#ef4444">lỗi: ${rep.error}</span>` : "");
  } else {
    banner.hidden = true;
  }

  // Face ID + số người đang trong công trường (lượt cuối hôm nay ở cổng là "vào")
  const f = s.face_id || {};
  if ($("kpi-checkin")) $("kpi-checkin").textContent = s.on_site || 0;
  updateFaceIdBadge(f);
  updateErpChip(s.erp || {});
}

function erpLabel(e) {
  if (!e.enabled) return ["ERP: tắt", ""];
  if (!e.configured) return ["ERP: thiếu .env", "erp-bad"];
  const ob = e.outbox || {};
  const q = ob.pending_db || 0;
  const failed = ob.failed || 0;
  if (e.state === "online") {
    const txt = "ERP ✓" + (q ? ` · chờ ${q}` : "") + (failed ? ` · lỗi ${failed}` : "");
    return [txt, failed ? "erp-warn" : "erp-ok"];
  }
  return [`ERP: mất kết nối${q ? " · chờ " + q : ""}`, "erp-bad"];
}

function updateErpChip(e) {
  const chip = $("erp-chip");
  if (!chip) return;
  const [txt, cls] = erpLabel(e);
  chip.textContent = txt;
  chip.className = "chip " + cls;
  chip.title = e.error || "Đồng bộ với ERP Steelsight (Supabase)";
  const st = $("erp-status");
  if (st && !$("view-settings").hidden) {
    const ob = e.outbox || {};
    st.textContent = `Trạng thái: ${txt} · CSDL ${e.configured ? "✓" : "✗"} · Storage ${e.storage ? "✓" : "✗"} · ` +
      `${e.cameras || 0} camera trên ERP · ` +
      `đã gửi ${ob.done || 0}` + (e.error ? ` · lỗi: ${e.error}` : "");
  }
}

function updateFaceIdBadge(f) {
  const fBadge = $("faceid-status-badge");
  const fText = $("faceid-status-text");
  const fDetails = $("faceid-details");
  if (!fBadge) return;
  if (f.status === "ready") {
    fBadge.className = "badge ok";
    fBadge.textContent = "InsightFace Ready";
    fText.textContent = `Sẵn sàng · ${f.device || "GPU/CPU"} · ${f.workers || 0} công nhân từ ERP`;
  } else if (f.status === "loading") {
    fBadge.className = "badge warning";
    fBadge.textContent = "Đang nạp...";
    fText.textContent = "Đang khởi tạo model InsightFace (buffalo_l)...";
  } else if (f.status === "error") {
    fBadge.className = "badge critical";
    fBadge.textContent = "Lỗi model";
    fText.textContent = f.error || "Không nạp được model InsightFace.";
  } else {
    fBadge.className = "badge warning";
    fBadge.textContent = "Chưa nạp";
    fText.textContent = "Chờ khởi động hoặc chưa có yêu cầu.";
  }
  if (fDetails) {
    fDetails.textContent = `Model: ${f.model || "buffalo_l"} · ${f.workers || 0} khuôn mặt từ ERP`;
  }
}

// ---------------------------------------------------------------- websocket
function connectWS() {
  const ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws");
  ws.onopen = () => { $("conn-dot").className = "dot on"; $("conn-text").textContent = "Realtime"; };
  ws.onmessage = (m) => {
    const data = JSON.parse(m.data);
    if (data.snapshot) applySnapshot(data.snapshot);
    if (data.stats) updateStats(data.stats);
    if (data.zones) updateZones(data.zones);
    (data.events || []).forEach((e) => {
      if (e.kind === "violation") addViolation(e);
      else if (e.kind === "gate") {
        toast(e.direction === "in" ? `👤 ${e.employee_code} vào công trường`
                                   : `👋 ${e.employee_code} ra khỏi công trường`, "ok");
        if (!$("view-workers").hidden) loadAttendance();
      }
      else if (e.kind === "export") logExport(e);
      else if (e.kind === "system") toast(e.message, "ok");
      else if (e.kind === "alert") toast(e.message, "danger");
    });
  };
  ws.onclose = (ev) => {
    // 1008 = hết phiên -> về "/" để middleware quyết định (chuyển sang đăng nhập).
    if (ev.code === 1008) { location.href = "/"; return; }
    $("conn-dot").className = "dot off"; $("conn-text").textContent = "Mất kết nối — thử lại...";
    setTimeout(connectWS, 2000);
  };
}
connectWS();

// ---------------------------------------------------------------- model switch
$("model-apply").addEventListener("click", async () => {
  const name = $("model-select").value;
  toast("Đang chuyển sang " + name + "...");
  await fetch("/api/model", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) });
});

// ---------------------------------------------------------------- settings
function fillSettings() {
  if (!snapshot) return;
  const st = snapshot.settings;
  $("conf-slider").value = Math.round(st.confidence_threshold * 100);
  $("conf-val").textContent = Math.round(st.confidence_threshold * 100) + "%";
  document.querySelectorAll("#imgsz-seg button").forEach((b) =>
    b.classList.toggle("on", +b.dataset.v === st.detect_imgsz));
  $("sw-alarm").checked = st.alarm_sound;
  $("sw-evidence").checked = st.save_evidence;
  $("sw-early-warn").checked = !!st.early_warning_enabled;
  $("early-warn-sec").value = st.early_warning_seconds ?? 1.5;
  $("helmet-sec").value = st.helmet_missing_seconds;
  $("vest-sec").value = st.vest_missing_seconds;
  $("vest-show-sec").value = st.vest_display_seconds ?? 1;
  $("cooldown-sec").value = st.violation_cooldown_seconds;
  // Đồng bộ ERP
  $("sw-erp").checked = !!st.erp_sync_enabled;
  $("site-tz").value = st.site_time_zone || "";
  $("scanner-identify-sec").value = st.scanner_identify_seconds ?? 3;
  $("scanner-toggle-sec").value = st.scanner_toggle_seconds ?? 300;
  updateErpChip(snapshot.erp || {});
  loadErpFailures();
  $("scan-user").value ||= "admin";

  // Face ID settings
  if ($("sw-faceid")) $("sw-faceid").checked = st.face_id_enabled ?? true;
  if ($("face-match-slider")) {
    const matchVal = Math.round((st.face_match_threshold ?? 0.45) * 100);
    $("face-match-slider").value = matchVal;
    if ($("face-match-val")) $("face-match-val").textContent = matchVal + "%";
  }

  // Lưu trữ & ổ đĩa
  $("retention-days").value = st.evidence_retention_days;
  $("disk-min").value = st.disk_min_free_gb;
  updateDisk(snapshot.disk);

  // Báo cáo hằng ngày + email
  $("sw-daily-report").checked = st.daily_report_enabled;
  $("report-hour").value = st.daily_report_hour;
  $("sw-embed").checked = st.report_embed_evidence;
  $("sw-email").checked = st.report_email_enabled;
  $("smtp-host").value = st.smtp_host || "";
  $("smtp-port").value = st.smtp_port || 587;
  $("smtp-user").value = st.smtp_user || "";
  $("smtp-pass").placeholder = st.smtp_password_set ? "•••••• (đã lưu — để trống nếu không đổi)" : "Mật khẩu ứng dụng";
  $("email-from").value = st.report_email_from || "";
  $("email-to").value = st.report_email_to || "";
  $("sw-smtp-tls").checked = st.smtp_use_tls;

  loadCameraList();
  loadReports();
  markSettingsSaved();
}

// ---------------------------------------------------------------- cài đặt: danh mục + thay đổi chưa lưu
// Camera (thêm / xoá / lưu từng camera) áp dụng ngay -> không tính là "chưa lưu".
const SET_UNTRACKED = new Set(["cameras"]);
let settingsBaseline = {};

function settingsFields() {
  const out = [];
  document.querySelectorAll(".set-panels section[data-cat]").forEach((sec) => {
    if (SET_UNTRACKED.has(sec.dataset.cat)) return;
    sec.querySelectorAll("input[id], select[id]").forEach((el) => out.push([sec.dataset.cat, el]));
  });
  return out;
}
function fieldValue(el) {
  return el.type === "checkbox" ? el.checked : String(el.value);
}
function readSettingsForm() {
  const v = {};
  settingsFields().forEach(([, el]) => (v[el.id] = fieldValue(el)));
  const seg = document.querySelector("#imgsz-seg button.on");
  v["imgsz-seg"] = seg ? seg.dataset.v : "";
  return v;
}
function settingsDiff() {
  const now = readSettingsForm();
  const perCat = {};
  settingsFields().forEach(([cat, el]) => {
    if (now[el.id] !== settingsBaseline[el.id]) perCat[cat] = (perCat[cat] || 0) + 1;
  });
  if (now["imgsz-seg"] !== settingsBaseline["imgsz-seg"]) perCat.detect = (perCat.detect || 0) + 1;
  return perCat;
}
function settingsDirtyCount() {
  return Object.values(settingsDiff()).reduce((a, b) => a + b, 0);
}
function updateSettingsDirty() {
  const perCat = settingsDiff();
  const n = Object.values(perCat).reduce((a, b) => a + b, 0);
  document.querySelectorAll("#set-nav button").forEach((b) => {
    b.classList.toggle("dirty", !!perCat[b.dataset.cat]);
    b.title = perCat[b.dataset.cat] ? `${perCat[b.dataset.cat]} thay đổi chưa lưu` : "";
  });
  $("save-bar").classList.toggle("dirty", n > 0);
  $("save-msg").textContent = n > 0
    ? `${n} thay đổi chưa lưu — bấm “Lưu & áp dụng” để áp dụng`
    : "Đã lưu";
  $("settings-save").disabled = n === 0;
  $("settings-revert").disabled = n === 0;
}
function markSettingsSaved() {
  settingsBaseline = readSettingsForm();
  updateSettingsDirty();
}
function showSettingsCat(cat) {
  document.querySelectorAll("#set-nav button").forEach((b) => {
    const on = b.dataset.cat === cat;
    b.classList.toggle("on", on);
    if (on) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current");
  });
  document.querySelectorAll(".set-panels section[data-cat]").forEach((sec) =>
    (sec.hidden = sec.dataset.cat !== cat));
  try { localStorage.setItem("ss-settings-cat", cat); } catch { /* bộ nhớ trình duyệt bị chặn */ }
}
document.querySelectorAll("#set-nav button").forEach((b) =>
  b.addEventListener("click", () => { showSettingsCat(b.dataset.cat); window.scrollTo({ top: 0 }); }));
(() => {
  let cat = "detect";
  try { cat = localStorage.getItem("ss-settings-cat") || cat; } catch { /* mặc định */ }
  if (!document.querySelector(`#set-nav button[data-cat="${CSS.escape(cat)}"]`)) cat = "detect";
  showSettingsCat(cat);
})();
markSettingsSaved();
document.querySelector(".set-panels").addEventListener("input", updateSettingsDirty);
document.querySelector(".set-panels").addEventListener("change", updateSettingsDirty);
$("settings-revert").addEventListener("click", () => {
  fillSettings();
  toast("Đã hoàn tác các thay đổi chưa lưu.");
});
window.addEventListener("beforeunload", (e) => {
  if (!$("view-settings").hidden && settingsDirtyCount() > 0) { e.preventDefault(); e.returnValue = ""; }
});

function updateDisk(d) {
  if (!d) return;
  const el = $("disk-status");
  if (!el) return;
  if (d.free_gb == null) { el.textContent = "Dung lượng: không đọc được."; return; }
  el.textContent = `Dung lượng còn trống: ${d.free_gb} / ${d.total_gb} GB`;
  el.style.color = d.low ? "var(--danger)" : "";
  if (d.low) el.textContent += "  ⚠️ sắp đầy!";
}
$("conf-slider").addEventListener("input", (e) => $("conf-val").textContent = e.target.value + "%");
if ($("face-match-slider")) {
  $("face-match-slider").addEventListener("input", (e) => $("face-match-val").textContent = e.target.value + "%");
}
document.querySelectorAll("#imgsz-seg button").forEach((b) =>
  b.addEventListener("click", () => {
    document.querySelectorAll("#imgsz-seg button").forEach((x) => x.classList.toggle("on", x === b));
    updateSettingsDirty();
  }));

// imgsz đang chọn; không nút nào khớp (vd settings.json có giá trị lạ) -> giữ giá trị hiện tại.
function selectedImgsz() {
  const b = document.querySelector("#imgsz-seg button.on");
  return b ? +b.dataset.v : (snapshot?.settings?.detect_imgsz ?? 320);
}
$("settings-save").addEventListener("click", async () => {
  try { await saveSettings(); }
  catch (e) { toast("Lưu cài đặt thất bại: " + e, "danger"); }
});
async function saveSettings() {
  const body = {
    confidence_threshold: +$("conf-slider").value / 100,
    early_warning_enabled: $("sw-early-warn").checked,
    early_warning_seconds: +$("early-warn-sec").value || 1.5,
    helmet_missing_seconds: +$("helmet-sec").value || 10,
    vest_missing_seconds: +$("vest-sec").value || 3,
    vest_display_seconds: Math.min(10, Math.max(0.2, +$("vest-show-sec").value || 1)),
    violation_cooldown_seconds: +$("cooldown-sec").value || 60,
    // Đồng bộ ERP (bí mật chỉ đặt trong .env)
    erp_sync_enabled: $("sw-erp").checked,
    site_time_zone: $("site-tz").value.trim() || "Asia/Ho_Chi_Minh",
    scanner_identify_seconds: Math.min(15, Math.max(0, +$("scanner-identify-sec").value || 0)),
    scanner_toggle_seconds: Math.min(14400, Math.max(5, +$("scanner-toggle-sec").value || 300)),
    alarm_sound: $("sw-alarm").checked,
    save_evidence: $("sw-evidence").checked,
    // Face ID
    face_id_enabled: $("sw-faceid") ? $("sw-faceid").checked : true,
    face_match_threshold: $("face-match-slider") ? +$("face-match-slider").value / 100 : 0.45,
    // lưu trữ & ổ đĩa
    evidence_retention_days: +$("retention-days").value || 0,
    disk_min_free_gb: +$("disk-min").value || 5,
    // báo cáo hằng ngày + email
    daily_report_enabled: $("sw-daily-report").checked,
    daily_report_hour: Math.min(23, Math.max(0, +$("report-hour").value || 0)),
    report_embed_evidence: $("sw-embed").checked,
    report_email_enabled: $("sw-email").checked,
    smtp_host: $("smtp-host").value.trim(),
    smtp_port: +$("smtp-port").value || 587,
    smtp_user: $("smtp-user").value.trim(),
    smtp_use_tls: $("sw-smtp-tls").checked,
    report_email_from: $("email-from").value.trim(),
    report_email_to: $("email-to").value.trim(),
  };
  const pw = $("smtp-pass").value.trim(); if (pw) body.smtp_password = pw;
  // Chỉ gửi imgsz khi đổi thật: server nạp lại model mỗi lần nhận khoá này.
  const imgsz = selectedImgsz();
  if (imgsz !== snapshot?.settings?.detect_imgsz) body.detect_imgsz = imgsz;
  const r = await postSettings(body);
  if (!r) return;
  $("smtp-pass").value = "";
  markSettingsSaved();
  toast("Đã lưu & áp dụng cài đặt.", "ok");
}

// Gửi cài đặt; báo lỗi thật thay vì luôn hiện "đã lưu". Trả settings mới hoặc null.
async function postSettings(body) {
  try {
    const res = await fetch("/api/settings", { method: "POST",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const r = await res.json().catch(() => ({}));
    if (!res.ok || !r.ok) {
      toast("Lưu cài đặt thất bại: " + (r.error || ("HTTP " + res.status)), "danger");
      return null;
    }
    if (snapshot && r.settings) snapshot.settings = { ...snapshot.settings, ...r.settings };
    return r.settings || {};
  } catch (e) {
    toast("Lưu cài đặt thất bại: " + e, "danger");
    return null;
  }
}


// ---------------------------------------------------------------- báo cáo
async function loadReports() {
  let items = [];
  try { items = (await (await fetch("/api/reports")).json()).reports || []; } catch { return; }
  $("reports-list").innerHTML = items.length ? items.map((f) => `
    <div class="cam-row">
      <div><b>${f.name}</b><small class="muted">${f.size_kb} KB</small></div>
      <a class="btn btn-ghost btn-sm" href="/api/reports/download?name=${encodeURIComponent(f.name)}">Tải về</a>
    </div>`).join("")
    : `<p class="muted">Chưa có báo cáo nào.</p>`;
}

$("report-run").addEventListener("click", async () => {
  $("report-run-status").textContent = "Đang xuất báo cáo…";
  $("report-run").disabled = true;
  try {
    const r = await (await fetch("/api/report/run", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })).json();
    $("report-run-status").textContent = r.ok ? "✅ " + r.message : "❌ " + (r.message || "Lỗi xuất báo cáo.");
    loadReports();
  } catch { $("report-run-status").textContent = "❌ Lỗi xuất báo cáo."; }
  finally { $("report-run").disabled = false; }
});

// ---------------------------------------------------------------- export
function logExport(e) {
  const log = $("export-log");
  log.hidden = false;
  log.textContent += e.message + "\n";
  log.scrollTop = log.scrollHeight;
  if (e.done) toast(e.message, e.ok ? "ok" : "danger");
}
["onnx", "engine"].forEach((fmt) =>
  $("export-" + fmt).addEventListener("click", async () => {
    $("export-log").hidden = false;
    $("export-log").textContent = "";
    const r = await fetch("/api/export", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ format: fmt }) });
    const j = await r.json();
    if (j.busy) toast("Đang có tiến trình xuất khác chạy.", "danger");
  }));

// ---------------------------------------------------------------- IP scan
$("scan-run").addEventListener("click", async () => {
  setStatus("scan-status", "Đang quét mạng... (5–15 giây)");
  $("scan-run").disabled = true;
  $("scan-results").innerHTML = "";
  $("scan-add").hidden = true;
  try {
    const r = await postJSON("/api/scan", {
      user: $("scan-user").value, password: $("scan-pass").value,
      port: +$("scan-port").value || 554, path: $("scan-path").value,
    });
    scanFound = r.cameras || [];
    setStatus("scan-status", scanFound.length
      ? `Tìm thấy ${scanFound.length} camera.`
      : "Không tìm thấy camera nào — kiểm tra user/mật khẩu, hoặc máy và camera có cùng mạng không.");
    $("scan-results").innerHTML = scanFound.map((c, i) => `
      <label class="scan-item"><input type="checkbox" data-i="${i}" checked>
        <div><b>${esc(c.name)}</b> (${esc(c.ip || "?")})<small class="muted">${esc(c.source)}</small></div>
      </label>`).join("");
    $("scan-add").hidden = scanFound.length === 0;
  } catch (e) {
    setStatus("scan-status", "❌ " + e.message, "danger");
  } finally {
    $("scan-run").disabled = false;
  }
});
$("scan-add").addEventListener("click", async () => {
  const add = [...document.querySelectorAll("#scan-results input:checked")]
    .map((cb) => scanFound[+cb.dataset.i]);
  if (!add.length) { setStatus("scan-status", "❌ Chưa chọn camera nào.", "danger"); return; }
  await addCameras(add, $("scan-add"), "scan-status");
});

// ---------------------------------------------------------------- quản lý camera
let camKind = "ip";
document.querySelectorAll("#cam-kind button").forEach((b) =>
  b.addEventListener("click", () => {
    camKind = b.dataset.v;
    document.querySelectorAll("#cam-kind button").forEach((x) => x.classList.toggle("on", x === b));
    document.querySelectorAll(".cam-fields").forEach((f) => (f.hidden = f.dataset.kind !== camKind));
    $("cam-add-status").textContent = "";
  }));

function camSpecFromForm() {
  const name = $("cam-name").value.trim();
  if (camKind === "webcam") return { kind: "webcam", name, index: +$("cam-index").value || 0 };
  if (camKind === "url") return { kind: "url", name, url: $("cam-url").value.trim() };
  if (camKind === "nvr") return {
    kind: "nvr", name,
    ip: $("nvr-ip").value.trim(), user: $("nvr-user").value.trim(),
    password: $("nvr-pass").value, port: +$("nvr-port").value || 554,
    channels: +$("nvr-channels").value || 8, stream: $("nvr-stream").value,
  };
  return {
    kind: "ip", name,
    ip: $("cam-ip").value.trim(), user: $("cam-user").value.trim(),
    password: $("cam-pass").value, port: +$("cam-port").value || 554,
    path: $("cam-path").value.trim(),
  };
}

let camList = [];
function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
}

async function loadCameraList() {
  let cams = [];
  try { cams = (await (await fetch("/api/cameras")).json()).cameras || []; } catch { return; }
  camList = cams;
  $("cam-list").innerHTML = cams.length ? cams.map((c, i) => {
    const key = esc(c.id || c.source);
    const gate = c.role === "gate";
    const scanner = c.role === "scanner";
    const lineTxt = gate ? (c.gate_line ? "✓ đã vẽ vạch" : "⚠ chưa vẽ vạch")
      : scanner ? "quét lần 1 = vào, lần sau = ra" : "";
    const known = c.code ? (c.erp_known ? `✓ khu vực: ${esc(c.zone || "—")}` : "⚠ chưa thấy trên ERP") : "⚠ thiếu mã";
    return `
    <div class="cam-row" style="flex-wrap:wrap">
      <div style="flex:1;min-width:220px">
        <input class="cam-name" data-name="${key}" data-was="${esc(c.name || "")}" value="${esc(c.name || "")}"
               maxlength="100" placeholder="Tên camera" aria-label="Tên camera">
        <small class="muted">${esc(c.source)}</small>
        <div class="cam-erp">
          <select class="select sm" data-role="${key}" data-was="${esc(c.role || "zone")}">
            <option value="zone" ${gate || scanner ? "" : "selected"}>Khu vực</option>
            <option value="scanner" ${scanner ? "selected" : ""}>Máy quét khuôn mặt</option>
            ${gate ? `<option value="gate" selected>Cổng (vạch vào/ra, cũ)</option>` : ""}
          </select>
          <input data-code="${key}" data-was="${esc(c.code || "")}" value="${esc(c.code || "")}" placeholder="Mã ERP, vd CAM-B2">
          ${gate ? `<button class="btn btn-primary btn-sm" data-line="${i}">Vạch cổng</button>` : ""}
          <small class="muted">${known}${lineTxt ? " · " + lineTxt : ""}</small>
        </div>
      </div>
      <button class="btn btn-danger btn-sm" data-key="${key}">Xoá</button>
    </div>`;
  }).join("")
    : `<p class="muted">Chưa có camera nào. Thêm bên dưới.</p>`;
  $("cam-save").hidden = !cams.length;
  $("cam-list").querySelectorAll("select[data-role], input[data-code], input[data-name]").forEach((el) =>
    el.addEventListener(el.tagName === "SELECT" ? "change" : "input", updateCamSave));
  updateCamSave();
  $("cam-list").querySelectorAll("button[data-line]").forEach((b) =>
    b.addEventListener("click", () => openGateModal(camList[+b.dataset.line], +b.dataset.line)));
  $("cam-list").querySelectorAll("button[data-key]").forEach((b) =>
    b.addEventListener("click", async () => {
      b.disabled = true;
      b.textContent = "Đang xoá…";
      try {
        const r = await postJSON("/api/cameras", { remove: b.dataset.key });
        toast(r.removed ? "Đã xoá camera — engine khởi động lại."
                        : "Camera này đã không còn trong danh sách.", r.removed ? "ok" : "");
        camsBuilt = "";
        loadCameraList();
      } catch (e) {
        toast("Không xoá được camera: " + e.message, "danger");
        b.disabled = false;
        b.textContent = "Xoá";
      }
    }));
}

// Loại / mã ERP đã sửa mà chưa lưu, của mọi camera trong danh sách.
function camChanges() {
  return [...$("cam-list").querySelectorAll("select[data-role]")].map((sel) => {
    const key = sel.dataset.role;
    const input = $("cam-list").querySelector(`input[data-code="${CSS.escape(key)}"]`);
    const code = input.value.trim();
    const nameInput = $("cam-list").querySelector(`input[data-name="${CSS.escape(key)}"]`);
    const name = nameInput.value.trim() || nameInput.dataset.was;     // để trống = giữ tên cũ
    const changed = sel.value !== sel.dataset.was || code !== input.dataset.was || name !== nameInput.dataset.was;
    return changed ? { id: key, name, role: sel.value, code } : null;
  }).filter(Boolean);
}

function updateCamSave() {
  const n = camChanges().length;
  const b = $("cam-save");
  b.disabled = !n;
  b.textContent = n ? `Lưu camera (${n} thay đổi)` : "Lưu camera";
}

// Một nút lưu cho cả danh sách: lưu mọi thay đổi cùng lúc, engine chỉ khởi động lại một lần.
async function saveCameraChanges() {
  const cameras = camChanges();
  if (!cameras.length) return;
  const b = $("cam-save");
  b.disabled = true;
  b.textContent = "Đang lưu…";
  try {
    await postJSON("/api/cameras/config", { cameras });
    toast(`Đã lưu ${cameras.length} camera — engine khởi động lại.`, "ok");
    camsBuilt = "";
  } catch (e) {
    toast("Không lưu được camera: " + e.message, "danger");
  }
  loadCameraList();
}

// POST JSON và luôn trả lỗi đọc được: mạng hỏng, phiên hết hạn (401), lỗi máy chủ.
async function postJSON(url, body) {
  let res;
  try {
    res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch {
    throw new Error("Không kết nối được tới SteelSight — ứng dụng có đang chạy không?");
  }
  let data = null;
  try { data = await res.json(); } catch { /* không phải JSON */ }
  if (res.status === 401 && data?.error === "launch_token_required")
    throw new Error("Phiên đã hết hạn — hãy đóng cửa sổ này và mở lại SteelSight.");
  if (!res.ok || !data || data.ok === false)
    throw new Error(data?.error || `Lỗi máy chủ (HTTP ${res.status}).`);
  return data;
}

function setStatus(id, msg, kind = "") {
  const el = $(id);
  el.textContent = msg;
  el.className = kind === "danger" ? "status-err" : "muted";
}
const camStatus = (msg, kind) => setStatus("cam-add-status", msg, kind);

// Kiểm tra form trước khi gửi -> báo ngay ô còn thiếu.
function camSpecProblem(spec) {
  if (spec.kind === "url") {
    if (!spec.url) return "Nhập địa chỉ RTSP.";
    if (!/^(rtsp|rtsps|rtmp|https?):\/\//i.test(spec.url)) return "Địa chỉ phải bắt đầu bằng rtsp:// (hoặc rtmp://, http://).";
  }
  if ((spec.kind === "ip" || spec.kind === "nvr") && !spec.ip) return "Nhập địa chỉ IP.";
  return "";
}

async function nvrChannels(spec) {
  camStatus("Đang dò các kênh của đầu ghi… (5–15 giây)");
  return (await postJSON("/api/nvr/channels", spec)).cameras || [];
}

$("cam-save").addEventListener("click", saveCameraChanges);

$("cam-test").addEventListener("click", async () => {
  const spec = camSpecFromForm();
  const problem = camSpecProblem(spec);
  if (problem) { camStatus("❌ " + problem, "danger"); return; }
  $("cam-test").disabled = true;
  try {
    if (spec.kind === "nvr") {
      const cams = await nvrChannels(spec);
      if (cams.length) camStatus(`✅ ${cams.length} kênh có hình: ${cams.map((c) => "CH" + c.channel).join(", ")}`);
      else camStatus("❌ Không kênh nào có hình — kiểm tra IP/tài khoản đầu ghi, hoặc bật RTSP trên NVR.", "danger");
      return;
    }
    camStatus("Đang kiểm tra kết nối… (vài giây)");
    // /api/cameras/test trả ok:false khi không mở được camera -> không phải lỗi máy chủ.
    let r;
    try { r = await postJSON("/api/cameras/test", spec); }
    catch (e) { if (/^Phiên|^Không kết nối được tới/.test(e.message)) throw e; r = { ok: false }; }
    if (r.ok) camStatus("✅ Kết nối được!");
    else camStatus("❌ Không kết nối được — kiểm tra IP/tài khoản/đường dẫn.", "danger");
  } catch (e) {
    camStatus("❌ " + e.message, "danger");
  } finally {
    $("cam-test").disabled = false;
  }
});

const SKIP_REASON = { duplicate: "đã có trong danh sách", invalid: "thiếu thông tin nguồn" };

// Gửi danh sách camera cần thêm, báo kết quả vào ô trạng thái `statusId`. Trả true nếu thêm được.
async function addCameras(add, btn, statusId) {
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Đang thêm…";
  setStatus(statusId, "Đang lưu và khởi động lại engine… (vài giây)");
  try {
    const r = await postJSON("/api/cameras", { add });
    const skipped = (r.skipped || []).map((s) => `${s.name || "Camera"} (${SKIP_REASON[s.reason] || s.reason})`);
    if (!r.added) {
      setStatus(statusId, "❌ Không thêm được: " + (skipped.join(", ") || "không có camera hợp lệ."), "danger");
      return false;
    }
    toast(`Đã thêm ${r.added} camera — engine khởi động lại.`, "ok");
    setStatus(statusId, skipped.length ? "⚠ Bỏ qua: " + skipped.join(", ") : "");
    camsBuilt = "";
    loadCameraList();
    return true;
  } catch (e) {
    setStatus(statusId, "❌ " + e.message, "danger");
    toast(e.message, "danger");
    return false;
  } finally {
    btn.disabled = false;
    btn.textContent = label;
  }
}

$("cam-add").addEventListener("click", async () => {
  const spec = camSpecFromForm();
  const problem = camSpecProblem(spec);
  if (problem) { camStatus("❌ " + problem, "danger"); return; }
  let add = [spec];
  if (spec.kind === "nvr") {
    $("cam-add").disabled = true;
    try { add = await nvrChannels(spec); }
    catch (e) { camStatus("❌ " + e.message, "danger"); return; }
    finally { $("cam-add").disabled = false; }
    if (!add.length) { camStatus("❌ Không kênh nào có hình để thêm.", "danger"); return; }
  }
  if (await addCameras(add, $("cam-add"), "cam-add-status"))
    ["cam-name", "cam-ip", "cam-pass", "cam-url", "nvr-pass"].forEach((id) => ($(id).value = ""));
});

// ---------------------------------------------------------------- history
async function loadHistory() {
  const r = await fetch("/api/violations?limit=200");
  const rows = (await r.json()).violations;
  $("history-list").innerHTML = rows.length ? rows.map((v) => `
    <div class="hcard">
      ${v.evidence ? `<img src="${v.evidence}" loading="lazy">` : `<div class="ph" style="width:58px">⚠</div>`}
      <span class="badge ${v.severity}">${v.severity === "critical" ? "NGHIÊM TRỌNG" : "Cảnh báo"}</span>
      <div style="flex:1">
        <b>${TYPE_LABEL[v.type] || v.type} · ${v.worker_name ? "Gợi ý: " + esc(v.worker_name) : "Chưa xác định"}${v.location ? " · " + esc(v.location) : ""}</b>
        <small class="muted" style="display:block">
          ${String(v.ts).replace("T", " ").slice(0, 19)} ·
          ${Math.round((v.confidence || 0) * 100)}%
        </small>
      </div>
    </div>`).join("")
    : `<p class="muted">Chưa có vi phạm nào được ghi.</p>`;
}
$("history-refresh").addEventListener("click", loadHistory);
$("history-clear").addEventListener("click", async () => {
  if (!confirm("Xoá TOÀN BỘ lịch sử vi phạm trên máy này? (Không xoá dữ liệu đã gửi lên ERP.)")) return;
  await fetch("/api/violations", { method: "DELETE" });
  loadHistory();
});

// ---------------------------------------------------------------- toast
function toast(msg, kind = "") {
  const el = document.createElement("div");
  el.className = "toast " + kind;
  el.textContent = msg;
  $("toasts").appendChild(el);
  setTimeout(() => el.remove(), 4500);
}

// ---------------------------------------------------------------- CÔNG NHÂN & CỔNG
async function loadWorkers() {
  try {
    const res = await (await fetch("/api/workers")).json();
    const list = res.workers || [];
    $("workers-count").textContent = list.length;
    const el = $("worker-list");
    if (!list.length) {
      el.innerHTML = `<p class="muted" style="padding:16px 0;text-align:center">Chưa có khuôn mặt nào từ ERP.<br>
        Đăng ký ảnh khuôn mặt cho công nhân trên ERP, rồi bật đồng bộ ERP.</p>`;
      return;
    }
    el.innerHTML = list.map((w) => `
      <div class="wcard">
        <div class="wcard-avatar" style="display:grid;place-items:center;font-size:20px">👤</div>
        <div class="wcard-info">
          <div class="wcard-name">${esc(w.name)}</div>
          <div class="wcard-id">ERP #${w.user_id}</div>
        </div>
      </div>`).join("");
  } catch (err) {
    console.error("Lỗi nạp danh sách công nhân:", err);
  }
}

function localDay() {
  const d = new Date();
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

async function loadAttendance(day) {
  const picker = $("att-date-picker");
  if (picker && !picker.value) picker.value = localDay();
  const targetDay = day || (picker ? picker.value : "");
  try {
    const res = await (await fetch(`/api/attendance?day=${encodeURIComponent(targetDay)}`)).json();
    const list = (res.events || []).slice().reverse();
    $("att-count").textContent = list.length;
    const tbody = $("att-tbody");
    if (!list.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="muted" style="text-align:center;padding:24px">Không có lượt qua cổng nào ngày ${targetDay}.</td></tr>`;
      return;
    }
    tbody.innerHTML = list.map((r) => {
      const timeStr = String(r.ts || "").slice(11, 19);
      const snap = r.snapshot_url
        ? `<img src="${r.snapshot_url}" class="att-snap" onclick="openImgViewer('${r.snapshot_url}', '${esc(r.employee_code)} - ${timeStr}')">`
        : `<div class="att-snap" style="display:grid;place-items:center;font-size:16px">👤</div>`;
      const dir = r.direction === "in" ? `<span class="dir-in">VÀO</span>` : `<span class="dir-out">RA</span>`;
      return `<tr>
          <td>${snap}</td>
          <td><b>${esc(r.employee_code || r.user_id)}</b><br><small class="muted">ERP #${r.user_id}</small></td>
          <td><b>${timeStr}</b></td>
          <td>${dir}</td>
          <td>${esc(r.camera || "—")}</td>
          <td><small class="muted">${esc(r.note || "")}</small></td>
        </tr>`;
    }).join("");
  } catch (err) {
    console.error("Lỗi nạp nhật ký cổng:", err);
  }
}

window.openImgViewer = function(url, title) {
  $("lightbox-title").textContent = title || "Ảnh chụp";
  $("lightbox-img").src = url;
  $("lightbox").hidden = false;
};

$("att-date-picker").addEventListener("change", (e) => loadAttendance(e.target.value));
$("workers-refresh").addEventListener("click", () => {
  loadWorkers();
  loadAttendance();
  toast("Đã làm mới dữ liệu.", "ok");
});

// ---------------------------------------------------------------- ĐỒNG BỘ ERP
async function loadErpFailures() {
  try {
    const r = await (await fetch("/api/erp/status")).json();
    const f = r.failures || [];
    $("erp-failures").innerHTML = f.length ? `<small class="muted">Sự kiện bị ERP từ chối gần đây:</small>` +
      f.map((x) => `<div class="cam-row"><div><b>${esc(x.kind)}</b>
        <small class="muted">${esc(String(x.created_at || "").replace("T", " ").slice(0, 19))} · ${esc(x.error)}</small></div></div>`).join("")
      : "";
  } catch { /* bỏ qua */ }
}
$("erp-refresh").addEventListener("click", async () => {
  const r = await (await fetch("/api/erp/refresh", { method: "POST" })).json().catch(() => ({}));
  if (!r.ok) { $("erp-action-status").textContent = "❌ " + (r.error || "Không nạp lại được."); return; }
  $("erp-action-status").textContent = "Đang nạp lại camera, áo, khuôn mặt từ ERP…";
  setTimeout(() => { loadCameraList(); $("erp-action-status").textContent = ""; }, 3000);
});
$("erp-retry").addEventListener("click", async () => {
  const r = await (await fetch("/api/erp/retry", { method: "POST" })).json();
  $("erp-action-status").textContent = `Đã đưa ${r.requeued || 0} sự kiện vào hàng đợi gửi lại.`;
  loadErpFailures();
});

async function clearErp(what, question) {
  if (!confirm(question)) return;
  const r = await (await fetch("/api/erp/clear", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ what }),
  })).json().catch(() => ({}));
  $("erp-action-status").textContent = r.ok
    ? `Đã xoá ${r.cleared} sự kiện khỏi hàng đợi ERP (lịch sử vi phạm trên máy vẫn còn).`
    : "❌ " + (r.error || "Không xoá được.");
  loadErpFailures();
}
$("erp-clear-failed").addEventListener("click", () => clearErp("failed",
  "Xoá mọi sự kiện bị ERP từ chối? Chúng sẽ không được gửi lại. Lịch sử vi phạm trên máy vẫn giữ."));
$("erp-clear-pending").addEventListener("click", () => clearErp("pending_violations",
  "Xoá mọi VI PHẠM đang chờ gửi lên ERP? Chấm công và gắn áo đang chờ vẫn được giữ và gửi bình thường."));

// ---------------------------------------------------------------- VẠCH CỔNG
// 3 lần bấm: điểm A, điểm B của vạch, rồi 1 điểm phía TRONG công trường (toạ độ 0..1).
let gateCam = null, gatePts = [];
const GATE_HINTS = ["Bấm điểm ĐẦU của vạch cổng.", "Bấm điểm CUỐI của vạch cổng.",
                    "Bấm 1 điểm ở phía TRONG công trường.", "Xong — bấm “Lưu vạch”."];

function openGateModal(cam, index) {
  gateCam = cam;
  gatePts = cam.gate_line ? [cam.gate_line.a, cam.gate_line.b, cam.gate_line.inside] : [];
  $("gate-cam-name").textContent = cam.name || "";
  $("gate-status").textContent = "Đang lấy hình từ camera…";
  const img = $("gate-img");
  img.onload = () => { $("gate-status").textContent = ""; drawGate(); };
  img.onerror = () => { $("gate-status").textContent = "❌ Chưa có hình từ camera này (engine đang chạy?)."; };
  img.src = `/api/cameras/${index}/frame?t=${Date.now()}`;
  $("gate-modal").hidden = false;
  drawGate();
}

function drawGate() {
  const cv = $("gate-canvas"), img = $("gate-img");
  const w = img.clientWidth || 1, h = img.clientHeight || 1;
  cv.width = w; cv.height = h;
  const g = cv.getContext("2d");
  g.clearRect(0, 0, w, h);
  const P = gatePts.map(([x, y]) => [x * w, y * h]);
  if (P.length >= 2) {
    g.strokeStyle = "#facc15"; g.lineWidth = 4;
    g.beginPath(); g.moveTo(...P[0]); g.lineTo(...P[1]); g.stroke();
  }
  P.forEach(([x, y], k) => {
    g.fillStyle = k === 2 ? "#22c55e" : "#facc15";
    g.beginPath(); g.arc(x, y, 7, 0, Math.PI * 2); g.fill();
    g.fillStyle = "#000"; g.font = "bold 11px sans-serif";
    g.fillText(k === 2 ? "TRONG" : (k ? "B" : "A"), x + 10, y - 8);
  });
  $("gate-hint").textContent = GATE_HINTS[Math.min(gatePts.length, 3)];
  $("gate-save").disabled = gatePts.length !== 3;
}

$("gate-canvas").addEventListener("click", (e) => {
  if (gatePts.length >= 3) return;
  const r = e.target.getBoundingClientRect();
  gatePts.push([+((e.clientX - r.left) / r.width).toFixed(4), +((e.clientY - r.top) / r.height).toFixed(4)]);
  drawGate();
});
$("gate-reset").addEventListener("click", () => { gatePts = []; drawGate(); });
$("gate-close").addEventListener("click", () => { $("gate-modal").hidden = true; });
window.addEventListener("resize", () => { if (!$("gate-modal").hidden) drawGate(); });

async function saveGateLine(line) {
  const r = await (await fetch("/api/cameras/config", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id: gateCam.id || gateCam.source, gate_line: line }) })).json();
  if (r.ok) {
    toast(line ? "Đã lưu vạch cổng — engine khởi động lại." : "Đã xoá vạch cổng.", "ok");
    $("gate-modal").hidden = true;
    camsBuilt = "";
    loadCameraList();
  } else {
    $("gate-status").textContent = "❌ " + (r.error || "Không lưu được.");
  }
}
$("gate-save").addEventListener("click", () =>
  saveGateLine({ a: gatePts[0], b: gatePts[1], inside: gatePts[2] }));
$("gate-clear").addEventListener("click", () => saveGateLine(null));
