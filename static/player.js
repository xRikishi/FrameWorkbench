(() => {
  const $ = (id) => document.getElementById(id);
  const state = {
    clientId: (window.crypto && crypto.randomUUID) ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`,
    path: null,
    info: null,
    kind: null,
    indexReady: false,
    indexTaskId: null,
    frameNumber: 1,
    frameCount: 0,
    stepTimestamp: null,
    overlayFrame: false,
    animationTimer: null,
    analysisTaskId: null,
    analysisJobId: null,
    pollTimer: null,
    locateTimer: null,
    browserPath: null,
    browserParent: null,
    toastTimer: null,
    busyPreview: false,
    frameNavSequence: 0,
    previewController: null,
    frameObjectUrl: null,
    currentAnalysisResults: null,
    playbackSequence: 0,
    playbackPending: false,
    previewSequence: 0,
    pendingRangeRow: null,
    resumePosition: null,
    progressCompleted: false,
    progressSaveEnabled: true,
    lastProgressSaveAt: 0,
    progressSaveTimer: null,
    pagehideSavedAt: 0,
    sessionSaveTimer: null,
    lastSessionSaveAt: 0,
    restoringSession: false,
    indexResuming: false,
    resumeFrameView: null,
    switchingFile: false,
    pressedHotkeys: new Set(),
    pendingNavigation: null,
    pendingSeekPromise: null,
    playbackRate: 1,
  };

  async function api(url, options = {}) {
    const response = await fetch(url, {
      ...options,
      headers: { ...(options.body ? { "Content-Type": "application/json" } : {}), ...(options.headers || {}) },
    });
    let data;
    const type = response.headers.get("content-type") || "";
    data = type.includes("application/json") ? await response.json() : null;
    if (!response.ok) throw new Error((data && data.error) || `HTTP error ${response.status}`);
    return data;
  }

  function toast(message) {
    const node = $("toast");
    node.textContent = message;
    node.classList.add("show");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => node.classList.remove("show"), 2800);
  }

  function formatTime(seconds) {
    if (!Number.isFinite(seconds) || seconds < 0) seconds = 0;
    const whole = Math.floor(seconds);
    const h = Math.floor(whole / 3600);
    const m = Math.floor((whole % 3600) / 60);
    const s = whole % 60;
    const base = h ? `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
    const ms = Math.floor((seconds - whole) * 1000);
    return `${base}.${String(ms).padStart(3, "0")}`;
  }

  function formatClock(seconds) {
    const value = formatTime(seconds);
    return value.replace(/\.\d{3}$/, "");
  }

  function parseClock(value) {
    const text = String(value || "").trim().replace(",", ".");
    if (!text) throw new Error("Enter a time range");
    if (/^\d+(?:\.\d+)?$/.test(text)) return Number(text);
    const parts = text.split(":");
    if (parts.length < 2 || parts.length > 3 || parts.some((part) => !/^\d+(?:\.\d+)?$/.test(part))) {
      throw new Error("Time must use HH:MM:SS or MM:SS format");
    }
    if (parts.length === 2) return Number(parts[0]) * 60 + Number(parts[1]);
    return Number(parts[0]) * 3600 + Number(parts[1]) * 60 + Number(parts[2]);
  }

  function formatDuration(seconds) {
    if (!Number.isFinite(seconds) || seconds < 0) return "—";
    seconds = Math.round(seconds);
    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    const rest = seconds % 60;
    if (hours) return `${hours} hr ${minutes} min`;
    if (minutes) return `${minutes} min ${rest} sec`;
    return `${rest} sec`;
  }

  function addAnalysisRange(start = 0, end = null, empty = false) {
    const container = $("analysisRanges");
    if (container.children.length >= 30) {
      toast("You can add up to 30 ranges");
      return null;
    }
    const row = document.createElement("div");
    row.className = "analysis-range-row";
    const startLabel = document.createElement("label");
    startLabel.textContent = "From";
    const startInput = document.createElement("input");
    startInput.className = "range-start";
    startInput.type = "text";
    startInput.inputMode = "decimal";
    startInput.placeholder = "00:00:00";
    startInput.value = empty ? "" : formatClock(start);
    const setStart = document.createElement("button");
    setStart.type = "button";
    setStart.className = "range-now";
    setStart.textContent = "Now";
    setStart.title = "Set the start to the current position";
    setStart.addEventListener("click", () => {
      startInput.value = formatClock($("video").currentTime || 0);
      updateTimelineRangeColors();
      scheduleSessionSave();
    });
    const endLabel = document.createElement("label");
    endLabel.textContent = "To";
    const endInput = document.createElement("input");
    endInput.className = "range-end";
    endInput.type = "text";
    endInput.inputMode = "decimal";
    endInput.placeholder = "00:01:00";
    endInput.value = empty ? "" : (end === null ? formatClock(state.info?.duration || 0) : formatClock(end));
    const setEnd = document.createElement("button");
    setEnd.type = "button";
    setEnd.className = "range-now";
    setEnd.textContent = "Now";
    setEnd.title = "Set the end to the current position";
    setEnd.addEventListener("click", () => {
      endInput.value = formatClock($("video").currentTime || 0);
      updateTimelineRangeColors();
      scheduleSessionSave();
    });
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "range-remove";
    remove.textContent = "×";
    remove.title = "Remove range";
    remove.addEventListener("click", () => {
      row.remove();
      if (!container.children.length) addAnalysisRange(0, state.info?.duration || 0);
      updateTimelineRangeColors();
      scheduleSessionSave();
    });
    for (const input of [startInput, endInput]) {
      input.addEventListener("input", () => {
        updateTimelineRangeColors();
        scheduleSessionSave();
      });
      input.addEventListener("change", () => {
        updateTimelineRangeColors();
        scheduleSessionSave();
      });
    }
    row.append(startLabel, startInput, setStart, endLabel, endInput, setEnd, remove);
    container.appendChild(row);
    updateTimelineRangeColors();
    return row;
  }

  function resetAnalysisRanges(duration) {
    $("analysisRanges").innerHTML = "";
    addAnalysisRange(0, duration || 0);
    updateTimelineRangeColors();
  }

  function snapshotAnalysisRanges() {
    return [...$("analysisRanges").querySelectorAll(".analysis-range-row")].map((row) => ({
      start: row.querySelector(".range-start").value,
      end: row.querySelector(".range-end").value,
    }));
  }

  function restoreAnalysisRanges(ranges, duration) {
    const container = $("analysisRanges");
    container.innerHTML = "";
    if (!Array.isArray(ranges) || !ranges.length) {
      resetAnalysisRanges(duration);
      return;
    }
    for (const saved of ranges.slice(0, 30)) {
      const row = addAnalysisRange(0, 0, true);
      if (!row) break;
      row.querySelector(".range-start").value = String(saved?.start ?? "");
      row.querySelector(".range-end").value = String(saved?.end ?? "");
    }
    if (!container.children.length) addAnalysisRange(0, duration || 0);
    updateTimelineRangeColors();
  }

  function updateTimelineRangeColors() {
    const timeline = $("timeline");
    if (!timeline) return;
    const duration = Number(state.info?.duration || $("video")?.duration || 0);
    if (!(duration > 0)) {
      timeline.style.setProperty("--timeline-track", "linear-gradient(to right, #414957 0%, #414957 100%)");
      return;
    }
    const ranges = [];
    for (const row of [...$("analysisRanges").querySelectorAll(".analysis-range-row")]) {
      try {
        const start = Math.max(0, Math.min(duration, parseClock(row.querySelector(".range-start").value)));
        const end = Math.max(0, Math.min(duration, parseClock(row.querySelector(".range-end").value)));
        if (end > start) ranges.push([start / duration * 100, end / duration * 100]);
      } catch (_) {}
    }
    ranges.sort((a, b) => a[0] - b[0]);
    const merged = [];
    for (const range of ranges) {
      const last = merged[merged.length - 1];
      if (last && range[0] <= last[1]) last[1] = Math.max(last[1], range[1]);
      else merged.push(range.slice());
    }
    const stops = [];
    let cursor = 0;
    for (const [start, end] of merged) {
      if (start > cursor) stops.push(`#414957 ${cursor.toFixed(3)}%`, `#414957 ${start.toFixed(3)}%`);
      stops.push(`#4e9e84 ${start.toFixed(3)}%`, `#4e9e84 ${end.toFixed(3)}%`);
      cursor = Math.max(cursor, end);
    }
    if (cursor < 100) stops.push(`#414957 ${cursor.toFixed(3)}%`, `#414957 100%`);
    if (!stops.length) stops.push("#414957 0%", "#414957 100%");
    timeline.style.setProperty("--timeline-track", `linear-gradient(to right, ${stops.join(", ")})`);
  }

  function collectAnalysisRanges() {
    const values = [...$("analysisRanges").querySelectorAll(".analysis-range-row")].map((row) => ({
      start: parseClock(row.querySelector(".range-start").value),
      end: parseClock(row.querySelector(".range-end").value),
    }));
    const duration = Number(state.info?.duration || 0);
    for (const range of values) {
      if (range.end <= range.start) throw new Error("The range end must be later than its start");
      if (duration && range.end > duration + 0.5) throw new Error("The range exceeds the video duration");
    }
    return values;
  }

  function prettySize(bytes) {
    let value = Number(bytes) || 0;
    for (const unit of ["B", "KB", "MB", "GB", "TB"]) {
      if (value < 1024 || unit === "TB") return unit === "B" ? `${Math.round(value)} B` : `${value.toFixed(1)} ${unit}`;
      value /= 1024;
    }
  }

  function showModal(id) { $(id).hidden = false; }
  function hideModal(id) { $(id).hidden = true; }

  async function showBrowser() {
    showModal("browserModal");
    state.browserPath = null;
    await loadRoots();
  }

  async function loadRoots() {
    const data = await api("/api/browse");
    $("rootList").innerHTML = "";
    $("browserList").innerHTML = "";
    $("currentFolder").textContent = "Select a folder";
    $("browserBack").disabled = true;
    $("browserBack").textContent = "Back";
    if (!data.roots.length) {
      $("browserList").innerHTML = `<div class="empty-message">No Android folders found. Run termux-setup-storage or add a folder path below.</div>`;
    }
    data.roots.forEach((root) => {
      const button = document.createElement("button");
      button.className = "root-chip";
      button.textContent = root.name || root.path;
      button.title = root.path;
      button.addEventListener("click", () => browseFolder(root.path));
      $("rootList").appendChild(button);
    });
  }

  async function browseFolder(path) {
    try {
      const data = await api(`/api/browse?path=${encodeURIComponent(path)}`);
      state.browserPath = data.current;
      state.browserParent = data.parent;
      $("currentFolder").textContent = data.current;
      $("browserBack").disabled = false;
      $("browserBack").textContent = data.parent ? "Back" : "All folders";
      $("rootList").innerHTML = "";
      const rootData = await api("/api/roots");
      rootData.roots.forEach((root) => {
        const chip = document.createElement("button");
        chip.className = "root-chip";
        chip.textContent = root.name || root.path;
        chip.title = root.path;
        chip.addEventListener("click", () => browseFolder(root.path));
        $("rootList").appendChild(chip);
      });
      const list = $("browserList");
      list.innerHTML = "";
      if (!data.directories.length && !data.files.length) {
        list.innerHTML = `<div class="empty-message">No supported files in this folder.</div>`;
      }
      for (const dir of data.directories) {
        const button = makeEntry("▰", dir.name, "Folder", "›");
        button.addEventListener("click", () => browseFolder(dir.path));
        list.appendChild(button);
      }
      for (const file of data.files) {
        const history = file.history || null;
        const status = getHistoryStatus(history);
        const hasSavedPosition = history && Number(history.position_seconds || 0) > 0.5 && !history.completed;
        const trailing = hasSavedPosition ? "Resume" : "Open";
        const button = makeEntry(
          file.kind === "animation" ? "GIF" : "▶",
          file.name,
          file.size_text,
          trailing,
          status,
          history ? getProgressPercent(history) : null,
        );
        button.title = file.path;
        button.dataset.viewStatus = history?.view_status || "Not Opened";
        button.addEventListener("click", () => {
          hideModal("browserModal");
          openFile(file.path);
        });
        list.appendChild(makeFileRow(button, file.path, history?.processing_status || ""));
      }
    } catch (error) { toast(error.message); }
  }

  function getHistoryStatus(item) {
    const viewStatus = item?.view_status || "Not Opened";
    const processingStatus = item?.processing_status || "";
    const className = viewStatus === "Viewed" ? "status-progress"
      : viewStatus === "Opened" ? "status-opened" : "status-new";
    return {
      label: processingStatus ? `${viewStatus} · ${processingStatus}` : viewStatus,
      className,
    };
  }

  function createProcessingStatusSelect(path, currentStatus = "") {
    const select = document.createElement("select");
    select.className = "processing-status-select";
    select.title = "Custom processing status";
    const options = [
      ["", "No status"],
      ["In Progress", "In Progress"],
      ["Abandoned", "Abandoned"],
      ["Completed", "Completed"],
      ["Cancelled", "Cancelled"],
    ];
    for (const [value, label] of options) {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = label;
      select.appendChild(option);
    }
    select.value = currentStatus || "";
    select.addEventListener("click", (event) => event.stopPropagation());
    select.addEventListener("change", async () => {
      const next = select.value;
      select.disabled = true;
      try {
        await api("/api/file-status", { method: "POST", body: JSON.stringify({ path, status: next }) });
        const row = select.closest(".browser-file-row");
        const entry = row?.querySelector(".browser-entry");
        const statusNode = entry?.querySelector(".entry-status");
        if (statusNode) {
          const view = entry.dataset.viewStatus || "Not Opened";
          statusNode.textContent = next ? `${view} · ${next}` : view;
        }
        currentStatus = next;
        toast(next ? `Status: ${next}` : "Custom status cleared");
      } catch (error) {
        toast(error.message);
        select.value = currentStatus || "";
      } finally {
        select.disabled = false;
      }
    });
    return select;
  }

  function makeFileRow(button, path, processingStatus = "") {
    const row = document.createElement("div");
    row.className = "browser-file-row";
    row.append(button, createProcessingStatusSelect(path, processingStatus));
    return row;
  }

  function getProgressPercent(item) {
    const duration = Number(item?.duration_seconds || 0);
    if (!(duration > 0)) return null;
    if (item.completed) return 100;
    return Math.max(0, Math.min(100, Number(item.position_seconds || 0) / duration * 100));
  }

  function formatOpenedAt(value) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? String(value || "") : date.toLocaleString("en-US");
  }

  function makeEntry(icon, name, detail, trailing, status = null, progress = null) {
    const button = document.createElement("button");
    button.className = "browser-entry";
    const iconNode = document.createElement("span");
    iconNode.className = "entry-icon";
    iconNode.textContent = icon;
    const textNode = document.createElement("span");
    textNode.className = "entry-text";
    const nameNode = document.createElement("span");
    nameNode.className = "entry-name";
    nameNode.textContent = name;
    const detailNode = document.createElement("span");
    detailNode.className = "entry-detail";
    detailNode.textContent = detail;
    textNode.append(nameNode, detailNode);
    if (status) {
      const statusNode = document.createElement("span");
      statusNode.className = `entry-status ${status.className || ""}`.trim();
      statusNode.textContent = status.label;
      textNode.appendChild(statusNode);
    }
    if (progress !== null && Number.isFinite(Number(progress))) {
      const progressTrack = document.createElement("span");
      progressTrack.className = "entry-progress";
      const progressBar = document.createElement("span");
      progressBar.style.width = `${Math.max(0, Math.min(100, Number(progress)))}%`;
      progressTrack.appendChild(progressBar);
      textNode.appendChild(progressTrack);
    }
    const arrow = document.createElement("span");
    arrow.className = "entry-arrow";
    arrow.textContent = trailing;
    button.append(iconNode, textNode, arrow);
    return button;
  }

  async function showRecent() {
    showModal("recentModal");
    const data = await api("/api/recent");
    const list = $("recentList");
    list.innerHTML = "";
    if (!data.items.length) {
      list.innerHTML = `<div class="empty-message">No recent files yet.</div>`;
      return;
    }
    data.items.forEach((item) => {
      const status = getHistoryStatus(item);
      const position = Number(item.position_seconds || 0);
      const duration = Number(item.duration_seconds || 0);
      const openedAt = formatOpenedAt(item.opened_at);
      const progressText = duration > 0
        ? `Position ${formatTime(position)} / ${formatTime(duration)} · ${openedAt}`
        : `Opened: ${openedAt}`;
      const canResume = position > 0.5 && !item.completed;
      const button = makeEntry(
        "▶",
        item.name,
        item.exists ? progressText : "File not found",
        item.exists ? (canResume ? "Resume" : "Open") : "Unavailable",
        status,
        getProgressPercent(item),
      );
      button.disabled = !item.exists;
      button.title = item.path;
      button.dataset.viewStatus = item.view_status || "Not Opened";
      button.addEventListener("click", () => {
        hideModal("recentModal");
        openFile(item.path);
      });
      const row = makeFileRow(button, item.path, item.processing_status || "");
      if (!item.exists) row.querySelector(".processing-status-select").disabled = true;
      list.appendChild(row);
    });
  }

  async function addRoot() {
    const path = $("newRootPath").value.trim();
    if (!path) return;
    try {
      await api("/api/roots/add", { method: "POST", body: JSON.stringify({ path }) });
      $("newRootPath").value = "";
      toast("Folder added");
      await loadRoots();
    } catch (error) { toast(error.message); }
  }

  function setIndexStatus(text, ready = false) {
    const pill = $("indexStatus");
    pill.textContent = text;
    pill.classList.toggle("ready", ready);
  }

  function invalidatePreviewRequests() {
    state.previewSequence += 1;
    if (state.previewController) state.previewController.abort();
    state.previewController = null;
  }

  function cancelPlaybackRequest(pauseVideo = true) {
    state.playbackSequence += 1;
    state.playbackPending = false;
    if ($("stageLoader")) $("stageLoader").hidden = true;
    if (pauseVideo) {
      const video = $("video");
      video.pause();
      notifyPlaybackState(false);
    }
  }

  function currentPosition() {
    return state.overlayFrame && state.stepTimestamp !== null
      ? Number(state.stepTimestamp)
      : Number($("video").currentTime || 0);
  }

  function buildProgressPayload() {
    if (!state.path || !state.info || state.switchingFile || state.resumePosition !== null || !state.progressSaveEnabled) return null;
    const video = $("video");
    let position = currentPosition();
    let duration = Number.isFinite(video.duration) && video.duration > 0
      ? Number(video.duration)
      : Number(state.info.duration || 0);
    if (!Number.isFinite(position) || position < 0) return null;
    if (!Number.isFinite(duration) || duration < 0) duration = 0;
    if (duration > 0) position = Math.min(position, duration);
    return {
      path: state.path,
      position_seconds: position,
      duration_seconds: duration,
      completed: Boolean(state.progressCompleted),
      updated_at_ms: Date.now(),
    };
  }

  function buildSessionPayload() {
    if (!state.path || !state.info || state.switchingFile || state.restoringSession) return null;
    const video = $("video");
    const duration = Number.isFinite(video.duration) && video.duration > 0
      ? Number(video.duration) : Number(state.info.duration || 0);
    const position = Math.max(0, Math.min(duration || Number.MAX_SAFE_INTEGER, currentPosition()));
    return {
      version: 1,
      position_seconds: Number.isFinite(position) ? position : 0,
      duration_seconds: Number.isFinite(duration) ? duration : 0,
      completed: Boolean(state.progressCompleted),
        volume: Number(video.volume),
      muted: Boolean(video.muted),
      frame_step: Number($("frameStep").value || 1),
      image_format: $("imageFormat").value || "png",
      view_mode: state.overlayFrame ? "frame" : "video",
      frame_number: Number(state.frameNumber || 1),
      step_timestamp: state.stepTimestamp === null ? null : Number(state.stepTimestamp),
      was_playing: !video.paused,
      analysis: {
        mode: $("analysisMode").value,
        goal: $("analysisGoal").value,
        sample_interval: Number($("sampleInterval").value || 1),
        sensitivity: Number($("analysisSensitivity").value || 6),
        frames_per_event: Number($("framesPerEvent").value || 5),
        auto_save: Boolean($("autoSaveAnalysis").checked),
        ranges: snapshotAnalysisRanges(),
      },
    };
  }

  async function saveSession({ keepalive = false } = {}) {
    const session = buildSessionPayload();
    if (!session) return false;
    const body = JSON.stringify({ path: state.path, session });
    if (keepalive) {
      if (navigator.sendBeacon) {
        const sent = navigator.sendBeacon("/api/session", new Blob([body], { type: "application/json" }));
        if (sent) return true;
      }
      fetch("/api/session", {
        method: "POST", headers: { "Content-Type": "application/json" }, body, keepalive: true,
      }).catch(() => {});
      return true;
    }
    await api("/api/session", { method: "POST", body });
    return true;
  }

  function scheduleSessionSave(delay = 700) {
    if (state.restoringSession || !state.path) return;
    clearTimeout(state.sessionSaveTimer);
    state.sessionSaveTimer = setTimeout(() => saveSession().catch(() => {}), delay);
  }

  function restoreSavedSession(session, duration) {
    state.restoringSession = true;
    const saved = session && typeof session === "object" ? session : {};
    const analysis = saved.analysis && typeof saved.analysis === "object" ? saved.analysis : {};
    const setIfPresent = (id, value) => {
      if (value !== undefined && value !== null && $(id)) $(id).value = String(value);
    };
    setIfPresent("analysisMode", analysis.mode);
    setIfPresent("analysisGoal", analysis.goal);
    setIfPresent("sampleInterval", analysis.sample_interval);
    setIfPresent("analysisSensitivity", analysis.sensitivity);
    setIfPresent("framesPerEvent", analysis.frames_per_event);
    if (analysis.auto_save !== undefined) $("autoSaveAnalysis").checked = Boolean(analysis.auto_save);
    setIfPresent("frameStep", saved.frame_step);
    setIfPresent("imageFormat", saved.image_format);
    const volume = Number(saved.volume);
    if (Number.isFinite(volume)) {
      $("volume").value = String(Math.max(0, Math.min(1, volume)));
      $("video").volume = Math.max(0, Math.min(1, volume));
    }
    if (saved.muted !== undefined) $("video").muted = Boolean(saved.muted);
    restoreAnalysisRanges(analysis.ranges, duration);
    const savedFrameTime = Number(saved.step_timestamp ?? saved.position_seconds ?? 0);
    state.resumeFrameView = saved.view_mode === "frame" && savedFrameTime >= 0
      ? { timestamp: savedFrameTime, frame_number: Number(saved.frame_number || 1) }
      : null;
    if (Number.isFinite(Number(saved.frame_number)) && Number(saved.frame_number) > 0) {
      state.frameNumber = Number(saved.frame_number);
    }
    $("sensitivityValue").textContent = `${$("analysisSensitivity").value}/10`;
    $("framesPerEventWrap").hidden = $("analysisGoal").value !== "motion";
    $("sampleInterval").disabled = $("analysisMode").value === "full";
    updateTimelineRangeColors();
    state.lastSessionSaveAt = Date.now();
    state.restoringSession = false;
  }

  function flushSessionOnExit() {
    clearTimeout(state.sessionSaveTimer);
    saveSession({ keepalive: true }).catch(() => {});
  }

  async function saveProgress({ keepalive = false } = {}) {
    const payload = buildProgressPayload();
    if (!payload) return false;
    const body = JSON.stringify(payload);
    if (keepalive) {
      if (navigator.sendBeacon) {
        const sent = navigator.sendBeacon("/api/progress", new Blob([body], { type: "application/json" }));
        if (sent) return true;
      }
      fetch("/api/progress", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body,
        keepalive: true,
      }).catch(() => {});
      return true;
    }
    await api("/api/progress", { method: "POST", body });
    return true;
  }

  function scheduleProgressSave(delay = 500) {
    clearTimeout(state.progressSaveTimer);
    state.progressSaveTimer = setTimeout(() => {
      saveProgress().catch(() => {});
    }, delay);
  }

  function flushProgressOnExit() {
    const now = Date.now();
    if (now - state.pagehideSavedAt < 500) return;
    state.pagehideSavedAt = now;
    clearTimeout(state.progressSaveTimer);
    saveProgress({ keepalive: true }).catch(() => {});
  }

  function setPendingRangeBoundary(side) {
    const row = state.pendingRangeRow;
    if (!row || !row.isConnected) return false;
    const input = row.querySelector(side === "start" ? ".range-start" : ".range-end");
    if (!input) return false;
    input.value = formatClock(currentPosition());
    input.dispatchEvent(new Event("change", { bubbles: true }));
    return true;
  }

  function waitForSeek(video, time, shouldContinue, timeoutMs = 1600) {
    return new Promise((resolve) => {
      let settled = false;
      let timer = null;
      const finish = () => {
        if (settled) return;
        settled = true;
        video.removeEventListener("seeked", finish);
        if (timer !== null) clearTimeout(timer);
        resolve();
      };
      if (!shouldContinue()) return resolve();
      if (!video.seeking && Math.abs((video.currentTime || 0) - time) < 0.02) return resolve();
      video.addEventListener("seeked", finish, { once: true });
      timer = setTimeout(finish, timeoutMs);
      try {
        video.currentTime = time;
      } catch (_) {
        finish();
      }
    });
  }

  function trackNavigation(promise) {
    const tracked = Promise.resolve(promise);
    state.pendingNavigation = tracked;
    tracked.then(
      () => { if (state.pendingNavigation === tracked) state.pendingNavigation = null; },
      () => { if (state.pendingNavigation === tracked) state.pendingNavigation = null; },
    );
    return tracked;
  }

  function trackSeek(time, shouldContinue = () => true) {
    const video = $("video");
    const path = state.path;
    const pending = waitForSeek(video, time, () => state.path === path && shouldContinue());
    state.pendingSeekPromise = pending;
    pending.then(
      () => { if (state.pendingSeekPromise === pending) state.pendingSeekPromise = null; },
      () => { if (state.pendingSeekPromise === pending) state.pendingSeekPromise = null; },
    );
    return pending;
  }

  async function waitForPendingNavigation() {
    // A user can press R immediately after an arrow key. Wait for the most
    // recent frame lookup/preview and any media seek before reading the time.
    while (state.pendingNavigation) {
      const pending = state.pendingNavigation;
      try { await pending; } catch (_) {}
    }
    while (state.pendingSeekPromise) {
      const pending = state.pendingSeekPromise;
      try { await pending; } catch (_) {}
    }
  }

  async function openFile(path) {
    // Flush the old file before the active path is replaced by the new one.
    if (state.path) {
      try { await saveProgress(); } catch (_) {}
      try { await saveSession(); } catch (_) {}
    }
    state.switchingFile = true;
    stopAnimation();
    invalidatePreviewRequests();
    state.frameNavSequence += 1;
    cancelPlaybackRequest(true);
    if (state.frameObjectUrl) URL.revokeObjectURL(state.frameObjectUrl);
    state.frameObjectUrl = null;
    if (state.indexTaskId) {
      try { await api(`/api/tasks/${state.indexTaskId}/cancel`, { method: "POST" }); } catch (_) {}
      state.indexTaskId = null;
    }
    clearResults();
    $("stageLoader").hidden = false;
    $("emptyStage").hidden = true;
    try {
      const data = await api("/api/open", { method: "POST", body: JSON.stringify({ path }) });
      state.path = data.info.path;
      state.info = data.info;
      state.progressCompleted = Boolean(data.progress?.completed || data.session?.completed);
      state.resumePosition = Number(
        state.progressCompleted ? 0 : (
          Number(data.progress?.position_seconds || 0) > 0.5
            ? data.progress.position_seconds
            : (data.session?.position_seconds || data.progress?.position_seconds || 0)
        )
      );
      state.progressSaveEnabled = !state.progressCompleted;
      state.lastProgressSaveAt = Date.now();
      state.kind = data.info.kind;
      state.indexReady = Boolean(data.index_ready);
      state.indexTaskId = null;
      state.frameNumber = 1;
      state.frameCount = data.info.nb_frames || (data.info.fps && data.info.duration ? Math.max(1, Math.round(data.info.fps * data.info.duration)) : 0);
      restoreSavedSession(data.session || {}, data.info.duration || 0);
      state.currentAnalysisResults = null;
      $("resultsActions").hidden = true;
      state.stepTimestamp = 0;
      state.overlayFrame = false;
      $("fileTitle").textContent = data.info.name;
      const fps = data.info.fps ? `${data.info.fps.toFixed(3)} FPS` : "FPS unknown";
      $("fileMeta").textContent = `${data.info.width}×${data.info.height} · ${fps} · ${formatTime(data.info.duration)} · ${prettySize(data.info.size)} · ${data.info.codec}`;
      $("duration").textContent = formatTime(data.info.duration);
      $("currentTime").textContent = formatTime(0);
      $("timeline").value = "0";
      $("frameCounter").textContent = "1";
      $("volumeWrap").style.display = data.info.has_audio ? "flex" : "none";
      $("video").pause();
      $("video").removeAttribute("src");
      $("video").load();
      $("frameImage").hidden = true;
      $("video").hidden = false;
      $("video").preload = "auto";
      const mediaParams = new URLSearchParams({ path: state.path });
      if (state.info.signature) mediaParams.set("v", state.info.signature);
      const mediaQuery = mediaParams.toString();
      $("video").src = state.kind === "animation"
        ? `/animation-proxy?${mediaQuery}`
        : `/media?${mediaQuery}`;
      applyPlaybackRate($("video"));
      $("video").volume = Number($("volume").value || 1);
      $("video").load();
      applyPlaybackRate($("video"));
      state.switchingFile = false;
      $("stageLoader").hidden = false;
      setIndexStatus(state.indexReady ? "Exact index ready" : "Building exact index in the background", state.indexReady);
      if (state.indexReady) {
        const located = await locateFrame(1, state.kind === "animation");
        state.frameNumber = located.frame_number;
        state.frameCount = located.frame_count;
        $("frameCounter").textContent = `${state.frameNumber.toLocaleString("en-US")} / ${state.frameCount.toLocaleString("en-US")}`;
      } else {
        // Start exact indexing in the background. Playback and timestamp-based
        // frame extraction are available immediately and do not wait for it.
        startIndexing();
        if (state.info.fps) $("frameCounter").textContent = `≈1 / ≈${state.frameCount.toLocaleString("en-US")}`;
      }
      $("stageLoader").hidden = true;
      const resumeAt = Number(
        state.progressCompleted ? 0 : (
          Number(data.progress?.position_seconds || 0) > 0.5
            ? data.progress.position_seconds
            : (data.session?.position_seconds || data.progress?.position_seconds || 0)
        )
      );
      const shouldResume = resumeAt > 0.5 && !state.progressCompleted;
      updateTimelineRangeColors();
      toast(shouldResume
        ? `Session restored — resuming from ${formatTime(resumeAt)}`
        : "Session restored — ready to continue");
      refreshRecentIfOpen();
    } catch (error) {
      state.switchingFile = false;
      $("emptyStage").hidden = false;
      $("stageLoader").hidden = true;
      toast(error.message);
    }
  }

  async function startIndexing() {
    if (!state.path) return;
    try {
      const data = await api("/api/frame/index", { method: "POST", body: JSON.stringify({ path: state.path }) });
      if (data.ready) {
        state.indexReady = true;
        setIndexStatus("Index ready", true);
        await onIndexReady();
        return;
      }
      state.indexTaskId = data.task_id;
      state.indexResuming = Boolean(data.resuming);
      setIndexStatus(state.indexResuming ? "Resuming indexing…" : "Indexing in background…");
      pollIndexTask(data.task_id);
    } catch (error) {
      setIndexStatus("Indexing failed");
      $("stageLoader").hidden = true;
      toast(error.message);
    }
  }

  async function pollIndexTask(taskId) {
    while (state.indexTaskId === taskId) {
      try {
        const task = await api(`/api/tasks/${taskId}`);
        if (task.status === "completed") {
          state.indexReady = true;
          state.indexTaskId = null;
          state.frameCount = (task.result && task.result.count) || state.frameCount;
          setIndexStatus(`Index ready · ${state.frameCount.toLocaleString("en-US")} frames`, true);
          $("stageLoader").hidden = true;
          await onIndexReady();
          return;
        }
        if (task.status === "error" || task.status === "cancelled") {
          state.indexTaskId = null;
          setIndexStatus("Indexing failed");
          $("stageLoader").hidden = true;
          toast(task.message || "Could not build the frame index");
          return;
        }
        const etaText = task.eta_seconds !== null && task.eta_seconds !== undefined ? ` · ~${formatDuration(task.eta_seconds)}` : " · estimating time remaining…";
        const percent = Math.round(task.progress || 0);
        const stage = task.message && /resume|checkpoint/i.test(task.message)
          ? "Resuming" : "Indexing";
        setIndexStatus(`${stage} ${percent}%${etaText}`);
      } catch (error) {
        state.indexTaskId = null;
        setIndexStatus("Index unavailable");
        $("stageLoader").hidden = true;
        toast(error.message);
        return;
      }
      await new Promise((resolve) => setTimeout(resolve, 1200));
    }
  }

  async function onIndexReady() {
    if (!state.path) return;
    const currentPosition = state.overlayFrame && state.stepTimestamp !== null
      ? state.stepTimestamp : $("video").currentTime;
    const location = await locateFrame(
      state.kind === "animation" ? 1 : Math.max(0.001, currentPosition),
      state.kind === "animation",
    );
    state.frameNumber = location.frame_number;
    state.frameCount = location.frame_count;
    if (state.overlayFrame) state.stepTimestamp = location.timestamp;
    $("frameCounter").textContent = `${state.frameNumber.toLocaleString("en-US")} / ${state.frameCount.toLocaleString("en-US")}`;
  }

  async function locateFrame(timeOrFrame, byFrame = false) {
    const params = new URLSearchParams({ path: state.path });
    params.set(byFrame ? "frame" : "time", String(timeOrFrame));
    return await api(`/api/frame/locate?${params.toString()}`);
  }

  async function performShowFrame(frameNumber, overlay = true) {
    if (!state.path) return;
    if (!state.indexReady) {
      const fps = Number(state.info?.fps) || 25;
      const base = state.overlayFrame && state.stepTimestamp !== null ? state.stepTimestamp : Number($("video").currentTime || 0);
      const targetTime = Math.max(0, Math.min(Number(state.info?.duration || 0), base + (frameNumber - state.frameNumber) / fps));
      return showTimePreview(targetTime, overlay);
    }
    const requestSequence = ++state.frameNavSequence;
    const target = Math.min(Math.max(1, frameNumber), state.frameCount || frameNumber);
    try {
      const located = await locateFrame(target, true);
      if (requestSequence !== state.frameNavSequence) return;
      await showTimePreview(located.timestamp, overlay);
      if (requestSequence !== state.frameNavSequence) return;
      state.frameNumber = located.frame_number;
      state.frameCount = located.frame_count;
      $("frameCounter").textContent = `${state.frameNumber.toLocaleString("en-US")} / ${state.frameCount.toLocaleString("en-US")}`;
    } catch (error) { toast(error.message); }
  }

  function showFrame(frameNumber, overlay = true) {
    return trackNavigation(performShowFrame(frameNumber, overlay));
  }

  async function showTimePreview(timestamp, overlay = true) {
    if (!state.path) return;
    // A frame preview is an explicit pause/inspection action. Cancel any pending
    // play() request before the preview can race with it.
    if (overlay) cancelPlaybackRequest(true);
    if (state.previewController) state.previewController.abort();
    const previewSequence = ++state.previewSequence;
    const controller = new AbortController();
    state.previewController = controller;
    const query = new URLSearchParams({ path: state.path, time: String(Math.max(0, timestamp)), client: state.clientId });
    try {
      const response = await fetch(`/api/frame/preview-at?${query.toString()}`, { signal: controller.signal });
      if (!response.ok) {
        let message = `HTTP error ${response.status}`;
        try { const data = await response.json(); message = data.error || message; } catch (_) {}
        throw new Error(message);
      }
      const blob = await response.blob();
      // Do not let a late response from an old seek replace the current frame,
      // hide the video, or pause playback after the user has pressed Play.
      if (controller.signal.aborted || previewSequence !== state.previewSequence) return;
      const actualTime = Number(response.headers.get("X-Video-Time")) || timestamp;
      if (state.frameObjectUrl) URL.revokeObjectURL(state.frameObjectUrl);
      state.frameObjectUrl = URL.createObjectURL(blob);
      $("frameImage").src = state.frameObjectUrl;
      $("frameImage").hidden = false;
      state.stepTimestamp = actualTime;
      const fps = Number(state.info?.fps) || 0;
      state.frameNumber = fps ? Math.max(1, Math.round((actualTime - Number(state.info?.start_time || 0)) * fps) + 1) : 0;
      const approximate = state.frameNumber ? `≈${state.frameNumber.toLocaleString("en-US")}` : "frame number pending";
      $("frameCounter").textContent = state.indexReady
        ? `${state.frameNumber.toLocaleString("en-US")} / ${state.frameCount.toLocaleString("en-US")}`
        : `${approximate} · indexing`;
      $("currentTime").textContent = formatTime(actualTime);
      if (overlay) {
        $("video").hidden = true;
        state.overlayFrame = true;
      }
      scheduleSessionSave(250);
    } catch (error) {
      if (error.name !== "AbortError" && previewSequence === state.previewSequence) toast(error.message);
    } finally {
      if (state.previewController === controller) state.previewController = null;
    }
  }

  async function performStepFrames(amount) {
    if (!state.path) return toast("Open a file first");
    if (!state.indexReady) {
      const fps = Number(state.info?.fps) || 25;
      const base = state.overlayFrame && state.stepTimestamp !== null ? state.stepTimestamp : Number($("video").currentTime || 0);
      const duration = Number(state.info?.duration || 0);
      const target = Math.max(0, Math.min(duration || base + 60, base + amount / fps));
      return showTimePreview(target, true);
    }
    const requestSequence = ++state.frameNavSequence;
    try {
      let current = state.frameNumber;
      if (!state.overlayFrame) {
        const located = await locateFrame($("video").currentTime);
        if (requestSequence !== state.frameNavSequence) return;
        current = located.frame_number;
      }
      if (requestSequence !== state.frameNavSequence) return;
      await performShowFrame(current + amount, true);
    } catch (error) { toast(error.message); }
  }

  function stepFrames(amount) {
    return trackNavigation(performStepFrames(amount));
  }

  async function play() {
    if (!state.path) return toast("Open a file first");
    const video = $("video");

    // Clicking Play while the browser is still starting playback cancels that
    // request. No buffer warm-up or artificial pause is involved.
    if (state.playbackPending || !video.paused) {
      cancelPlaybackRequest(true);
      updatePlayButton();
      return;
    }

    const requestId = ++state.playbackSequence;
    state.playbackPending = true;
    state.frameNavSequence += 1;
    invalidatePreviewRequests();
    const isCurrentRequest = () => requestId === state.playbackSequence;

    try {
      if (state.overlayFrame && state.stepTimestamp !== null) {
        const resumeTime = Number(state.stepTimestamp);
        await trackSeek(resumeTime, isCurrentRequest);
        if (!isCurrentRequest()) return;
        state.overlayFrame = false;
        $("frameImage").hidden = true;
        video.hidden = false;
      }

      if (!isCurrentRequest()) return;
      // Let the browser's media pipeline fill and maintain its own buffer.
      // Waiting here used to pause playback for up to 30 seconds at high rates.
      await video.play();
    } catch (error) {
      if (isCurrentRequest()) {
        notifyPlaybackState(false);
        if (error.name !== "AbortError" || !video.paused) {
          toast(`Could not start video: ${error.message}`);
        }
      }
    } finally {
      if (isCurrentRequest()) state.playbackPending = false;
      updatePlayButton();
    }
  }

  function notifyPlaybackState(playing) {
    fetch("/api/playback-state", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ playing }),
      keepalive: true,
    }).catch(() => {});
  }

  function updatePlayButton() {
    const playing = !$("video").paused;
    $("playBtn").textContent = playing ? "Ⅱ" : "▶";
    $("playBtn").setAttribute("aria-label", playing ? "Pause" : "Play");
  }

  function seekBy(seconds) {
    if (!state.path) return;
    const video = $("video");
    const baseTime = state.overlayFrame && state.stepTimestamp !== null ? state.stepTimestamp : video.currentTime;
    const time = Math.max(0, Math.min(video.duration || state.info.duration || 0, baseTime + seconds));
    invalidatePreviewRequests();
    state.frameNavSequence += 1;
    state.overlayFrame = false;
    $("frameImage").hidden = true;
    video.hidden = false;
    trackSeek(time);
  }

  function bufferedAhead(video) {
    const now = video.currentTime || 0;
    for (let i = 0; i < video.buffered.length; i += 1) {
      const start = video.buffered.start(i);
      const end = video.buffered.end(i);
      if (start <= now + 0.35 && end >= now) return Math.max(0, end - now);
    }
    return 0;
  }

  function syncSpeedControls(speed) {
    $("customSpeed").value = speed.toFixed(2);
    const preset = [...$("speedSelect").options].find((option) => option.value !== "custom" && Math.abs(Number(option.value) - speed) < 0.0001);
    $("speedSelect").value = preset ? preset.value : "custom";
  }

  function applyPlaybackRate(video = $("video")) {
    const speed = Number(state.playbackRate || $("customSpeed").value || 1);
    if (!Number.isFinite(speed) || speed < 0.05 || speed > 16) return;
    try {
      // Browsers may reset playbackRate while a new media resource is loading.
      // Set both the default and active rates whenever metadata/media readiness changes.
      if (Math.abs(Number(video.defaultPlaybackRate) - speed) > 0.0001) video.defaultPlaybackRate = speed;
      if (Math.abs(Number(video.playbackRate) - speed) > 0.0001) video.playbackRate = speed;
    } catch (error) {
      toast(`Could not apply playback speed: ${error.message}`);
    }
  }

  async function setSpeed(value) {
    const speed = Number(value);
    if (!Number.isFinite(speed) || speed < 0.05 || speed > 16) {
      toast("Playback speed must be between 0.05 and 16.0");
      return;
    }
    state.playbackRate = speed;
    syncSpeedControls(speed);
    const video = $("video");
    try {
      // Update the active rate without pausing or restarting playback.
      applyPlaybackRate(video);
      if (state.path) scheduleSessionSave();
    } catch (error) {
      toast(`Could not change playback speed: ${error.message}`);
    }
  }

  function startAnimation() {
    if (!state.indexReady || !state.frameCount) return toast("Wait for animation indexing to finish");
    const fps = Math.min(60, Math.max(1, state.info.fps || 15));
    const speed = state.animationSpeed || 1;
    const interval = Math.max(15, 1000 / (fps * speed));
    state.animationTimer = setInterval(() => {
      if (state.frameNumber >= state.frameCount) {
        stopAnimation();
        return;
      }
      showFrame(state.frameNumber + 1, false);
    }, interval);
    updatePlayButton();
  }

  function stopAnimation() {
    if (state.animationTimer) clearInterval(state.animationTimer);
    state.animationTimer = null;
    updatePlayButton();
  }

  async function saveCurrentFrame() {
    if (!state.path) return toast("Open a file first");
    const requestedPath = state.path;
    const requestedFormat = $("imageFormat").value || "png";
    try {
      const video = $("video");
      const timeline = $("timeline");
      if (document.activeElement === timeline) {
        const duration = Number(video.duration || state.info?.duration || 0);
        const scrubTime = (Number(timeline.value) / 1000) * duration;
        if (duration > 0 && Math.abs(Number(video.currentTime || 0) - scrubTime) > 0.02) {
          trackSeek(scrubTime);
        }
      }
      await waitForPendingNavigation();
      if (state.path !== requestedPath) return toast("The file changed before the frame was saved. Try again.");
      if (video.seeking && !state.pendingSeekPromise) await trackSeek(Number(video.currentTime || 0));
      if (state.path !== requestedPath) return toast("The file changed before the frame was saved. Try again.");

      const timestamp = state.overlayFrame && state.stepTimestamp !== null
        ? Number(state.stepTimestamp) : Number(video.currentTime || 0);
      if (!Number.isFinite(timestamp) || timestamp < 0) throw new Error("Could not determine the current frame position");
      const payload = { path: requestedPath, time: timestamp, format: requestedFormat };
      if (state.indexReady) {
        const located = await locateFrame(timestamp);
        if (state.path !== requestedPath) return toast("The file changed while the frame was being prepared. Save cancelled.");
        payload.frame = located.frame_number;
        payload.time = located.timestamp;
      }
      const queued = await api("/api/frame/save-async", { method: "POST", body: JSON.stringify(payload) });
      toast(`Save started: ${queued.filename}`);
      pollSaveTask(queued.task_id, queued.filename, queued.exact_number);
    } catch (error) { toast(error.message); }
  }

  async function pollSaveTask(taskId, filename, exactNumber) {
    while (true) {
      try {
        const task = await api(`/api/frame/saves/${taskId}`);
        if (task.status === "completed") {
          const savedName = task.saved_path ? task.saved_path.split(/[\\/]/).pop() : filename;
          toast(`Saved: ${savedName}${exactNumber ? "" : " · by timestamp"}`);
          return;
        }
        if (task.status === "error") { toast(task.message || "Could not save the frame"); return; }
        if (task.status === "cancelled") { toast("Save cancelled"); return; }
      } catch (error) { toast(error.message); return; }
      await new Promise((resolve) => setTimeout(resolve, 250));
    }
  }

  async function startAnalysis() {
    if (!state.path) return toast("Open a file first");
    if (state.analysisTaskId) return;
    try {
      const ranges = collectAnalysisRanges();
      const options = {
        goal: $("analysisGoal").value,
        sample_interval: $("sampleInterval").value,
        sensitivity: Number($("analysisSensitivity").value),
        frames_per_event: Number($("framesPerEvent").value),
        auto_save: $("autoSaveAnalysis").checked,
        ranges,
      };
      const result = await api("/api/analysis/start", {
        method: "POST",
        body: JSON.stringify({ path: state.path, mode: $("analysisMode").value, options }),
      });
      state.analysisTaskId = result.task_id;
      state.analysisJobId = result.job_id;
      $("analysisTask").hidden = false;
      $("cancelAnalysisBtn").hidden = false;
      $("analyzeBtn").disabled = true;
      $("analysisProgress").style.width = "0%";
      $("analysisMessage").textContent = "Queued…";
      pollAnalysis(result.task_id, result.job_id);
    } catch (error) { toast(error.message); }
  }

  async function pollAnalysis(taskId, jobId) {
    while (state.analysisTaskId === taskId) {
      try {
        const task = await api(`/api/tasks/${taskId}`);
        $("analysisProgress").style.width = `${Math.max(0, Math.min(100, task.progress || 0))}%`;
        const elapsed = formatDuration(task.elapsed_seconds || 0);
        const eta = task.status === "completed" ? "done" : (task.eta_seconds !== null && task.eta_seconds !== undefined ? `about ${formatDuration(task.eta_seconds)}` : "estimating time remaining…");
        const stage = task.stage ? `${task.stage} · ` : "";
        const percent = Math.round(Math.max(0, Math.min(100, task.progress || 0)));
        $("analysisMessage").textContent = `${stage}${percent}% · ${task.message || task.status} · elapsed ${elapsed} · ${eta}`;
        if (["completed", "error", "cancelled"].includes(task.status)) {
          state.analysisTaskId = null;
          $("cancelAnalysisBtn").hidden = true;
          $("analyzeBtn").disabled = false;
          if (task.status === "completed") {
            await loadAnalysisResults(jobId);
            toast("Analysis completed");
          } else if (task.status === "error") toast(task.message || "Analysis failed");
          else toast("Analysis cancelled");
          return;
        }
      } catch (error) {
        state.analysisTaskId = null;
        $("cancelAnalysisBtn").hidden = true;
        $("analyzeBtn").disabled = false;
        toast(error.message);
        return;
      }
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
  }

  async function cancelAnalysis() {
    if (!state.analysisTaskId) return;
    try {
      await api(`/api/tasks/${state.analysisTaskId}/cancel`, { method: "POST" });
      toast("Stop request sent");
    } catch (error) { toast(error.message); }
  }

  async function loadAnalysisResults(jobId) {
    try {
      const data = await api(`/api/analysis/results/${jobId}`);
      state.currentAnalysisResults = data;
      const grid = $("resultsGrid");
      grid.innerHTML = "";
      data.results.forEach((item) => {
        const card = document.createElement("div");
        card.className = "result-card";
        const pick = document.createElement("label");
        pick.className = "result-pick";
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.className = "result-select";
        checkbox.dataset.frame = String(item.frame_number);
        checkbox.dataset.timestamp = String(item.timestamp);
        checkbox.checked = !item.saved_path;
        pick.append(checkbox, document.createTextNode("Select"));
        const image = document.createElement("img");
        image.loading = "lazy";
        image.src = item.exact_number === false
          ? `/api/frame/preview-at?path=${encodeURIComponent(data.source)}&time=${encodeURIComponent(item.timestamp)}&client=analysis-${encodeURIComponent(data.job_id)}-${encodeURIComponent(item.timestamp)}`
          : `/api/frame/preview?path=${encodeURIComponent(data.source)}&frame=${item.frame_number}`;
        image.alt = `Frame ${item.exact_number === false ? "approx. " : ""}${item.frame_number}`;
        const caption = document.createElement("div");
        caption.className = "result-caption";
        const strong = document.createElement("strong");
        strong.textContent = `${item.exact_number === false ? "≈" : ""}Frame ${item.frame_number.toLocaleString("en-US")}`;
        const line1 = document.createElement("div");
        line1.textContent = formatTime(item.timestamp);
        const line2 = document.createElement("div");
        line2.textContent = item.saved_path ? item.saved_path.split(/[\\/]/).pop() : "Preview · not saved";
        caption.append(strong, line1, line2);
        card.append(pick, image, caption);
        grid.appendChild(card);
      });
      $("resultsActions").hidden = Boolean(data.auto_saved) || !data.results.length;
      const rangeCount = (data.ranges || []).length;
      const autoText = data.auto_saved ? "Frames were saved automatically." : "Frames have not been saved yet. Select the ones you need and click “Save Selected”, or save all frames.";
      $("analysisNote").textContent = `Found ${data.candidate_count} frames from ${data.sample_count.toLocaleString("en-US")} samples. Goal: ${data.goal_label}. Ranges: ${rangeCount}. ${autoText}`;
    } catch (error) { toast(error.message); }
  }

  async function saveAnalysisResults(saveAll) {
    const data = state.currentAnalysisResults;
    if (!data) return;
    const selected = saveAll
      ? data.results.filter((item) => !item.saved_path)
      : [...$("resultsGrid").querySelectorAll(".result-select:checked")].map((input) => ({
          frame_number: Number(input.dataset.frame), timestamp: Number(input.dataset.timestamp),
        }));
    if (!selected.length) return toast("No unsaved frames selected");
    const payload = data.exact_frame_numbers === false
      ? { job_id: data.job_id, times: selected.map((item) => item.timestamp) }
      : { job_id: data.job_id, frames: selected.map((item) => item.frame_number) };
    try {
      const queued = await api("/api/analysis/save", { method: "POST", body: JSON.stringify(payload) });
      toast(`Batch save started: ${queued.frame_count} frames`);
      pollAnalysisSave(queued.task_id, data.job_id);
    } catch (error) { toast(error.message); }
  }

  async function pollAnalysisSave(taskId, jobId) {
    while (true) {
      try {
        const task = await api(`/api/tasks/${taskId}`);
        if (task.status === "completed") {
          toast(`Frames saved: ${task.result?.saved_count ?? "done"}`);
          await loadAnalysisResults(jobId);
          return;
        }
        if (task.status === "error") { toast(task.message || "Batch save failed"); return; }
        if (task.status === "cancelled") { toast("Batch save cancelled"); return; }
      } catch (error) { toast(error.message); return; }
      await new Promise((resolve) => setTimeout(resolve, 350));
    }
  }

  function clearResults() {
    $("resultsGrid").innerHTML = "";
    $("resultsActions").hidden = true;
    state.currentAnalysisResults = null;
    $("analysisNote").textContent = "For turns and other motion, choose “Motion / pose sequence”. To find the most visually distinct images, choose “Maximum visual diversity”. You can also analyze selected time ranges.";
  }

  function refreshRecentIfOpen() {
    if (!$('recentModal').hidden) showRecent().catch(() => {});
  }

  function updateTimeline() {
    if (!state.info || !state.path) return;
    const video = $("video");
    const duration = Number.isFinite(video.duration) ? video.duration : state.info.duration;
    $("currentTime").textContent = formatTime(video.currentTime || 0);
    $("duration").textContent = formatTime(duration || 0);
    updateTimelineRangeColors();
    const now = Date.now();
    if (now - state.lastProgressSaveAt >= 3000 && state.resumePosition === null) {
      state.lastProgressSaveAt = now;
      saveProgress().catch(() => {});
    }
    if (now - state.lastSessionSaveAt >= 5000 && !state.restoringSession) {
      state.lastSessionSaveAt = now;
      saveSession().catch(() => {});
    }
    if (duration > 0 && !$('timeline').matches(":active")) {
      $("timeline").value = String(Math.round((video.currentTime / duration) * 1000));
    }
    clearTimeout(state.locateTimer);
    if (!state.indexReady && !state.overlayFrame && state.info?.fps) {
      const estimate = Math.max(1, Math.round(((video.currentTime || 0) - Number(state.info.start_time || 0)) * state.info.fps) + 1);
      $("frameCounter").textContent = `≈${estimate.toLocaleString("en-US")} / ≈${state.frameCount.toLocaleString("en-US")}`;
    }
    if (state.indexReady) {
      state.locateTimer = setTimeout(async () => {
        if (!state.path || state.overlayFrame) return;
        try {
          const located = await locateFrame(video.currentTime);
          state.frameNumber = located.frame_number;
          state.frameCount = located.frame_count;
          $("frameCounter").textContent = `${located.frame_number.toLocaleString("en-US")} / ${located.frame_count.toLocaleString("en-US")}`;
        } catch (_) {}
      }, 450);
    }
  }

  function setupEvents() {
    $("openBtn").addEventListener("click", () => showBrowser().catch((error) => toast(error.message)));
    $("recentBtn").addEventListener("click", () => showRecent().catch((error) => toast(error.message)));
    $("closeBrowser").addEventListener("click", () => hideModal("browserModal"));
    $("closeRecent").addEventListener("click", () => hideModal("recentModal"));
    $("browserBack").addEventListener("click", () => { if (state.browserParent) browseFolder(state.browserParent); else loadRoots(); });
    $("addRootBtn").addEventListener("click", addRoot);
    $("newRootPath").addEventListener("keydown", (event) => { if (event.key === "Enter") addRoot(); });
    $("clearRecentBtn").addEventListener("click", async () => {
      try { await api("/api/recent", { method: "DELETE" }); await showRecent(); toast("History cleared"); }
      catch (error) { toast(error.message); }
    });
    $("playBtn").addEventListener("click", play);
    $("video").addEventListener("play", () => {
      updatePlayButton();
      notifyPlaybackState(true);
      if (state.path) api("/api/viewed", { method: "POST", body: JSON.stringify({ path: state.path }) }).catch(() => {});
      scheduleSessionSave(300);
      if (state.progressCompleted && Number($("video").currentTime || 0) < Number(state.info?.duration || 0) - 1) {
        state.progressCompleted = false;
        state.progressSaveEnabled = true;
        scheduleProgressSave(250);
      }
    });
    $("video").addEventListener("pause", () => {
      updatePlayButton();
      notifyPlaybackState(false);
      saveProgress().catch(() => {});
      scheduleSessionSave(150);
    });
    $("video").addEventListener("ended", () => {
      state.progressCompleted = true;
      state.progressSaveEnabled = true;
      saveProgress().catch(() => {});
      scheduleSessionSave(150);
      refreshRecentIfOpen();
    });
    $("video").addEventListener("seeked", () => {
      if (state.progressCompleted && Number($("video").currentTime || 0) < Number(state.info?.duration || 0) - 1) {
        state.progressCompleted = false;
        state.progressSaveEnabled = true;
      }
      scheduleProgressSave(350);
      scheduleSessionSave(350);
    });
    $("video").addEventListener("timeupdate", updateTimeline);
    $("video").addEventListener("waiting", () => {
      const video = $("video");
      if (!video.paused) {
        $("stageLoader").textContent = `Buffering · ${bufferedAhead(video).toFixed(1)} sec`;
        // This is a visual hint only. The loader must never intercept clicks.
        $("stageLoader").hidden = false;
      }
    });
    $("video").addEventListener("playing", () => { $("stageLoader").hidden = true; });
    $("video").addEventListener("progress", () => {
      const video = $("video");
      if (!video.paused && !$("stageLoader").hidden) {
        $("stageLoader").textContent = `Buffering · ${bufferedAhead(video).toFixed(1)} sec`;
      }
    });
    $("video").addEventListener("canplay", () => {
      applyPlaybackRate($("video"));
      if (!$("video").paused) $("stageLoader").hidden = true;
    });
    $("video").addEventListener("loadedmetadata", () => {
      const video = $("video");
      applyPlaybackRate(video);
      $("duration").textContent = formatTime(video.duration);
      $("stageLoader").hidden = true;
      if (state.resumePosition !== null) {
        const savedPosition = Number(state.resumePosition || 0);
        const resumePosition = state.progressCompleted ? 0 : Math.min(
          Math.max(0, savedPosition),
          Math.max(0, Number.isFinite(video.duration) ? video.duration : Number(state.info?.duration || 0)),
        );
        state.resumePosition = null;
        if (resumePosition > 0.5) {
          try {
            video.currentTime = resumePosition;
            state.stepTimestamp = resumePosition;
            $("currentTime").textContent = formatTime(resumePosition);
            const duration = Number.isFinite(video.duration) ? video.duration : Number(state.info?.duration || 0);
            if (duration > 0) $("timeline").value = String(Math.round(resumePosition / duration * 1000));
          } catch (_) {}
        }
      }
      if (state.resumeFrameView) {
        const savedFrameView = state.resumeFrameView;
        state.resumeFrameView = null;
        const timestamp = Math.max(0, Math.min(Number(state.info?.duration || 0), savedFrameView.timestamp));
        const restoreTask = showTimePreview(timestamp, true).then(() => {
          if (state.indexReady && savedFrameView.frame_number > 0) {
            return locateFrame(timestamp).then((located) => {
              state.frameNumber = located.frame_number;
              state.frameCount = located.frame_count;
              $("frameCounter").textContent = `${located.frame_number.toLocaleString("en-US")} / ${located.frame_count.toLocaleString("en-US")}`;
              scheduleSessionSave(500);
            }).catch(() => {});
          }
        }).catch(() => {});
        trackNavigation(restoreTask);
      }
    });
    $("video").addEventListener("error", () => {
      if (state.path) toast("The browser could not play this file or its compatible media proxy.");
      $("stageLoader").hidden = true;
    });
    $("timeline").addEventListener("input", () => {
      if (state.kind === "video" && state.info) {
        const duration = $("video").duration || state.info.duration;
        $("currentTime").textContent = formatTime((Number($("timeline").value) / 1000) * duration);
      }
    });
    $("timeline").addEventListener("change", () => {
      if (!state.path) return;
      const duration = $("video").duration || state.info.duration;
      state.overlayFrame = false;
      $("frameImage").hidden = true;
      $("video").hidden = false;
      trackSeek((Number($("timeline").value) / 1000) * duration);
      scheduleSessionSave(250);
    });
    for (const [id, seconds] of [["back30", -30], ["back15", -15], ["back10", -10], ["back5", -5], ["forward5", 5], ["forward10", 10], ["forward15", 15], ["forward30", 30]]) {
      $(id).addEventListener("click", () => seekBy(seconds));
    }
    $("frameBack").addEventListener("click", () => stepFrames(-Number($("frameStep").value)));
    $("frameForward").addEventListener("click", () => stepFrames(Number($("frameStep").value)));
    $("saveFrameBtn").addEventListener("click", saveCurrentFrame);
    $("speedSelect").addEventListener("change", () => {
      if ($("speedSelect").value !== "custom") setSpeed($("speedSelect").value);
    });
    $("customSpeed").addEventListener("change", () => setSpeed($("customSpeed").value));
    $("customSpeed").addEventListener("keydown", (event) => { if (event.key === "Enter") { setSpeed($("customSpeed").value); $("customSpeed").blur(); } });
    $("volume").addEventListener("input", () => {
      $("video").volume = Number($("volume").value);
      scheduleSessionSave();
    });
    $("frameStep").addEventListener("change", () => scheduleSessionSave());
    $("imageFormat").addEventListener("change", () => scheduleSessionSave());
    for (const id of ["analysisMode", "analysisGoal", "sampleInterval", "analysisSensitivity", "framesPerEvent", "autoSaveAnalysis"]) {
      $(id).addEventListener("change", () => scheduleSessionSave());
      $(id).addEventListener("input", () => scheduleSessionSave());
    }
    $("fullscreenBtn").addEventListener("click", async () => {
      try {
        if (document.fullscreenElement) await document.exitFullscreen();
        else await $("stage").requestFullscreen();
      } catch (_) { toast("Fullscreen mode is unavailable"); }
    });
    $("analyzeBtn").addEventListener("click", startAnalysis);
    $("cancelAnalysisBtn").addEventListener("click", cancelAnalysis);
    $("addRangeBtn").addEventListener("click", () => addAnalysisRange($("video").currentTime || 0, state.info?.duration || 0));
    $("analysisSensitivity").addEventListener("input", () => { $("sensitivityValue").textContent = `${$("analysisSensitivity").value}/10`; });
    $("analysisGoal").addEventListener("change", () => {
      const goal = $("analysisGoal").value;
      $("framesPerEventWrap").hidden = goal !== "motion";
      if (!state.currentAnalysisResults) {
        const help = {
          balanced: "Key scenes: detect significant visual changes and scene cuts, then remove near-duplicate frames.",
          motion: "Motion / poses: sample more frequently and keep 3, 5, or 7 frames within each detected movement. Increase sensitivity for subtle motion.",
          diverse: "Maximum visual diversity: prioritize visually distinct frames and discard more similar candidates.",
        };
        $("analysisNote").textContent = help[goal];
      }
    });
    $("analysisMode").addEventListener("change", () => {
      $("sampleInterval").disabled = $("analysisMode").value === "full";
    });
    $("framesPerEventWrap").hidden = true;
    $("saveSelectedResults").addEventListener("click", () => saveAnalysisResults(false));
    $("saveAllResults").addEventListener("click", () => saveAnalysisResults(true));
    const isTextEditingTarget = (target) => {
      if (!(target instanceof Element)) return false;
      return Boolean(target.closest(
        "input:not([type='range']), textarea, [contenteditable='true'], [role='textbox']"
      ));
    };
    const consumeHotkey = (event) => {
      event.preventDefault();
      event.stopPropagation();
      event.stopImmediatePropagation();
    };
    const handleGlobalKeydown = (event) => {
      const target = event.target;
      if (isTextEditingTarget(target)) return;
      if (!$("browserModal").hidden || !$("recentModal").hidden) return;
      if (event.altKey || event.metaKey) return;

      // Use physical key codes so shortcuts work regardless of keyboard layout.
      const code = event.code || "";
      const key = String(event.key || "").toLowerCase();
      const isRKey = code === "KeyR" || key === "r";
      const isSKey = code === "KeyS" || key === "s";
      const isSaveKey = isRKey || isSKey;
      const isSelect = target instanceof Element && target.matches("select");
      const isSecondaryRange = target instanceof Element
        && target.matches("input[type='range']") && target.id !== "timeline";

      // Keep native arrow-key operation for dropdowns and non-timeline sliders,
      // but still allow R/S to save a frame while one of them has focus.
      if ((isSelect || isSecondaryRange) && !isSaveKey) return;

      const isHorizontalArrow = event.key === "ArrowLeft" || event.key === "ArrowRight";
      if (event.shiftKey && !event.ctrlKey && isRKey) {
        consumeHotkey(event);
        const keyId = code || "KeyR";
        if (event.repeat || state.pressedHotkeys.has(keyId)) return;
        state.pressedHotkeys.add(keyId);
        state.pendingRangeRow = addAnalysisRange(0, 0, true);
        if (state.pendingRangeRow) toast("Range added: hold Shift and press ← to set its start and → to set its end.");
      } else if (event.shiftKey && !event.ctrlKey && isHorizontalArrow && state.pendingRangeRow?.isConnected) {
        consumeHotkey(event);
        if (!event.repeat) {
          const side = event.key === "ArrowLeft" ? "start" : "end";
          if (setPendingRangeBoundary(side)) {
            toast(`${side === "start" ? "Start" : "End"} of range: ${formatClock(currentPosition())}`);
          }
        }
      } else if (code === "Space" || event.key === " ") {
        consumeHotkey(event);
        if (!event.repeat) play();
      } else if (event.key === "ArrowLeft") {
        consumeHotkey(event);
        seekBy(event.ctrlKey ? -30 : event.shiftKey ? -10 : -5);
      } else if (event.key === "ArrowRight") {
        consumeHotkey(event);
        seekBy(event.ctrlKey ? 30 : event.shiftKey ? 10 : 5);
      } else if (event.key === "ArrowDown") {
        consumeHotkey(event);
        stepFrames(event.ctrlKey ? -30 : -1);
      } else if (event.key === "ArrowUp") {
        consumeHotkey(event);
        stepFrames(event.ctrlKey ? 30 : 1);
      } else if (code === "Comma" || event.key === ",") {
        consumeHotkey(event);
        stepFrames(-1);
      } else if (code === "Period" || event.key === ".") {
        consumeHotkey(event);
        stepFrames(1);
      } else if (!event.ctrlKey && !event.shiftKey && isSaveKey) {
        consumeHotkey(event);
        const keyId = code || (isRKey ? "KeyR" : "KeyS");
        if (event.repeat || state.pressedHotkeys.has(keyId)) return;
        state.pressedHotkeys.add(keyId);
        saveCurrentFrame();
      } else if (event.key === "Escape") {
        consumeHotkey(event);
        hideModal("browserModal");
        hideModal("recentModal");
      }
    };
    const handleGlobalKeyup = (event) => {
      const key = String(event.key || "").toLowerCase();
      state.pressedHotkeys.delete(event.code || (key === "r" ? "KeyR" : key === "s" ? "KeyS" : ""));
      if (event.key === "Shift") state.pendingRangeRow = null;
    };
    // Window capture runs before document and element handlers, including the
    // native video controls. This keeps shortcuts stable when focus moves.
    window.addEventListener("keydown", handleGlobalKeydown, true);
    window.addEventListener("keyup", handleGlobalKeyup, true);
    window.addEventListener("blur", () => {
      state.pendingRangeRow = null;
      state.pressedHotkeys.clear();
    });
    const flushAllOnExit = () => {
      flushProgressOnExit();
      flushSessionOnExit();
    };
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "hidden") flushAllOnExit();
    });
    window.addEventListener("pagehide", flushAllOnExit);
    window.addEventListener("beforeunload", flushAllOnExit);
  }

  async function initialize() {
    setupEvents();
    try {
      const health = await api("/api/health");
      $("healthStatus").textContent = health.ffmpeg && health.ffprobe ? "FFmpeg and FFprobe ready · local mode" : "FFmpeg/FFprobe not found";
      $("outputFolder").textContent = `Frames: ${health.output_dir}`;
    } catch (error) {
      $("healthStatus").textContent = "Server is running with limited functionality";
    }
    $("emptyStage").hidden = false;
  }

  initialize();
})();
