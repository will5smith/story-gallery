(() => {
  let stories = [];
  let filter = { type: "library", value: "all" };
  let searchQuery = "";
  let sortBy = "actress-asc";
  let newlyAddedSortOverride = false;
  let randomOrderMap = new Map();
  let activeReaderId = null;
  let activeFormat = "pdf";
  let activeLang = "te"; // "te" = primary html_path, "en" = tenglish_html_path (English | Telugu toggle)
  let editorGallery = []; // [{path, url}]
  let lightboxItems = [];
  let lightboxIndex = 0;
  let isLocked = false;

  const $ = (id) => document.getElementById(id);

  const removedPhotoUndoByStory = {};
  const removedTextUndoByStory = {};
  if ($("readerTextUndoBtn")) $("readerTextUndoBtn").addEventListener("click", () => undoLastTextRemoval(activeReaderId));

  function refreshTextUndoButton() {
    const btn = $("readerTextUndoBtn");
    if (!btn) return;
    const stack = (activeReaderId && removedTextUndoByStory[activeReaderId]) || [];
    btn.classList.toggle("hidden", !stack.length || $("readerOverlay").classList.contains("hidden"));
    btn.textContent = stack.length > 1 ? "↩ Undo Text (" + stack.length + ")" : "↩ Undo Text";
    const last = stack[stack.length - 1];
    btn.title = last && last.kind === "section"
      ? "Restore the last removed section"
      : (last && last.kind === "inline-edit" ? "Undo the last saved inline edit" : "Restore the last removed text");
  }

  async function undoLastTextRemoval(storyId) {
    const sid = storyId || activeReaderId;
    const stack = removedTextUndoByStory[sid] || [];
    if (!stack.length) return;
    const entry = stack.pop();
    refreshTextUndoButton();
    try {
      const res = await api("/api/stories/" + sid + "/html-text/undo", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ undo_id: entry.undo_id || "" }),
      });
      if (res && res.story) {
        updateLocalStory(res.story);
        if (activeReaderId === sid && activeFormat === "html" && res.story.html_url) {
          setReaderFrameUrl(cacheBust(readerHtmlUrl(res.story)));
        }
        showToast(entry.kind === "section" ? "Section restored!" : (entry.kind === "inline-edit" ? "Edit undone!" : "Text restored!"));
      }
    } catch (err) {
      showToast("Could not undo — that removal can no longer be restored.");
    }
    refreshTextUndoButton();
  }



  // ---------------------------------------------------------------------------
  // Inline Edit mode: fix typos, grammar and sentence structure in the reader.
  // ---------------------------------------------------------------------------
  let inlineEditOn = false;
  let inlineEditDirty = false;
  let inlineEditSaving = false;
  let inlineEditTarget = null; // { storyId, lang } captured when Edit mode starts

  function inlineEditApi() {
    try {
      const frame = $("readerFrame");
      const win = frame && frame.contentWindow;
      return win && win.__sgInlineEdit ? win.__sgInlineEdit : null;
    } catch (_) {
      return null;
    }
  }

  function setInlineEditStatus(text, kind) {
    const el = $("inlineEditStatus");
    if (!el) return;
    el.textContent = text || "";
    el.classList.toggle("is-dirty", kind === "dirty");
    el.classList.toggle("is-saved", kind === "saved");
  }

  function refreshInlineEditControls() {
    const btn = $("readerInlineEditBtn");
    const controls = $("inlineEditControls");
    const htmlView = !!activeReaderId && activeFormat === "html" && !$("readerOverlay").classList.contains("hidden");
    if (btn) {
      btn.classList.toggle("hidden", !htmlView || inlineEditOn);
      btn.classList.toggle("is-active", inlineEditOn);
      btn.setAttribute("aria-pressed", inlineEditOn ? "true" : "false");
    }
    if (controls) controls.classList.toggle("hidden", !(htmlView && inlineEditOn));
  }

  function enableInlineEditInFrame() {
    const api = inlineEditApi();
    if (!api) return false;
    api.enable();
    return true;
  }

  function enterInlineEdit() {
    if (inlineEditOn || !activeReaderId || activeFormat !== "html") return;
    if (!enableInlineEditInFrame()) {
      showToast("The story is still loading — try Edit again in a moment.");
      return;
    }
    inlineEditOn = true;
    inlineEditDirty = false;
    inlineEditTarget = { storyId: activeReaderId, lang: activeLang };
    setInlineEditStatus("Editing — click any text to fix it", "");
    refreshInlineEditControls();
  }

  function exitInlineEditState() {
    inlineEditOn = false;
    inlineEditDirty = false;
    inlineEditTarget = null;
    refreshInlineEditControls();
  }

  // Returns true if it is OK to leave the current view. Discards unsaved edits
  // only after confirmation (or silently when confirmLeave is false).
  function guardInlineEditLeave(confirmLeave = true) {
    if (!inlineEditOn) return true;
    if (inlineEditDirty && confirmLeave && !window.confirm("You have unsaved story edits. Discard them?")) return false;
    const api = inlineEditApi();
    if (api) { try { api.disable(); } catch (_) {} }
    exitInlineEditState();
    return true;
  }

  function cancelInlineEdit() {
    if (!inlineEditOn) return;
    const wasDirty = inlineEditDirty;
    const s = stories.find((x) => x.id === activeReaderId);
    exitInlineEditState();
    if (s && activeFormat === "html") setReaderFrameUrl(cacheBust(readerHtmlUrl(s)));
    showToast(wasDirty ? "Edits discarded." : "Edit mode closed.");
  }

  async function saveInlineEdit() {
    if (!inlineEditOn || inlineEditSaving) return;
    const api = inlineEditApi();
    const target = inlineEditTarget;
    if (!api || !target) return;
    // Never save into a different story or language than the one Edit mode started on.
    if (target.storyId !== activeReaderId || target.lang !== activeLang || activeFormat !== "html") {
      guardInlineEditLeave(false);
      return;
    }
    const payload = api.collect();
    if (!payload.dirty) {
      exitInlineEditState();
      const s = stories.find((x) => x.id === activeReaderId);
      if (s) setReaderFrameUrl(cacheBust(readerHtmlUrl(s)));
      showToast("No changes to save.");
      return;
    }
    inlineEditSaving = true;
    setInlineEditStatus("Saving…", "");
    try {
      const qs = target.lang === "en" ? "?lang=en" : "";
      const res = await api_fetch_inline(target.storyId, qs, payload);
      if (res && res.story) updateLocalStory(res.story);
      if (res && res.undo_id) {
        const stack = (removedTextUndoByStory[target.storyId] = removedTextUndoByStory[target.storyId] || []);
        stack.push({ undo_id: res.undo_id, kind: "inline-edit" });
      }
      exitInlineEditState();
      const s = stories.find((x) => x.id === activeReaderId);
      if (s && activeFormat === "html") setReaderFrameUrl(cacheBust(readerHtmlUrl(s)));
      refreshTextUndoButton();
      if (res && res.changed) {
        showToast("Edits saved.", res.undo_id ? { label: "Undo", onClick: () => undoLastTextRemoval(target.storyId) } : undefined);
      } else {
        showToast("No changes to save.");
      }
    } catch (err) {
      setInlineEditStatus("Could not save — " + (err && err.message ? err.message : "error"), "dirty");
      showToast("Could not save edits: " + (err && err.message ? err.message : "error"));
    } finally {
      inlineEditSaving = false;
    }
  }

  async function api_fetch_inline(storyId, qs, payload) {
    return api("/api/stories/" + encodeURIComponent(storyId) + "/inline-edit" + qs, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ original_count: payload.original_count, blocks: payload.blocks }),
    });
  }

  if ($("readerInlineEditBtn")) $("readerInlineEditBtn").addEventListener("click", enterInlineEdit);
  if ($("inlineEditSaveBtn")) $("inlineEditSaveBtn").addEventListener("click", saveInlineEdit);
  if ($("inlineEditCancelBtn")) $("inlineEditCancelBtn").addEventListener("click", cancelInlineEdit);

  window.addEventListener("message", (e) => {
    if (!e.data || !inlineEditOn) return;
    const frame = $("readerFrame");
    if (!frame || e.source !== frame.contentWindow) return;
    if (e.data.type === "sg-edit-dirty") {
      inlineEditDirty = !!e.data.dirty;
      setInlineEditStatus(inlineEditDirty ? "Unsaved changes" : "Editing — click any text to fix it", inlineEditDirty ? "dirty" : "");
    } else if (e.data.type === "sg-edit-save") {
      saveInlineEdit();
    } else if (e.data.type === "sg-edit-cancel") {
      cancelInlineEdit();
    }
  });

  window.addEventListener("beforeunload", (e) => {
    if (inlineEditOn && inlineEditDirty) {
      e.preventDefault();
      e.returnValue = "";
    }
  });

  // Cmd/Ctrl+S while editing saves, even when focus is in the toolbar.
  window.addEventListener("keydown", (e) => {
    if (!inlineEditOn) return;
    if ((e.metaKey || e.ctrlKey) && !e.altKey && (e.key === "s" || e.key === "S")) {
      e.preventDefault();
      saveInlineEdit();
    }
  }, true);

  // Story ID reference: copy-to-clipboard pills (reader header + Edit Story modal).
  function legacyCopyText(text) {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.top = "-1000px";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (_) { ok = false; }
    ta.remove();
    return ok;
  }

  async function copyStoryId(id) {
    if (!id) return;
    let ok = false;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(id);
        ok = true;
      }
    } catch (_) { ok = false; }
    if (!ok) ok = legacyCopyText(id);
    showToast(ok ? "Copied ID: " + id : "Could not copy ID: " + id);
  }

  function setStoryIdPill(btn, id) {
    if (!btn) return;
    btn.dataset.storyId = id || "";
    btn.textContent = "";
    if (!id) return;
    const label = document.createElement("span");
    label.className = "story-id-pill-label";
    label.textContent = "ID";
    const value = document.createElement("span");
    value.className = "story-id-pill-value";
    value.textContent = id;
    const icon = document.createElement("span");
    icon.className = "story-id-pill-copy";
    icon.setAttribute("aria-hidden", "true");
    icon.textContent = "\u29C9";
    btn.append(label, value, icon);
  }

  document.addEventListener("click", (e) => {
    const pill = e.target.closest(".story-id-pill");
    if (!pill) return;
    e.preventDefault();
    e.stopPropagation();
    copyStoryId(pill.dataset.storyId || "");
  });

  // Story search also matches the story id (full or partial, case-insensitive; a leading "#" is ignored).
  function storyIdMatchesSearch(s) {
    const q = searchQuery.replace(/^#+/, "");
    return !!q && String(s.id || "").toLowerCase().includes(q);
  }

  function showToast(msg, action) {
    const t = $("toast");
    t.innerHTML = "";
    const span = document.createElement("span");
    span.textContent = msg;
    t.appendChild(span);
    if (action && action.label && typeof action.onClick === "function") {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "toast-action-btn";
      btn.textContent = action.label;
      btn.onclick = async () => {
        t.classList.add("hidden");
        clearTimeout(t._timer);
        await action.onClick();
      };
      t.appendChild(btn);
    }
    t.classList.remove("hidden");
    clearTimeout(t._timer);
    t._timer = setTimeout(() => t.classList.add("hidden"), action ? 9000 : 3000);
  }

  // Theme
  function initTheme() {
    const saved = localStorage.getItem("sg-theme");
    const dark = saved ? saved === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;
    document.documentElement.setAttribute("data-theme", dark ? "dark" : "light");
    $("themeToggle").textContent = dark ? "☀" : "☾";
  }

  $("themeToggle").addEventListener("click", () => {
    const isDark = document.documentElement.getAttribute("data-theme") === "dark";
    const next = isDark ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("sg-theme", next);
    $("themeToggle").textContent = next === "dark" ? "☀" : "☾";
  });

  // Privacy Lock & SHA-256 PIN
  async function hashPin(pin) {
    const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode("sg-pin:" + pin));
    return Array.from(new Uint8Array(buf)).map((b) => b.toString(16).padStart(2, "0")).join("");
  }

  function hasPin() {
    return !!localStorage.getItem("sg-pin-hash");
  }

  function setLocked(lock) {
    isLocked = lock;
    document.body.classList.toggle("privacy-locked", lock);
    $("privacyOverlay").classList.toggle("hidden", !lock);
    $("unlockError").classList.add("hidden");
    if (lock) {
      const pinSet = hasPin();
      $("unlockForm").classList.toggle("hidden", !pinSet);
      $("quickUnlockBtn").classList.toggle("hidden", pinSet);
      $("privacySub").innerHTML = pinSet
        ? "Enter your passcode to unlock Story Gallery."
        : "Press <strong>L</strong> or click Unlock to resume.";
      $("unlockPinInput").value = "";
      if (pinSet) setTimeout(() => $("unlockPinInput").focus(), 50);
    }
  }

  function togglePrivacyLock() {
    if (isLocked) {
      if (!hasPin()) setLocked(false);
    } else {
      setLocked(true);
    }
  }

  $("privacyBtn").addEventListener("click", togglePrivacyLock);
  $("readerLockBtn").addEventListener("click", togglePrivacyLock);
  $("quickUnlockBtn").addEventListener("click", () => setLocked(false));

  $("unlockForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const val = $("unlockPinInput").value;
    const h = await hashPin(val);
    if (h === localStorage.getItem("sg-pin-hash")) {
      setLocked(false);
    } else {
      $("unlockError").textContent = "Incorrect passcode";
      $("unlockError").classList.remove("hidden");
      $("unlockPinInput").select();
    }
  });

  $("pinSetupBtn").addEventListener("click", () => {
    $("newPinInput").value = "";
    $("pinModalOverlay").classList.remove("hidden");
    setTimeout(() => $("newPinInput").focus(), 50);
  });
  $("pinModalClose").addEventListener("click", () => $("pinModalOverlay").classList.add("hidden"));
  $("pinCancelBtn").addEventListener("click", () => $("pinModalOverlay").classList.add("hidden"));
  $("clearPinBtn").addEventListener("click", () => {
    localStorage.removeItem("sg-pin-hash");
    $("pinModalOverlay").classList.add("hidden");
    showToast("Passcode removed — L now toggles instant blur.");
  });
  $("savePinBtn").addEventListener("click", async () => {
    const val = $("newPinInput").value.trim();
    if (!val) {
      localStorage.removeItem("sg-pin-hash");
      showToast("Instant blur mode active (no PIN).");
    } else {
      localStorage.setItem("sg-pin-hash", await hashPin(val));
      showToast("Passcode saved! Press L anytime to lock.");
    }
    $("pinModalOverlay").classList.add("hidden");
  });

  // Homepage card size: S / M / L / XL segmented pill (cards are always Portrait)
  const HOME_SIZE_KEY = "sg_home_card_size";
  const HOME_SIZE_PX = { 1: 160, 2: 205, 3: 250, 4: 330 }; // L = previous default (250px)
  function legacyZoomToSize(raw) {
    const px = parseFloat(raw);
    if (!Number.isFinite(px)) return 3;
    let best = 3;
    let bestDiff = Infinity;
    Object.keys(HOME_SIZE_PX).forEach((k) => {
      const d = Math.abs(HOME_SIZE_PX[k] - px);
      if (d < bestDiff) { bestDiff = d; best = Number(k); }
    });
    return best;
  }
  function applyHomeCardSize(value) {
    let v = parseInt(value, 10);
    if (!HOME_SIZE_PX[v]) v = 3;
    document.documentElement.style.setProperty("--tile-size", HOME_SIZE_PX[v] + "px");
    document.documentElement.dataset.homeCardSize = String(v);
    document.querySelectorAll("#homeCardSizeGroup .size-pill-btn, #dlSizeGroup .size-pill-btn").forEach((b) => {
      const on = b.dataset.size === String(v);
      b.classList.toggle("active", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
    return v;
  }
  (function initHomeCardSize() {
    let v = null;
    try {
      const saved = localStorage.getItem(HOME_SIZE_KEY);
      if (saved && HOME_SIZE_PX[parseInt(saved, 10)]) v = parseInt(saved, 10);
      else {
        const legacy = localStorage.getItem("sg-zoom");
        if (legacy) v = legacyZoomToSize(legacy);
      }
    } catch (_) {}
    applyHomeCardSize(v || 3);
    // Homepage cards are permanently Portrait: drop any old square/fit preference.
    try {
      ["sg-aspect", "sg_aspect", "sg-aspect-mode"].forEach((k) => localStorage.removeItem(k));
    } catch (_) {}
    $("photoGrid").classList.remove("square-mode", "fit-mode");
  })();
  $("homeCardSizeGroup").addEventListener("click", (e) => {
    const btn = e.target.closest(".size-pill-btn");
    if (!btn) return;
    const v = applyHomeCardSize(btn.dataset.size);
    try { localStorage.setItem(HOME_SIZE_KEY, String(v)); } catch (_) {}
  });

  $("sidebarToggle").addEventListener("click", () => $("sidebar").classList.toggle("open"));
  $("searchInput").addEventListener("input", (e) => { searchQuery = e.target.value.trim().toLowerCase(); if (homeSection === "photos" && photosTab === "downloads") renderDownloadsGrid(); else renderHome(); });
  $("sortSelect").addEventListener("change", (e) => {
    if (homeSection === "actresses" && !actressDetail) {
      actressSort = e.target.value;
      if (actressSort === "random") reshuffleActresses();
      renderActressesSection();
      return;
    }
    sortBy = e.target.value;
    if (filter.type === "library" && filter.value === "newly") newlyAddedSortOverride = true;
    if (sortBy === "random") reshuffleStories();
    renderHome();
  });

  if ($("shuffleBtn")) {
    $("shuffleBtn").addEventListener("click", () => {
      if (homeSection === "actresses" && !actressDetail) {
        actressSort = "random";
        $("sortSelect").value = "random";
        reshuffleActresses();
        renderActressesSection();
        return;
      }
      sortBy = "random";
      if (filter.type === "library" && filter.value === "newly") newlyAddedSortOverride = true;
      $("sortSelect").value = "random";
      reshuffleStories();
      renderHome();
    });
  }

  if ($("readerRedistributeBtn")) {
    $("readerRedistributeBtn").addEventListener("click", async () => {
      const s = stories.find((x) => x.id === activeReaderId);
      if (!s || !s.has_html) return;
      const btn = $("readerRedistributeBtn");
      btn.disabled = true;
      btn.textContent = "Redistributing…";
      try {
        const res = await api(`/api/stories/${s.id}/html-images/redistribute` + editLangQuery(), { method: "POST" });
        if (res && res.story) {
          const stack = (removedPhotoUndoByStory[s.id] = removedPhotoUndoByStory[s.id] || []);
          stack.push({ undo_id: res.undo_id || "", path: "" });
          updateLocalStory(res.story);
          if (activeFormat === "html" && res.story.html_url) {
            setReaderFrameUrl(cacheBust(readerHtmlUrl(res.story)));
          }
          showToast(`Redistributed ${res.count || 0} photos evenly across the story.`, {
            label: "Undo",
            onClick: () => undoLastPhotoRemoval(s.id),
          });
        }
      } catch (err) {
        showToast("Could not redistribute photos.");
      } finally {
        btn.disabled = false;
        btn.textContent = "⇄ Redistribute";
      }
    });
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
    return data;
  }

  // Sync Library button
  $("syncBtn").addEventListener("click", async () => {
    $("syncBtn").textContent = "↻ Syncing…";
    try {
      const res = await api("/api/sync-library", { method: "POST" });
      stories = res.stories || stories;
      renderSidebar();
      renderHome();
      populateDatalists();
      showToast(res.added_count ? `Imported ${res.added_count} new ${res.added_count === 1 ? "story" : "stories"} from ~/StoryLibrary` : "Library is already up to date.");
    } catch (err) {
      showToast("Sync failed: " + err.message);
    } finally {
      $("syncBtn").textContent = "↻ Sync";
    }
  });

  async function loadStories() {
    const data = await api("/api/stories");
    stories = data.stories || [];
    renderSidebar();
    renderHome();
    populateDatalists();
    refreshPhotosPickers();
    applySectionFromUrl();
    await syncReaderFromUrl();
  }

  // --- URL <-> open story sync (so refresh keeps the current story open) -----
  function readStoryFromUrl() {
    const raw = (location.hash || "").replace(/^#/, "");
    if (!raw) return null;
    const params = new URLSearchParams(raw);
    const id = params.get("story");
    if (!id) return null;
    return { id, fmt: params.get("fmt") || "", lang: params.get("lang") || "" };
  }

  function storyHash(id, fmt) {
    let h = "#story=" + encodeURIComponent(id);
    if (fmt) h += "&fmt=" + encodeURIComponent(fmt);
    if (id && id === activeReaderId && activeLang === "en") h += "&lang=en";
    return h;
  }

  function writeStoryUrl(id, fmt, mode) {
    const url = location.pathname + location.search + (id ? storyHash(id, fmt) : "");
    const state = { sgStory: id || null };
    try {
      if (mode === "push") history.pushState(state, "", url);
      else history.replaceState(state, "", url);
    } catch (_) {}
  }

  function formatAllowed(s, fmt) {
    if (fmt === "html") return !!s.has_html;
    if (fmt === "pdf") return !!s.has_pdf;
    return false;
  }

  // Default reader format: HTML, else PDF, else "none" (story has no HTML/PDF file).
  // Legacy "photos" URLs are not allowed any more, so they fall back to the default.
  function defaultFormat(s) {
    return s.has_html ? "html" : (s.has_pdf ? "pdf" : "none");
  }

  // Dual-language stories: primary html_path (Telugu) plus tenglish_html_path (Tenglish/English).
  function hasTenglish(s) {
    return !!(s && s.has_html && s.has_tenglish && s.tenglish_html_url);
  }

  function readerHtmlUrl(s) {
    if (activeLang === "en" && hasTenglish(s)) return s.tenglish_html_url;
    return (s && s.html_url) || "";
  }

  function cacheBust(url) {
    if (!url) return "about:blank";
    return url + (url.includes("?") ? "&" : "?") + "t=" + Date.now();
  }

  function editLangQuery() {
    return activeLang === "en" ? "?lang=en" : "";
  }

  function rememberedLang(id) {
    try { return sessionStorage.getItem("sg-lang-" + id) || ""; } catch (_) { return ""; }
  }

  function rememberLang(id, lang) {
    try { sessionStorage.setItem("sg-lang-" + id, lang); } catch (_) {}
  }

  function pickLang(s, wanted) {
    if (!hasTenglish(s)) return "te";
    if (wanted === "en" || wanted === "te") return wanted;
    const saved = rememberedLang(s.id);
    return saved === "en" ? "en" : "te";
  }

  function urlFormat(fmt) {
    return fmt === "html" || fmt === "pdf" ? fmt : "";
  }

  async function syncReaderFromUrl() {
    // Browser Back/Forward: discard unsaved inline edits cleanly (no prompt, so history stays consistent).
    if (inlineEditOn) guardInlineEditLeave(false);
    const target = readStoryFromUrl();
    if (!target) {
      if (activeReaderId) closeReader({ fromHistory: true });
      else applySectionFromUrl();
      return;
    }
    const s = stories.find((x) => x.id === target.id);
    if (!s) {
      if (activeReaderId) closeReader({ fromHistory: true });
      writeStoryUrl(null, null, "replace");
      return;
    }
    if (activeReaderId === s.id) {
      const wantLang = hasTenglish(s) && target.lang === "en" ? "en" : (hasTenglish(s) && target.lang === "te" ? "te" : activeLang);
      if (wantLang !== activeLang) {
        activeLang = wantLang;
        rememberLang(s.id, activeLang);
        syncReaderChrome(s);
        loadReaderView(s);
      }
      if (target.fmt && target.fmt !== activeFormat && formatAllowed(s, target.fmt)) {
        activeFormat = target.fmt;
        syncReaderChrome(s);
        loadReaderView(s);
        renderPhotosPanel(s);
      } else if (target.fmt && target.fmt !== urlFormat(activeFormat)) {
        // Legacy/unavailable format in the URL (e.g. fmt=photos): normalize the hash.
        writeStoryUrl(s.id, urlFormat(activeFormat), "replace");
      }
      return;
    }
    await openReader(s.id, { fromHistory: true, format: target.fmt, lang: target.lang });
  }

  window.addEventListener("popstate", () => { syncReaderFromUrl(); });
  window.addEventListener("hashchange", () => { syncReaderFromUrl(); });


  function storyActresses(s) {
    const list = Array.isArray(s.actresses)
      ? s.actresses.filter((a) => typeof a === "string" && a.trim()).map((a) => a.trim())
      : [];
    if (list.length) return [...new Set(list)];
    return s.actress ? [s.actress] : [];
  }

  function editedStoryActresses(existing, actress) {
    if (!existing) return actress ? [actress] : [];
    const current = storyActresses(existing);
    const previous = (existing.actress || "").trim();
    if (previous !== actress && current.length <= 1) return actress ? [actress] : [];
    return current;
  }

  function populateDatalists() {
    const albums = [...new Set(stories.map((s) => s.album).filter(Boolean))].sort();
    const actresses = [...new Set(stories.reduce((all, s) => all.concat(storyActresses(s)), []))].sort();
    $("albumDatalist").innerHTML = albums.map((a) => `<option value="${esc(a)}"></option>`).join("");
    $("actressDatalist").innerHTML = actresses.map((a) => `<option value="${esc(a)}"></option>`).join("");
  }

  function esc(str) {
    return String(str || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function renderSidebar() {
    const activeStories = stories.filter((s) => !s.backlog);
    const backlogStories = stories.filter((s) => s.backlog);
    $("count-all").textContent = activeStories.length;
    $("count-fav").textContent = activeStories.filter((s) => s.favorite).length;
    $("count-recent").textContent = activeStories.filter((s) => s.last_opened > 0).length;
    if ($("count-newly")) $("count-newly").textContent = activeStories.length;
    $("count-unread").textContent = activeStories.filter((s) => s.status === "unread").length;
    $("count-reading").textContent = activeStories.filter((s) => s.status === "reading").length;
    $("count-finished").textContent = activeStories.filter((s) => s.status === "finished").length;
    $("count-backlog").textContent = backlogStories.length;

    const albumCounts = {};
    const actressCounts = {};
    activeStories.forEach((s) => {
      if (s.album) albumCounts[s.album] = (albumCounts[s.album] || 0) + 1;
      storyActresses(s).forEach((name) => {
        actressCounts[name] = (actressCounts[name] || 0) + 1;
      });
    });

    $("albumNav").innerHTML = Object.entries(albumCounts)
      .sort((a, b) => a[0].localeCompare(b[0]))
      .map(([name, cnt]) => `<button class="nav-item" data-filter-type="album" data-filter-value="${esc(name)}"><span class="nav-ico">▤</span><span>${esc(name)}</span><span class="nav-count">${cnt}</span></button>`)
      .join("");

    $("actressNav").innerHTML = Object.entries(actressCounts)
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
      .map(([name, cnt]) => `<button class="nav-item" data-filter-type="actress" data-filter-value="${esc(name)}"><span class="nav-ico">◉</span><span>${esc(name)}</span><span class="nav-count">${cnt}</span></button>`)
      .join("");

    document.querySelectorAll(".nav-item").forEach((btn) => {
      const isAct = btn.dataset.filterType === filter.type && btn.dataset.filterValue === filter.value;
      btn.classList.toggle("active", isAct);
      btn.onclick = () => {
        filter = { type: btn.dataset.filterType, value: btn.dataset.filterValue };
        if (filter.type === "library" && filter.value === "newly") newlyAddedSortOverride = false;
        $("sidebar").classList.remove("open");
        renderSidebar();
        if (homeSection !== "stories") setHomeSection("stories", { history: "push" });
        else renderHome();
      };
    });
  }

  function reshuffleStories() {
    const ids = stories.map((s) => s.id);
    for (let i = ids.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [ids[i], ids[j]] = [ids[j], ids[i]];
    }
    randomOrderMap = new Map(ids.map((id, idx) => [id, idx]));
  }

  function storyCreatedAt(s) {
    const n = Number(s && s.created_at);
    return Number.isFinite(n) && n > 0 ? n : 0;
  }

  function getFilteredStories() {
    let list = stories.filter((s) => {
      if (filter.type === "backlog") {
        if (!s.backlog) return false;
      } else {
        if (s.backlog) return false;
      }
      if (filter.type === "library") {
        if (filter.value === "favorites" && !s.favorite) return false;
        if (filter.value === "recent" && !s.last_opened) return false;
      } else if (filter.type === "status" && s.status !== filter.value) return false;
      else if (filter.type === "album" && s.album !== filter.value) return false;
      else if (filter.type === "actress" && !storyActresses(s).includes(filter.value)) return false;

      if (searchQuery) {
        const hay = `${s.title} ${s.actress} ${storyActresses(s).join(" ")} ${s.album} ${(s.tags || []).join(" ")} ${s.notes}`.toLowerCase();
        if (!hay.includes(searchQuery) && !storyIdMatchesSearch(s)) return false;
      }
      return true;
    });

    if (sortBy === "random" && randomOrderMap.size === 0 && stories.length) {
      reshuffleStories();
    }
    const orderBy = (filter.type === "library" && filter.value === "newly" && !newlyAddedSortOverride) ? "newest" : sortBy;
    list.sort((a, b) => {
      if (orderBy === "random") {
        const ra = randomOrderMap.has(a.id) ? randomOrderMap.get(a.id) : 999999;
        const rb = randomOrderMap.has(b.id) ? randomOrderMap.get(b.id) : 999999;
        return ra - rb;
      }
      if (orderBy === "recent") return (b.last_opened || 0) - (a.last_opened || 0) || storyCreatedAt(b) - storyCreatedAt(a);
      if (orderBy === "title") return a.title.localeCompare(b.title);
      if (orderBy === "actress-asc" || orderBy === "actress") return (displayCardActress(a) || "zzz").localeCompare(displayCardActress(b) || "zzz") || a.title.localeCompare(b.title);
      if (orderBy === "actress-desc") return (displayCardActress(b) || "").localeCompare(displayCardActress(a) || "") || a.title.localeCompare(b.title);
      if (orderBy === "photos-desc") return (b.gallery?.length || 0) - (a.gallery?.length || 0) || a.title.localeCompare(b.title);
      if (orderBy === "photos-asc") return (a.gallery?.length || 0) - (b.gallery?.length || 0) || a.title.localeCompare(b.title);
      return storyCreatedAt(b) - storyCreatedAt(a);
    });
    return list;
  }

  function viewHeading() {
    if (filter.type === "backlog") return "To Build Later";
    if (filter.type === "library") return { all: "All Stories", favorites: "Favorites", recent: "Recently Read", newly: "Newly added" }[filter.value] || "All Stories";
    if (filter.type === "status") return filter.value.charAt(0).toUpperCase() + filter.value.slice(1);
    return filter.value;
  }

  function normPersonName(str) {
    return (str || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  }

  function isMultiActressText(str) {
    const s = (str || "").trim();
    if (!s) return false;
    if (s.toLowerCase() === "multiple") return true;
    return /[,&/+]|\band\b/i.test(s);
  }

  function splitTitlePrefix(raw) {
    const m = (raw || "").trim().match(/^(.+?)\s+[—–-]\s+(.+)$/);
    return m ? { prefix: m[1].trim(), rest: m[2].trim() } : null;
  }

  function displayCardActress(s) {
    const act = (s.actress || "").trim();
    if (isMultiActressText(act)) return "Multiple";
    const split = splitTitlePrefix(s.title);
    if (split && isMultiActressText(split.prefix)) return "Multiple";
    return act;
  }

  function displayStoryTitle(s) {
    const raw = (s.title || "").trim();
    if (!raw) return "";
    const split = splitTitlePrefix(raw);
    if (split) {
      const normPref = normPersonName(split.prefix);
      const normAct = normPersonName(s.actress);
      if (
        isMultiActressText(split.prefix) ||
        (normAct && (normPref === normAct || normPref.includes(normAct) || normAct.includes(normPref)))
      ) {
        return split.rest;
      }
    }
    return raw;
  }

  function syncStorySortSelect() {
    if (homeSection !== "stories") return;
    if ($("sortSelect").dataset.mode === "actresses") return;
    const shown = (filter.type === "library" && filter.value === "newly" && !newlyAddedSortOverride) ? "newest" : sortBy;
    if ([...$("sortSelect").options].some((o) => o.value === shown)) $("sortSelect").value = shown;
  }

  function renderGrid() {
    syncStorySortSelect();
    const list = getFilteredStories();
    $("viewTitle").textContent = viewHeading();
    $("viewCount").textContent = `${list.length} ${list.length === 1 ? "story" : "stories"}`;

    const grid = $("photoGrid");
    const empty = $("emptyState");
    if (!list.length) {
      grid.innerHTML = "";
      empty.classList.remove("hidden");
      return;
    }
    empty.classList.add("hidden");

    grid.innerHTML = list
      .map((s) => {
        const lang = s.language || "English";
        const gCount = (s.gallery || []).length;
        const media = s.cover_url
          ? `<img src="${esc(s.cover_url)}" loading="lazy" alt="${esc(s.title)}" />`
          : `<div class="photo-fallback"><span>📖</span></div>`;
        const subMeta = displayCardActress(s);
        return `
          <article class="photo-card" data-id="${esc(s.id)}">
            <div class="photo-media">
              ${media}
              <div class="card-hover-layer">
                <div class="card-hover-top">
                  <span class="card-photo-count">${(s.gallery || []).length} ${(s.gallery || []).length === 1 ? "photo" : "photos"}</span>
                  <div class="card-hover-actions">
                    <button class="card-action-btn ${s.favorite ? "is-fav" : ""}" data-action="fav">${s.favorite ? "♥" : "♡"}</button>
                    <button class="card-action-btn" data-action="edit">✎</button>
                  </div>
                </div>
                <div class="card-hover-bottom">
                  <div class="hover-meta-col">
                    <div class="hover-sub">${esc(subMeta)}</div>
                  </div>
                  <span class="hover-pill">${esc(lang)}</span>
                </div>
              </div>
            </div>
            <div class="card-hover-story-name">${esc(displayStoryTitle(s))}</div>
          </article>`;
      })
      .join("");

    grid.querySelectorAll(".photo-card").forEach((card) => {
      const id = card.dataset.id;
      card.addEventListener("click", (e) => {
        const actBtn = e.target.closest("[data-action]");
        if (actBtn) {
          e.stopPropagation();
          const st = stories.find((x) => x.id === id);
          if (!st) return;
          if (actBtn.dataset.action === "fav") toggleFavorite(st);
          if (actBtn.dataset.action === "edit") openEditor(st);
          return;
        }
        openReader(id);
      });
    });
  }

  async function toggleFavorite(story) {
    const res = await api(`/api/stories/${story.id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ favorite: !story.favorite }),
    });
    updateLocalStory(res.story);
  }

  function updateLocalStory(updated) {
    const idx = stories.findIndex((s) => s.id === updated.id);
    if (idx >= 0) stories[idx] = updated;
    else stories.unshift(updated);
    renderSidebar();
    renderHome();
    populateDatalists();
    if (activeReaderId === updated.id) {
      syncReaderChrome(updated);
      renderPhotosPanel(updated);
    }
  }

  // Reader + Photo Strip + Lightbox
  async function openReader(id, opts = {}) {
    const s = stories.find((x) => x.id === id);
    if (!s) return;
    if (!guardInlineEditLeave(!opts.fromHistory)) return;
    const wasOpen = !!activeReaderId && !$("readerOverlay").classList.contains("hidden");
    activeReaderId = id;
    activeFormat = defaultFormat(s);
    if (opts.format && formatAllowed(s, opts.format)) activeFormat = opts.format;
    if (opts.fromHistory) {
      // Restored from the URL/history: the hash decides (no lang=en means Telugu).
      activeLang = pickLang(s, opts.lang === "en" ? "en" : "te");
    } else {
      // Fresh open from the library: honour the last choice made in this session.
      activeLang = pickLang(s, opts.lang || "");
    }
    // Opening from the homepage adds a history entry (so Back closes the reader);
    // switching stories inside the reader or restoring from the URL replaces it.
    if (opts.fromHistory || wasOpen) writeStoryUrl(id, urlFormat(activeFormat), "replace");
    else writeStoryUrl(id, urlFormat(activeFormat), "push");
    // Stories without an HTML/PDF file show a placeholder and open the Photos Panel automatically.
    panelOpen = activeFormat === "none";
    panelTab = "story";
    panelStoryId = null;
    $("readerOverlay").classList.remove("hidden");
    refreshTextUndoButton();
    syncReaderChrome(s);
    loadReaderView(s);
    renderPhotosPanel(s);

    try {
      const res = await api(`/api/stories/${id}/opened`, { method: "POST" });
      updateLocalStory(res.story);
    } catch (_) {}
  }

  function syncReaderChrome(s) {
    $("readerTitle").textContent = s.title;
    $("readerSub").textContent = [s.actress, s.album].filter(Boolean).join(" · ");
    const rid = $("readerStoryId");
    setStoryIdPill(rid, s.id);
    rid.classList.toggle("hidden", !s.id);
    $("readerStatus").value = s.status || "unread";
    $("readerFav").textContent = s.favorite ? "♥" : "♡";
    $("readerFav").classList.toggle("is-fav", !!s.favorite);

    const dual = hasTenglish(s);
    if (!dual) activeLang = "te";
    $("segEnglish").classList.toggle("hidden", !dual);
    $("segTelugu").classList.toggle("hidden", !dual);
    // Dual-language stories get the English | Telugu toggle instead of HTML | PDF.
    $("segPdf").classList.toggle("hidden", dual || !s.has_pdf);
    // A lone "HTML" button is not useful: only show HTML when there is a PDF to switch to.
    $("segHtml").classList.toggle("hidden", dual || !s.has_html || !s.has_pdf);
    // Show the switch for dual-language stories, HTML+PDF stories, or PDF-only stories.
    $("formatSwitch").classList.toggle("hidden", !(dual || s.has_pdf));

    $("formatSwitch").querySelectorAll(".seg-btn").forEach((b) => {
      if (b.dataset.lang) b.classList.toggle("active", dual && b.dataset.lang === activeLang);
      else b.classList.toggle("active", !dual && b.dataset.fmt === activeFormat);
    });
    refreshInlineEditControls();
  }

  async function removePhotoFromActiveStory(photoPath) {
    const s = stories.find((x) => x.id === activeReaderId);
    if (!s) return;
    let res;
    if (s.has_html) {
      res = await api(`/api/stories/${s.id}/html-images/remove` + editLangQuery(), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: photoPath }),
      });
    } else {
      const nextGallery = (s.gallery_paths || []).filter((p) => p !== photoPath);
      const payload = { gallery_paths: nextGallery };
      if (s.cover_path === photoPath) {
        payload.cover_path = nextGallery[0] || "";
      }
      res = await api(`/api/stories/${s.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    }
    const stack = (removedPhotoUndoByStory[s.id] = removedPhotoUndoByStory[s.id] || []);
    stack.push({
      undo_id: res.undo_id || "",
      path: photoPath,
      prev_gallery_paths: s.has_html ? null : [...(s.gallery_paths || [])],
      prev_cover_path: s.has_html ? null : (s.cover_path || ""),
    });
    updateLocalStory(res.story);
    if (activeFormat === "none") loadReaderView(res.story);
    else if (activeFormat === "html" && res.story.html_url) {
      setReaderFrameUrl(cacheBust(readerHtmlUrl(res.story)));
    }
    showToast(res.removed_from_html ? "Photo removed from story & gallery." : "Photo removed from gallery.", {
      label: "Undo",
      onClick: () => undoLastPhotoRemoval(s.id),
    });
    return res.story;
  }

  async function undoLastPhotoRemoval(storyId) {
    const sid = storyId || activeReaderId;
    const stack = removedPhotoUndoByStory[sid] || [];
    if (!stack.length) return;
    const entry = stack.pop();
    const s = stories.find((x) => x.id === sid);
    if (!s) return;
    let res;
    if (s.has_html) {
      res = await api(`/api/stories/${sid}/html-images/undo` + editLangQuery(), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ undo_id: entry.undo_id, path: entry.path }),
      });
    } else if (entry.prev_gallery_paths) {
      res = await api(`/api/stories/${sid}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          gallery_paths: entry.prev_gallery_paths,
          cover_path: entry.prev_cover_path || "",
        }),
      });
    }
    if (res && res.story) {
      updateLocalStory(res.story);
      if (!$("lightboxOverlay").classList.contains("hidden")) {
        lightboxItems = res.story.gallery || [];
        if (lightboxItems.length) {
          lightboxIndex = Math.min(lightboxIndex, lightboxItems.length - 1);
          syncLightbox();
        }
      }
      if (activeFormat === "none") loadReaderView(res.story);
      else if (activeFormat === "html" && res.story.html_url) {
        setReaderFrameUrl(cacheBust(readerHtmlUrl(res.story)));
      }
      showToast("Photo restored!");
    }
  }

  async function addPhotosToActiveStory(newPaths) {
    const s = stories.find((x) => x.id === activeReaderId);
    if (!s || !newPaths.length) return;
    let res;
    if (s.has_html) {
      res = await api(`/api/stories/${s.id}/html-images/add` + editLangQuery(), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ paths: newPaths }),
      });
    } else {
      const merged = [...new Set([...(s.gallery_paths || []), ...newPaths])];
      const payload = { gallery_paths: merged };
      if (!s.cover_path) payload.cover_path = merged[0];
      res = await api(`/api/stories/${s.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    }
    updateLocalStory(res.story);
    if (activeFormat === "none") loadReaderView(res.story);
    else if (activeFormat === "html" && res.story.html_url) {
      setReaderFrameUrl(cacheBust(readerHtmlUrl(res.story)));
    }
    const n = newPaths.length;
    showToast(res.added_to_html ? `Added ${n} ${n === 1 ? "photo" : "photos"} to story & gallery!` : `Added ${n} ${n === 1 ? "photo" : "photos"}!`);
  }

  window.addEventListener("message", (e) => {
    if (e.data && e.data.type === "story-updated" && e.data.story) {
      if (e.data.text_undo_id) {
        const sid = e.data.story.id;
        const stack = (removedTextUndoByStory[sid] = removedTextUndoByStory[sid] || []);
        stack.push({ undo_id: e.data.text_undo_id, kind: e.data.text_kind || "text" });
        updateLocalStory(e.data.story);
        refreshTextUndoButton();
        showToast(e.data.message || "Selected text removed from story.", {
          label: "Undo",
          onClick: () => undoLastTextRemoval(sid),
        });
      } else if (e.data.undo_id || e.data.removed_path) {
        const sid = e.data.story.id;
        const stack = (removedPhotoUndoByStory[sid] = removedPhotoUndoByStory[sid] || []);
        stack.push({ undo_id: e.data.undo_id || "", path: e.data.removed_path || "" });
        updateLocalStory(e.data.story);
        showToast(e.data.message || "Photo removed from story.", {
          label: "Undo",
          onClick: () => undoLastPhotoRemoval(sid),
        });
      } else {
        updateLocalStory(e.data.story);
        if (e.data.message) showToast(e.data.message);
      }
    } else if (e.data && e.data.type === "story-toast" && e.data.message) {
      showToast(e.data.message);
    }
  });

  // ---------------------------------------------------------------------------
  // Right-hand Photos Panel (replaces the old bottom Photo Strip + Apple Photos modal)
  // ---------------------------------------------------------------------------
  let apAlbums = [];
  let apHideAdded = false;
  let apCurrentItems = [];
  let panelOpen = false;
  let panelTab = "story"; // default tab; remembered while the reader stays open
  let panelStoryId = null; // story the Apple Photos tab was last prepared for
  let panelApAdding = new Set();
  let lightboxSource = "story"; // "story" (gallery photos) or "apple" (album photos)

  const AP_SESSION_KEY = "sg_ap_added_by_story_v1";
  function loadApSessionMap() {
    try { return JSON.parse(sessionStorage.getItem(AP_SESSION_KEY) || "{}"); } catch (_) { return {}; }
  }
  function saveApSessionMap(map) {
    try { sessionStorage.setItem(AP_SESSION_KEY, JSON.stringify(map)); } catch (_) {}
  }
  function _baseKey(p) {
    const fn = String(p || "").split("/").pop().split("?")[0].toLowerCase();
    return fn.replace(/\.[^.]+$/, "");
  }
  function getAddedKeysForActiveStory() {
    const keys = new Set();
    const sid = activeReaderId || "_global";
    const sMap = loadApSessionMap();
    (sMap[sid] || []).forEach((k) => keys.add(k));
    // Also cross-check all photos already in the story's gallery/HTML
    const activeStory = stories.find((x) => x.id === activeReaderId);
    if (activeStory && Array.isArray(activeStory.gallery)) {
      activeStory.gallery.forEach((g) => {
        const gp = g.path || g.url || "";
        if (gp) {
          keys.add(gp);
          const fn = gp.split("/").pop().split("?")[0].toLowerCase();
          if (fn) keys.add(fn);
          const bk = _baseKey(gp);
          if (bk) keys.add(bk);
        }
      });
    }
    return keys;
  }
  function recordAddedApPhotos(paths) {
    const sid = activeReaderId || "_global";
    const sMap = loadApSessionMap();
    const set = new Set(sMap[sid] || []);
    paths.forEach((p) => {
      set.add(p);
      const fn = String(p).split("/").pop().toLowerCase();
      if (fn) set.add(fn);
      const bk = _baseKey(p);
      if (bk) set.add(bk);
    });
    sMap[sid] = [...set];
    saveApSessionMap(sMap);
  }
  function isApItemAlreadyAdded(item, addedKeys) {
    if (addedKeys.has(item.path)) return true;
    const fn = (item.name || "").toLowerCase();
    if (fn && addedKeys.has(fn)) return true;
    const bk = _baseKey(item.name || item.path);
    if (bk && addedKeys.has(bk)) return true;
    return false;
  }

  function isPhotosPanelOpen() {
    return panelOpen && !$("photosPanel").classList.contains("hidden");
  }

  function syncPhotosPanelChrome() {
    const btn = $("readerPhotosPanelBtn");
    btn.classList.toggle("is-active", panelOpen);
    btn.setAttribute("aria-pressed", panelOpen ? "true" : "false");
    $("readerBody").classList.toggle("panel-open", panelOpen);
    $("photosPanel").classList.toggle("hidden", !panelOpen);
    $("panelTabApple").classList.toggle("active", panelTab === "apple");
    $("panelTabStory").classList.toggle("active", panelTab === "story");
    $("panelApplePane").classList.toggle("hidden", panelTab !== "apple");
    $("panelStoryPane").classList.toggle("hidden", panelTab !== "story");
  }

  function renderPhotosPanel(s) {
    const story = s || stories.find((x) => x.id === activeReaderId);
    syncPhotosPanelChrome();
    if (!story) return;
    const n = (story.gallery || []).length;
    $("panelTabStory").textContent = "Story Photos (" + n + ")";
    renderPanelStoryPhotos(story);
    if (panelOpen && panelTab === "apple" && apCurrentItems.length) renderPanelApGrid();
  }

  async function openPhotosPanel(tab) {
    if (tab) panelTab = tab;
    panelOpen = true;
    const s = stories.find((x) => x.id === activeReaderId);
    renderPhotosPanel(s);
    if (panelTab === "apple") await preparePanelApplePhotos(s);
  }

  function closePhotosPanel() {
    panelOpen = false;
    syncPhotosPanelChrome();
  }

  function togglePhotosPanel() {
    if (!activeReaderId) return;
    if (panelOpen) closePhotosPanel();
    else openPhotosPanel("story");
  }

  async function setPhotosPanelTab(tab) {
    panelTab = ["story", "apple"].includes(tab) ? tab : "story";
    const s = stories.find((x) => x.id === activeReaderId);
    renderPhotosPanel(s);
    if (panelTab === "apple") await preparePanelApplePhotos(s);
  }

  // --- Apple Photos tab -------------------------------------------------------
  function matchAlbumForStory(s) {
    if (!s || !apAlbums.length) return "";
    if (displayCardActress(s) === "Multiple") return "";
    const actress = (s.actress || "").trim().toLowerCase();
    if (!actress) return "";
    const exact = apAlbums.find((a) => a.toLowerCase() === actress);
    if (exact) return exact;
    const partial = apAlbums.find((a) => {
      const al = a.toLowerCase();
      return al.includes(actress) || (al.length >= 3 && actress.includes(al));
    });
    if (partial) return partial;
    const firstWord = actress.split(/\s+/)[0];
    if (firstWord.length >= 3) {
      const fm = apAlbums.find((a) => a.toLowerCase().includes(firstWord));
      if (fm) return fm;
    }
    return "";
  }

  function renderPanelAlbumOptions(selected) {
    const sel = $("panelApAlbumSelect");
    sel.innerHTML =
      '<option value="">Choose an album…</option>' +
      apAlbums.map((a) => '<option value="' + esc(a) + '">' + esc(a) + "</option>").join("");
    sel.value = selected && apAlbums.includes(selected) ? selected : "";
  }

  async function preparePanelApplePhotos(s) {
    if (!s) return;
    // The Find Web import shortcut opens a specific album itself; skip auto-matching meanwhile.
    if (apForcedAlbum) return;
    if (panelStoryId === s.id && (apAlbums.length || $("panelApAlbumSelect").options.length)) return;
    panelStoryId = s.id;
    apCurrentItems = [];
    apLoadedAlbum = "";
    $("panelApScroll").innerHTML = '<div class="ap-status">Loading Apple Photos albums…</div>';
    $("panelApFooter").innerHTML = "";
    if (!apAlbums.length) {
      try {
        const data = await api("/api/apple-photos/albums");
        apAlbums = (data.albums || []).map((a) => (typeof a === "string" ? a : a && a.name)).filter(Boolean);
      } catch (err) {
        $("panelApScroll").innerHTML = '<div class="ap-status">Could not read Apple Photos albums.</div>';
        return;
      }
    }
    if (panelStoryId !== s.id || activeReaderId !== s.id) return;
    if (!apAlbums.length) {
      renderPanelAlbumOptions("");
      $("panelApScroll").innerHTML = '<div class="ap-status">No Apple Photos albums found.</div>';
      return;
    }
    const best = matchAlbumForStory(s);
    renderPanelAlbumOptions(best);
    if (best) {
      loadPanelApAlbum(best, false);
    } else {
      $("panelApScroll").innerHTML = '<div class="ap-status">Choose an Apple Photos album above.</div>';
    }
  }

  const AP_PAGE_SIZE = 24;
  let apAlbumTotal = 0;
  let apHasMore = false;
  let apNextOffset = 0;
  let apLoadedAlbum = "";
  let apLoadingMore = false;
  let apLoadSeq = 0; // bumps whenever a new album load starts, so stale responses are ignored

  function apPlural(n) { return n === 1 ? "photo" : "photos"; }

  function renderPanelApGrid() {
    const items = apCurrentItems || [];
    if (!items.length) return;
    const wrap = $("panelApScroll");
    const prevScroll = wrap.scrollTop;
    const addedKeys = getAddedKeysForActiveStory();
    let addedCount = 0;
    const decorated = items.map((it, idx) => {
      const added = isApItemAlreadyAdded(it, addedKeys);
      if (added) addedCount++;
      return { ...it, added, idx };
    });
    const visible = apHideAdded ? decorated.filter((it) => !it.added) : decorated;
    const total = Math.max(apAlbumTotal || 0, items.length);

    wrap.innerHTML = visible.length
      ? '<div class="panel-photo-grid" id="panelApGrid">' + visible.map((it) =>
          '<div class="panel-photo-card ap-panel-card' + (it.added ? " already-added" : "") + '" data-path="' + esc(it.path) + '" data-apidx="' + it.idx + '" title="Click to zoom">' +
          '<img src="' + esc(it.url) + '" loading="lazy" alt="' + esc(it.name || "Apple Photos photo") + '" />' +
          (it.added ? '<div class="ap-added-badge">Added ✓</div>' : "") +
          (it.added ? "" : '<button type="button" class="panel-add-btn" data-addpath="' + esc(it.path) + '" title="Add this photo to the story">+ Add to Story</button>') +
          "</div>").join("") + "</div>"
      : '<div class="ap-status">' + (apHasMore
          ? "All " + items.length + " loaded photos have already been added to this story. Load more to see the rest of the album."
          : "All " + items.length + " photos in this album have already been added to this story.") + "</div>";
    wrap.scrollTop = prevScroll;

    let statusText = "Showing <strong>" + items.length + "</strong> of " + total + " " + apPlural(total);
    if (apHideAdded && addedCount) {
      statusText = "Showing <strong>" + visible.length + "</strong> of " + total + " " + apPlural(total) + " (" + addedCount + " added hidden)";
    } else if (addedCount) {
      statusText += " · <strong>" + addedCount + "</strong> added";
    }
    let moreHtml = "";
    if (apHasMore) {
      const remaining = Math.max(0, total - items.length);
      const nextN = Math.min(AP_PAGE_SIZE, remaining || AP_PAGE_SIZE);
      moreHtml =
        '<button type="button" class="secondary-btn" id="panelApLoadMoreBtn"' + (apLoadingMore ? " disabled" : "") + ">" +
        (apLoadingMore ? "Loading…" : "Load More (" + nextN + " more)") + "</button>" +
        (remaining > AP_PAGE_SIZE
          ? '<button type="button" class="ap-load-all-btn" id="panelApLoadAllBtn"' + (apLoadingMore ? " disabled" : "") + ">Load all remaining (" + remaining + ")</button>"
          : "");
    } else if (total > AP_PAGE_SIZE) {
      moreHtml = '<span class="ap-load-done">All ' + total + " photos loaded</span>";
    }
    $("panelApFooter").innerHTML =
      '<span class="panel-ap-status" id="panelApPageStatus">' + statusText + "</span>" +
      '<div class="panel-ap-more" id="panelApLoadMoreBar">' + moreHtml + "</div>";

    const moreBtn = $("panelApLoadMoreBtn");
    if (moreBtn) moreBtn.onclick = () => loadMorePanelApPhotos(false);
    const allBtn = $("panelApLoadAllBtn");
    if (allBtn) allBtn.onclick = () => loadMorePanelApPhotos(true);

    wrap.querySelectorAll(".ap-panel-card").forEach((card) => {
      card.onclick = (e) => {
        const addBtn = e.target.closest("[data-addpath]");
        if (addBtn) {
          e.stopPropagation();
          addPanelApPhoto(addBtn.dataset.addpath, addBtn);
          return;
        }
        openAppleLightbox(Number(card.dataset.apidx));
      };
    });
  }

  function openAppleLightbox(idx) {
    const items = apCurrentItems.map((it) => ({ url: it.url, path: it.path, name: it.name }));
    if (!items.length) return;
    openLightbox(items, Math.max(0, Math.min(idx, items.length - 1)), "apple");
  }

  async function addPanelApPhoto(path, btn) {
    if (!path || panelApAdding.has(path)) return;
    panelApAdding.add(path);
    if (btn) { btn.disabled = true; btn.textContent = "Adding…"; }
    try {
      await addPhotosToActiveStory([path]);
      recordAddedApPhotos([path]);
    } catch (err) {
      showToast("Could not add photo to story.");
    } finally {
      panelApAdding.delete(path);
      if (apCurrentItems.length) renderPanelApGrid();
    }
  }

  function appendApItems(incoming) {
    const seen = new Set(apCurrentItems.map((it) => it.path));
    (incoming || []).forEach((it) => {
      if (it && it.path && !seen.has(it.path)) {
        seen.add(it.path);
        apCurrentItems.push(it);
      }
    });
  }

  async function loadPanelApAlbum(albumName, forceRefresh = false) {
    if (!albumName) {
      apLoadSeq++;
      apCurrentItems = [];
      apLoadedAlbum = "";
      apHasMore = false;
      $("panelApScroll").innerHTML = '<div class="ap-status">Choose an Apple Photos album above.</div>';
      $("panelApFooter").innerHTML = "";
      return;
    }
    const seq = ++apLoadSeq;
    apCurrentItems = [];
    apLoadedAlbum = albumName;
    apAlbumTotal = 0;
    apHasMore = false;
    apNextOffset = 0;
    apLoadingMore = false;
    $("panelApScroll").innerHTML = '<div class="ap-status">Loading photos from “' + esc(albumName) + "”…</div>";
    $("panelApFooter").innerHTML = "";
    try {
      const qs = "name=" + encodeURIComponent(albumName) + "&offset=0&limit=" + AP_PAGE_SIZE + (forceRefresh ? "&refresh=1" : "");
      const data = await api("/api/apple-photos/album?" + qs);
      if (seq !== apLoadSeq) return;
      const items = data.photos || data.items || [];
      apAlbumTotal = Number.isFinite(data.total) ? data.total : items.length;
      apNextOffset = Number.isFinite(data.next_offset) ? data.next_offset : items.length;
      apHasMore = typeof data.has_more === "boolean" ? data.has_more : apNextOffset < apAlbumTotal;
      if (!items.length && !apHasMore) {
        $("panelApScroll").innerHTML = '<div class="ap-status">No photos found in “' + esc(albumName) + "”.</div>";
        return;
      }
      apCurrentItems = [];
      appendApItems(items);
      $("panelApScroll").scrollTop = 0;
      renderPanelApGrid();
    } catch (err) {
      if (seq !== apLoadSeq) return;
      $("panelApScroll").innerHTML = '<div class="ap-status">Error loading album: ' + esc(err.message) + "</div>";
    }
  }

  async function loadMorePanelApPhotos(loadAll = false) {
    if (apLoadingMore || !apHasMore || !apLoadedAlbum) return;
    const seq = apLoadSeq;
    const albumName = apLoadedAlbum;
    apLoadingMore = true;
    renderPanelApGrid();
    try {
      // Sequential page requests keep album order and reuse the server's per-page cache.
      let guard = 0;
      do {
        const limit = loadAll ? 200 : AP_PAGE_SIZE;
        const qs = "name=" + encodeURIComponent(albumName) + "&offset=" + apNextOffset + "&limit=" + limit;
        const data = await api("/api/apple-photos/album?" + qs);
        if (seq !== apLoadSeq) return;
        const items = data.photos || data.items || [];
        appendApItems(items);
        if (Number.isFinite(data.total)) apAlbumTotal = data.total;
        const prevOffset = apNextOffset;
        apNextOffset = Number.isFinite(data.next_offset) ? data.next_offset : prevOffset + (items.length || limit);
        apHasMore = typeof data.has_more === "boolean" ? data.has_more : apNextOffset < apAlbumTotal;
        if (apNextOffset <= prevOffset) apHasMore = false; // safety against a non-advancing server
        guard++;
      } while (loadAll && apHasMore && guard < 100);
    } catch (err) {
      if (seq === apLoadSeq) showToast("Could not load more photos: " + err.message);
    } finally {
      if (seq === apLoadSeq) {
        apLoadingMore = false;
        renderPanelApGrid();
      }
    }
  }

  // --- Story Photos tab -------------------------------------------------------
  function isCoverPath(s, path) {
    return !!(s && s.cover_path && path && String(s.cover_path).trim() === String(path).trim());
  }
  async function setActiveStoryCover(path) {
    const sid = activeReaderId;
    if (!sid || !path) return null;
    const res = await api("/api/stories/" + encodeURIComponent(sid), {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cover_path: path }),
    });
    if (res && res.story) {
      updateLocalStory(res.story); // re-renders homepage cards + panel badge
      if (!$("lightboxOverlay").classList.contains("hidden")) syncLightbox();
    }
    showToast("Cover photo updated");
    return res && res.story;
  }

  function renderPanelStoryPhotos(s) {
    const g = s.gallery || [];
    const undoStack = removedPhotoUndoByStory[s.id] || [];
    $("panelStoryCount").textContent = g.length + " " + (g.length === 1 ? "photo" : "photos") + " in this story";
    const undoBtn = $("panelStoryUndoBtn");
    undoBtn.classList.toggle("hidden", !undoStack.length);
    undoBtn.textContent = "↩ Undo (" + undoStack.length + ")";
    undoBtn.onclick = () => undoLastPhotoRemoval(s.id);

    const scroll = $("panelStoryScroll");
    const prevScroll = scroll.scrollTop;
    scroll.innerHTML = g.length
      ? '<div class="panel-photo-grid" id="panelStoryGrid">' + g.map((item, i) =>
          '<div class="panel-photo-card story-panel-card' + (isCoverPath(s, item.path) ? " is-cover" : "") + '" data-gidx="' + i + '" title="View Photo ' + (i + 1) + '">' +
          '<img src="' + esc(item.url) + '" loading="lazy" alt="Story photo ' + (i + 1) + '" />' +
          '<span class="panel-card-index">' + (i + 1) + "</span>" +
          (isCoverPath(s, item.path) ? '<span class="panel-cover-badge" title="Current cover photo">★ Cover</span>' : "") +
          '<div class="panel-card-actions">' +
          (isCoverPath(s, item.path) ? "" : '<button type="button" class="panel-setcover-btn" data-coveridx="' + i + '" title="Set as cover photo">★ Set Cover</button>') +
          '<button type="button" class="panel-remove-btn" data-remidx="' + i + '" title="Remove Photo">✕</button>' +
          "</div>" +
          "</div>").join("") + "</div>"
      : '<div class="ap-status">No photos in this story yet. Use “+ Add from Mac” or the Apple Photos tab to add some.</div>';
    scroll.scrollTop = prevScroll;

    scroll.querySelectorAll(".story-panel-card").forEach((card) => {
      card.onclick = async (e) => {
        const sc = e.target.closest("[data-coveridx]");
        if (sc) {
          e.stopPropagation();
          const item = g[Number(sc.dataset.coveridx)];
          if (item) {
            sc.disabled = true;
            try { await setActiveStoryCover(item.path); } finally { sc.disabled = false; }
          }
          return;
        }
        const rm = e.target.closest("[data-remidx]");
        if (rm) {
          e.stopPropagation();
          const item = g[Number(rm.dataset.remidx)];
          if (item) await removePhotoFromActiveStory(item.path);
          return;
        }
        openLightbox(g, Number(card.dataset.gidx), "story");
      };
    });
  }

  $("readerPhotosPanelBtn").addEventListener("click", togglePhotosPanel);
  $("photosPanelClose").addEventListener("click", closePhotosPanel);
  $("photosPanelTabs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-panel-tab]");
    if (b) setPhotosPanelTab(b.dataset.panelTab);
  });
  $("panelApAlbumSelect").addEventListener("change", () => loadPanelApAlbum($("panelApAlbumSelect").value, false));
  $("panelApReloadBtn").addEventListener("click", () => {
    const name = $("panelApAlbumSelect").value || apLoadedAlbum;
    if (name) loadPanelApAlbum(name, true);
  });
  $("panelApHideAdded").addEventListener("change", (e) => {
    apHideAdded = e.target.checked;
    if (apCurrentItems.length) renderPanelApGrid();
  });
  $("panelAddFromMacBtn").addEventListener("click", () => $("readerAddPhotosInput").click());

  // History-safe iframe loading: assigning iframe.src on a mounted <iframe>
  // adds a joint session-history entry, so browser Back would step through old
  // iframe pages (or about:blank) instead of leaving the story. A fresh <iframe>
  // whose src is set BEFORE it is inserted into the DOM loads without adding any
  // history entry.
  function setReaderFrameUrl(url) {
    const old = $("readerFrame");
    const fresh = old.cloneNode(false);
    fresh.removeAttribute("src");
    fresh.src = url || "about:blank";
    old.replaceWith(fresh);
    return fresh;
  }

  function loadReaderView(s) {
    const noFile = $("readerNoFileView");
    if (activeFormat === "none") {
      $("readerFrame").classList.add("hidden");
      setReaderFrameUrl("about:blank");
      noFile.classList.remove("hidden");
      noFile.innerHTML = `
        <div class="reader-nofile">
          <div class="reader-nofile-icon">&#128444;</div>
          <h2>No story file yet</h2>
          <p>This story doesn’t have an HTML or PDF file. You can view and manage its photos in the Photos Panel.</p>
          <button type="button" class="secondary-btn" id="readerNoFilePanelBtn">Open Photos Panel</button>
        </div>`;
      $("readerNoFilePanelBtn").onclick = () => { if (!isPhotosPanelOpen()) openPhotosPanel("story"); };
      return;
    }
    noFile.classList.add("hidden");
    noFile.innerHTML = "";
    $("readerFrame").classList.remove("hidden");
    const url = activeFormat === "pdf" ? s.pdf_url : readerHtmlUrl(s);
    setReaderFrameUrl(url || "about:blank");
    refreshInlineEditControls();
  }

  $("readerAddPhotosInput").addEventListener("change", async (e) => {
    const paths = [];
    for (const f of e.target.files) {
      const up = await uploadFile(f, "gallery");
      paths.push(up.path);
    }
    e.target.value = "";
    if (paths.length) await addPhotosToActiveStory(paths);
  });

  $("lightboxRemovePhoto").addEventListener("click", async () => {
    const item = lightboxItems[lightboxIndex];
    if (!item) return;
    const updated = await removePhotoFromActiveStory(item.path);
    lightboxItems = (updated && updated.gallery) || [];
    if (!lightboxItems.length) {
      closeLightbox();
    } else {
      lightboxIndex = Math.min(lightboxIndex, lightboxItems.length - 1);
      syncLightbox();
    }
  });


  function openLightbox(items, idx, source = "story") {
    if (!items.length) return;
    lightboxSource = source;
    // Apple Photos album images aren't story photos yet: hide story-only actions.
    const storyOnly = source !== "apple" && source !== "downloads";
    $("lightboxSetCover").classList.toggle("hidden", !storyOnly);
    $("lightboxRemovePhoto").classList.toggle("hidden", !storyOnly);
    $("lightboxDlSelect").classList.toggle("hidden", source !== "downloads");
    $("lightboxCaption").classList.toggle("hidden", source !== "downloads");
    lightboxItems = items;
    lightboxIndex = idx;
    $("lightboxOverlay").classList.remove("hidden");
    syncLightbox();
  }

  function syncLightbox() {
    const item = lightboxItems[lightboxIndex];
    if (!item) return;
    $("lightboxImg").src = item.url;
    $("lightboxCounter").textContent = `${lightboxIndex + 1} / ${lightboxItems.length}`;
    if (lightboxSource === "downloads") syncDownloadsLightbox(item);
    const coverBtn = $("lightboxSetCover");
    if (lightboxSource !== "apple") {
      const s = stories.find((x) => x.id === activeReaderId);
      const isCover = isCoverPath(s, item.path);
      coverBtn.textContent = isCover ? "★ Current Cover" : "★ Set as Cover";
      coverBtn.disabled = isCover;
      coverBtn.classList.toggle("is-current-cover", isCover);
    }
  }

  function closeLightbox() {
    $("lightboxOverlay").classList.add("hidden");
    $("lightboxImg").src = "";
  }

  $("lightboxClose").addEventListener("click", closeLightbox);

  // --- Downloads full-size preview ---------------------------------------------
  function syncDownloadsLightbox(item) {
    const im = dlImages.find((x) => x.rel_path === item.path);
    const sel = dlSelected.has(item.path);
    const btn = $("lightboxDlSelect");
    btn.textContent = sel ? "☑ Selected" : "☐ Select";
    btn.setAttribute("aria-pressed", sel ? "true" : "false");
    btn.classList.toggle("is-selected", sel);
    const parts = [];
    if (im) {
      parts.push(im.rel_path);
      parts.push(fmtBytes(im.size));
    } else {
      parts.push(item.path || "");
    }
    const img = $("lightboxImg");
    if (img.naturalWidth && img.naturalHeight && img.getAttribute("src") === item.url) {
      parts.push(img.naturalWidth + "×" + img.naturalHeight);
    }
    $("lightboxCaption").textContent = parts.filter(Boolean).join("  ·  ");
  }
  $("lightboxImg").addEventListener("load", () => {
    if (lightboxSource === "downloads" && !$("lightboxOverlay").classList.contains("hidden")) {
      const item = lightboxItems[lightboxIndex];
      if (item) syncDownloadsLightbox(item);
    }
  });
  $("lightboxDlSelect").addEventListener("click", () => {
    if (lightboxSource !== "downloads") return;
    const item = lightboxItems[lightboxIndex];
    if (!item) return;
    if (dlSelected.has(item.path)) dlSelected.delete(item.path);
    else dlSelected.add(item.path);
    syncDownloadsLightbox(item);
    renderDownloadsGrid();
  });
  if ($("dlSizeGroup")) {
    $("dlSizeGroup").addEventListener("click", (e) => {
      const btn = e.target.closest(".size-pill-btn");
      if (!btn) return;
      const v = applyHomeCardSize(btn.dataset.size);
      try { localStorage.setItem(HOME_SIZE_KEY, String(v)); } catch (_) {}
    });
  }
  $("lightboxPrev").addEventListener("click", () => {
    lightboxIndex = (lightboxIndex - 1 + lightboxItems.length) % lightboxItems.length;
    syncLightbox();
  });
  $("lightboxNext").addEventListener("click", () => {
    lightboxIndex = (lightboxIndex + 1) % lightboxItems.length;
    syncLightbox();
  });
  $("lightboxSetCover").addEventListener("click", async () => {
    const item = lightboxItems[lightboxIndex];
    if (!item || !activeReaderId || lightboxSource === "apple") return;
    await setActiveStoryCover(item.path);
  });

  function closeReader(opts = {}) {
    if (!guardInlineEditLeave(!opts.fromHistory)) return;
    activeReaderId = null;
    refreshTextUndoButton();
    if (!opts.fromHistory && readStoryFromUrl()) writeStoryUrl(null, null, "replace");
    else if (opts.fromHistory && !readStoryFromUrl()) applySectionFromUrl();
    if (!readStoryFromUrl() && !location.hash && sectionHash()) writeSectionUrl("replace");
    $("readerOverlay").classList.add("hidden");
    // Use location.replace inside the iframe so clearing it does not add/replace
    // entries in the browser's joint session history (which would break Forward).
    setReaderFrameUrl("about:blank");
  }

  function stepReader(delta) {
    const list = getFilteredStories();
    const idx = list.findIndex((s) => s.id === activeReaderId);
    if (idx < 0 || list.length < 2) return;
    openReader(list[(idx + delta + list.length) % list.length].id);
  }

  $("readerClose").addEventListener("click", closeReader);
  $("readerPrev").addEventListener("click", () => stepReader(-1));
  $("readerNext").addEventListener("click", () => stepReader(1));

  $("formatSwitch").addEventListener("click", (e) => {
    const btn = e.target.closest(".seg-btn");
    if (!btn) return;
    const s = stories.find((x) => x.id === activeReaderId);
    if (!s) return;
    if (btn.dataset.lang) {
      if (!hasTenglish(s)) return;
      const lang = btn.dataset.lang === "en" ? "en" : "te";
      if (lang === activeLang && activeFormat === "html") return;
      if (!guardInlineEditLeave(true)) return;
      activeLang = lang;
      activeFormat = "html";
      rememberLang(s.id, activeLang);
      if (readStoryFromUrl()) writeStoryUrl(s.id, urlFormat(activeFormat), "replace");
      syncReaderChrome(s);
      loadReaderView(s);
      return;
    }
    if (!formatAllowed(s, btn.dataset.fmt)) return;
    if (btn.dataset.fmt !== activeFormat && !guardInlineEditLeave(true)) return;
    activeFormat = btn.dataset.fmt;
    if (readStoryFromUrl()) writeStoryUrl(s.id, urlFormat(activeFormat), "replace");
    syncReaderChrome(s);
    loadReaderView(s);
    renderPhotosPanel(s);
  });

  $("readerStatus").addEventListener("change", async (e) => {
    if (!activeReaderId) return;
    const res = await api(`/api/stories/${activeReaderId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status: e.target.value }),
    });
    updateLocalStory(res.story);
  });

  $("readerFav").addEventListener("click", () => {
    const s = stories.find((x) => x.id === activeReaderId);
    if (s) toggleFavorite(s);
  });

  $("readerNewTab").addEventListener("click", () => {
    const s = stories.find((x) => x.id === activeReaderId);
    if (!s) return;
    const url = activeFormat === "html" ? readerHtmlUrl(s) : s.pdf_url;
    if (url) window.open(url, "_blank");
  });

  $("readerReveal").addEventListener("click", async () => {
    const s = stories.find((x) => x.id === activeReaderId);
    if (!s) return;
    const path = activeFormat === "html"
      ? (activeLang === "en" && s.tenglish_html_path ? s.tenglish_html_path : s.html_path)
      : s.pdf_path;
    if (path) {
      await api("/api/reveal", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path }) });
    }
  });

  $("readerEdit").addEventListener("click", () => {
    const s = stories.find((x) => x.id === activeReaderId);
    if (s) openEditor(s);
  });

  // Keyboard shortcuts
  window.addEventListener("keydown", (e) => {
    const tag = (e.target.tagName || "").toLowerCase();
    const typing = tag === "input" || tag === "textarea" || tag === "select";

    if (!typing && (e.key === "l" || e.key === "L")) {
      e.preventDefault();
      togglePrivacyLock();
      return;
    }
    if (isLocked) return;

    // Backspace (⌫) / Delete with text highlighted inside the HTML reader:
    // forward to the reader, which runs its normal "Remove Selected Text" action.
    if (!typing && !e.metaKey && !e.ctrlKey && !e.altKey && !e.repeat &&
        (e.key === "Backspace" || e.key === "Delete") &&
        !(e.target && e.target.isContentEditable) &&
        !inlineEditOn &&
        activeReaderId && activeFormat === "html" &&
        !$("readerOverlay").classList.contains("hidden") &&
        $("lightboxOverlay").classList.contains("hidden") &&
        $("pinModalOverlay").classList.contains("hidden") &&
        $("editorOverlay").classList.contains("hidden")) {
      try {
        const frame = $("readerFrame");
        const doc = frame && frame.contentDocument;
        const sel = doc && doc.getSelection ? doc.getSelection() : null;
        const txt = sel && !sel.isCollapsed ? sel.toString().trim() : "";
        if (txt && txt.length >= 2 && frame.contentWindow) {
          e.preventDefault();
          frame.contentWindow.postMessage({ type: "sg-remove-selected-text" }, "*");
          return;
        }
      } catch (_) {}
    }

    if (!$("lightboxOverlay").classList.contains("hidden")) {
      if (e.key === "Escape") closeLightbox();
      if (e.key === "ArrowLeft") $("lightboxPrev").click();
      if (e.key === "ArrowRight") $("lightboxNext").click();
      return;
    }
    if (!$("pinModalOverlay").classList.contains("hidden")) {
      if (e.key === "Escape") $("pinModalOverlay").classList.add("hidden");
      return;
    }
    if (!$("editorOverlay").classList.contains("hidden")) {
      if (e.key === "Escape") closeEditor();
      return;
    }
    if (activeReaderId && isPhotosPanelOpen()) {
      if (e.key === "Escape") {
        closePhotosPanel();
        return;
      }
    }
    if (activeReaderId && inlineEditOn && e.key === "Escape") {
      cancelInlineEdit();
      return;
    }
    if (activeReaderId && inlineEditOn && (e.key === "ArrowLeft" || e.key === "ArrowRight")) {
      return;
    }
    if (activeReaderId) {
      if (e.key === "Escape") closeReader();
      if (e.key === "ArrowLeft") stepReader(-1);
      if (e.key === "ArrowRight") stepReader(1);
    }
  });

  // Editor Modal
  function openEditor(story = null) {
    $("formError").classList.add("hidden");
    $("editId").value = story ? story.id : "";
    setStoryIdPill($("editorStoryId"), story ? story.id : "");
    $("editorStoryIdWrap").classList.toggle("hidden", !(story && story.id));
    $("editorHeading").textContent = story ? "Edit Story" : "Add Story";
    $("titleInput").value = story ? story.title : "";
    $("actressInput").value = story ? story.actress || "" : "";
    $("albumInput").value = story ? story.album || "" : "Telugu PDFs";
    $("coverPathInput").value = story ? story.cover_path || "" : "";
    $("pdfPathInput").value = story ? story.pdf_path || "" : "";
    $("htmlPathInput").value = story ? story.html_path || "" : "";
    $("tagsInput").value = story ? (story.tags || []).join(", ") : "";
    $("statusInput").value = story ? story.status || "unread" : "unread";
    $("notesInput").value = story ? story.notes || "" : "";
    $("favInput").checked = story ? !!story.favorite : false;
    $("deleteStoryBtn").classList.toggle("hidden", !story);

    editorGallery = story ? [...(story.gallery || [])] : [];
    renderEditorGallery();
    setCoverPreview(story ? story.cover_url : "");
    $("editorOverlay").classList.remove("hidden");
  }

  function closeEditor() {
    $("editorOverlay").classList.add("hidden");
  }

  function renderEditorGallery() {
    $("editorGalleryCount").textContent = editorGallery.length;
    const curCover = $("coverPathInput").value.trim();
    $("editorGalleryThumbs").innerHTML = editorGallery
      .map(
        (g, i) => `
        <div class="ed-thumb ${g.path === curCover ? "is-cover" : ""}" title="Click to set as Cover">
          <img src="${esc(g.url)}" data-setcover="${i}" />
          <button type="button" class="ed-thumb-del" data-delgal="${i}" title="Remove">✕</button>
        </div>`
      )
      .join("");

    $("editorGalleryThumbs").querySelectorAll("[data-setcover]").forEach((img) => {
      img.onclick = () => {
        const g = editorGallery[Number(img.dataset.setcover)];
        if (g) {
          $("coverPathInput").value = g.path;
          setCoverPreview(g.url);
          renderEditorGallery();
        }
      };
    });

    $("editorGalleryThumbs").querySelectorAll("[data-delgal]").forEach((btn) => {
      btn.onclick = () => {
        editorGallery.splice(Number(btn.dataset.delgal), 1);
        renderEditorGallery();
      };
    });
  }

  function setCoverPreview(url) {
    if (url) {
      $("coverPreview").src = url;
      $("coverPreview").classList.remove("hidden");
      $("coverPlaceholder").classList.add("hidden");
    } else {
      $("coverPreview").src = "";
      $("coverPreview").classList.add("hidden");
      $("coverPlaceholder").classList.remove("hidden");
    }
  }

  async function uploadFile(file, kind) {
    const res = await fetch(`/api/upload?kind=${encodeURIComponent(kind)}`, {
      method: "POST",
      headers: { "X-Filename": encodeURIComponent(file.name) },
      body: file,
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Upload failed");
    return data;
  }

  async function pickMacFile(kind, multiple = false) {
    const data = await api("/api/pick-file", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind, multiple }),
    });
    return data.canceled ? null : data;
  }

  $("coverFileInput").addEventListener("change", async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    const up = await uploadFile(f, "cover");
    $("coverPathInput").value = up.path;
    setCoverPreview(up.url);
    e.target.value = "";
  });

  $("galleryFilesInput").addEventListener("change", async (e) => {
    for (const f of e.target.files) {
      const up = await uploadFile(f, "gallery");
      editorGallery.push({ path: up.path, url: up.url });
      if (!$("coverPathInput").value) {
        $("coverPathInput").value = up.path;
        setCoverPreview(up.url);
      }
    }
    renderEditorGallery();
    e.target.value = "";
  });

  $("pickGalleryBtn").addEventListener("click", async () => {
    const picked = await pickMacFile("gallery", true);
    if (picked && picked.items) {
      picked.items.forEach((it) => editorGallery.push(it));
      if (!$("coverPathInput").value && picked.items[0]) {
        $("coverPathInput").value = picked.items[0].path;
        setCoverPreview(picked.items[0].url);
      }
      renderEditorGallery();
    }
  });

  $("pdfFileInput").addEventListener("change", async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    const up = await uploadFile(f, "story");
    $("pdfPathInput").value = up.path;
    if (!$("titleInput").value) $("titleInput").value = f.name.replace(/\.pdf$/i, "");
    e.target.value = "";
  });

  $("htmlFileInput").addEventListener("change", async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    const up = await uploadFile(f, "story");
    $("htmlPathInput").value = up.path;
    if (!$("titleInput").value) $("titleInput").value = f.name.replace(/\.html?$/i, "");
    e.target.value = "";
  });

  $("pickCoverBtn").addEventListener("click", async () => {
    const picked = await pickMacFile("cover");
    if (picked) { $("coverPathInput").value = picked.path; setCoverPreview(picked.url); }
  });

  $("pickPdfBtn").addEventListener("click", async () => {
    const picked = await pickMacFile("pdf");
    if (picked) {
      $("pdfPathInput").value = picked.path;
      if (!$("titleInput").value) $("titleInput").value = picked.path.split("/").pop().replace(/\.pdf$/i, "");
    }
  });

  $("pickHtmlBtn").addEventListener("click", async () => {
    const picked = await pickMacFile("html");
    if (picked) {
      $("htmlPathInput").value = picked.path;
      if (!$("titleInput").value) $("titleInput").value = picked.path.split("/").pop().replace(/\.html?$/i, "");
    }
  });

  const dz = $("coverDropzone");
  ["dragenter", "dragover"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("dragover"); }));
  ["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("dragover"); }));
  dz.addEventListener("drop", async (e) => {
    const f = e.dataTransfer.files[0];
    if (!f || !f.type.startsWith("image/")) return;
    const up = await uploadFile(f, "cover");
    $("coverPathInput").value = up.path;
    setCoverPreview(up.url);
  });

  $("storyForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("formError").classList.add("hidden");
    const id = $("editId").value;
    const payload = {
      title: $("titleInput").value.trim(),
      actress: $("actressInput").value.trim(),
      album: $("albumInput").value.trim() || "My Stories",
      cover_path: $("coverPathInput").value.trim(),
      gallery_paths: editorGallery.map((g) => g.path),
      pdf_path: $("pdfPathInput").value.trim(),
      html_path: $("htmlPathInput").value.trim(),
      tags: $("tagsInput").value,
      status: $("statusInput").value,
      notes: $("notesInput").value.trim(),
      favorite: $("favInput").checked,
    };

    payload.actresses = editedStoryActresses(id ? stories.find((s) => s.id === id) : null, payload.actress);

    try {
      const res = await api(id ? `/api/stories/${id}` : "/api/stories", {
        method: id ? "PUT" : "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      updateLocalStory(res.story);
      closeEditor();
      showToast(id ? "Story updated!" : "Story added!");
    } catch (err) {
      $("formError").textContent = err.message;
      $("formError").classList.remove("hidden");
    }
  });

  $("deleteStoryBtn").addEventListener("click", async () => {
    const id = $("editId").value;
    if (!id || !confirm("Remove this story from Story Gallery? (Original files on disk stay untouched.)")) return;
    await api(`/api/stories/${id}`, { method: "DELETE" });
    stories = stories.filter((s) => s.id !== id);
    if (activeReaderId === id) closeReader();
    closeEditor();
    renderSidebar();
    renderHome();
    populateDatalists();
    showToast("Story removed from gallery.");
  });

  $("addStoryBtn").addEventListener("click", () => openEditor(null));
  $("emptyAddBtn").addEventListener("click", () => openEditor(null));
  $("editorClose").addEventListener("click", closeEditor);
  $("editorCancel").addEventListener("click", closeEditor);


  // Photos Panel photo sizer (1 = 4 cols, 2 = 3 cols, 3 = 2 cols default, 4 = 1 col)
  const PANEL_SIZE_KEY = "sg_panel_photo_size";
  const PANEL_SIZE_COLS = { 1: 4, 2: 3, 3: 2, 4: 1 };
  function applyPanelPhotoSize(value) {
    let v = parseInt(value, 10);
    if (!PANEL_SIZE_COLS[v]) v = 3;
    const panel = $("photosPanel");
    panel.style.setProperty("--panel-grid-cols", String(PANEL_SIZE_COLS[v]));
    panel.dataset.photoSize = String(v);
    $("photosPanelSizeGroup").querySelectorAll(".size-pill-btn").forEach((b) => {
      const on = b.dataset.size === String(v);
      b.classList.toggle("active", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }
  (function initPanelPhotoSize() {
    let saved = null;
    try { saved = localStorage.getItem(PANEL_SIZE_KEY); } catch (_) {}
    applyPanelPhotoSize(saved || 3);
  })();
  $("photosPanelSizeGroup").addEventListener("click", (e) => {
    const btn = e.target.closest(".size-pill-btn");
    if (!btn) return;
    applyPanelPhotoSize(btn.dataset.size);
    try { localStorage.setItem(PANEL_SIZE_KEY, String(btn.dataset.size)); } catch (_) {}
  });


  // --- Find Web tab ------------------------------------------------------------
  const WEB_SOURCES = [
    { id: "bollywoodhungama", label: "Bollywood Hungama", short: "BH" },
    { id: "ragalahari", label: "Ragalahari", short: "RL" },
    { id: "idlebrain", label: "Idlebrain", short: "IB" },
    { id: "gethucinema", label: "Gethu Cinema", short: "GC" },
  ];
  let webStoryId = null;
  let webPhotos = [];
  let webSelected = new Set(); // photo urls
  let webLoading = false;
  let webImporting = false;
  let webSeq = 0;
  let webLastAlbum = "";
  let apForcedAlbum = "";
  let webInitialized = false;

  function webStoryActressName(s) {
    if (!s) return "";
    const a = displayCardActress(s);
    if (a && a !== "Multiple") return a;
    return (s.actress || "").trim();
  }

  function preparePanelFindWeb(s) {
    if (!webInitialized) {
      webInitialized = true;
      let saved = "";
      try { saved = localStorage.getItem("sg_photos_web_actress") || ""; } catch (_) {}
      if (saved && !$("panelWebQuery").value) {
        $("panelWebQuery").value = saved;
        $("panelWebAlbum").value = saved;
      }
      renderPanelWebGrid();
    }
    return;
    /* legacy story-bound behaviour (unused) */
    if (!s) return;
    if (webStoryId !== s.id) {
      webStoryId = s.id;
      webSeq++;
      webPhotos = [];
      webSelected = new Set();
      webLoading = false;
      const name = webStoryActressName(s);
      $("panelWebQuery").value = name;
      $("panelWebAlbum").value = name;
      $("panelWebBadges").innerHTML = "";
      $("panelWebResult").classList.add("hidden");
      $("panelWebResult").innerHTML = "";
      $("panelWebScroll").innerHTML = '<div class="ap-status" id="panelWebStatus">Pick an actress or type a name, then click “Fetch from Web”.</div>';
      $("panelWebFetchBtn").disabled = false;
      $("panelWebFetchBtn").textContent = "Fetch from Web";
    }
    renderPanelWebGrid();
  }

  function selectedWebSources() {
    return [...$("panelWebSources").querySelectorAll("input[data-web-source]:checked")].map((i) => i.dataset.webSource);
  }

  function renderWebBadges(sources, loadingIds) {
    const box = $("panelWebBadges");
    if (loadingIds) {
      box.innerHTML = loadingIds.map((id) => {
        const s = WEB_SOURCES.find((x) => x.id === id);
        return '<span class="web-src-badge is-loading" data-web-badge="' + id + '">' + esc(s ? s.label : id) + "…</span>";
      }).join("");
      return;
    }
    if (!sources) { box.innerHTML = ""; return; }
    box.innerHTML = WEB_SOURCES.filter((s) => sources[s.id]).map((s) => {
      const st = sources[s.id];
      let text;
      let cls = "is-" + (st.status || "ok");
      if (st.status === "blocked") text = s.label + ": blocked" + (st.message ? " (" + st.message + ")" : "");
      else if (st.status === "error") text = s.label + ": failed" + (st.message ? " (" + st.message + ")" : "");
      else if (!st.count) { text = s.label + ": 0"; cls = "is-empty"; }
      else text = s.label + ": " + st.count;
      const title = st.message || "";
      return '<span class="web-src-badge ' + cls + '" data-web-badge="' + s.id + '" title="' + esc(title) + '">' + esc(text) + "</span>";
    }).join("");
  }

  function updateWebSelectionUi() {
    const n = webSelected.size;
    $("panelWebSelectedCount").textContent = n + " selected";
    const btn = $("panelWebImportBtn");
    btn.disabled = n === 0 || webImporting;
    btn.textContent = webImporting ? "Importing…" : (n ? "Import Selected to Apple Photos (" + n + ")" : "Import Selected to Apple Photos");
    $("panelWebSelectRow").classList.toggle("hidden", !webPhotos.length);
  }

  function renderPanelWebGrid() {
    const scroll = $("panelWebScroll");
    if (webLoading) {
      updateWebSelectionUi();
      return;
    }
    if (!webPhotos.length) {
      if (!scroll.querySelector(".ap-status")) {
        scroll.innerHTML = '<div class="ap-status">Pick an actress or type a name, then click “Fetch from Web”.</div>';
      }
      updateWebSelectionUi();
      return;
    }
    scroll.innerHTML = '<div class="panel-photo-grid" id="panelWebGrid">' + webPhotos.map((p, i) => {
      const sel = webSelected.has(p.url);
      const dims = p.width && p.height ? p.width + "×" + p.height : "";
      return '<div class="panel-photo-card web-panel-card' + (sel ? " is-selected" : "") + '" data-widx="' + i + '" role="checkbox" aria-checked="' + (sel ? "true" : "false") + '" tabindex="0" title="' + esc((p.source_label || "") + (dims ? " · " + dims : "") + (p.title ? " · " + p.title : "")) + '">' +
        '<img src="' + esc(p.proxy_url) + '" alt="' + esc(p.title || p.source_label || "Web photo") + '" loading="lazy" />' +
        '<span class="web-check" aria-hidden="true">' + (sel ? "✓" : "") + "</span>" +
        '<span class="web-src-tag" data-src="' + esc(p.source) + '">' + esc(p.source_short || "") + "</span>" +
        '<button type="button" class="web-preview-btn" data-wprev="' + i + '" title="Preview larger">⤢</button>' +
        "</div>";
    }).join("") + "</div>";
    scroll.querySelectorAll(".web-panel-card").forEach((card) => {
      const toggle = () => {
        const p = webPhotos[Number(card.dataset.widx)];
        if (!p) return;
        if (webSelected.has(p.url)) webSelected.delete(p.url);
        else webSelected.add(p.url);
        const sel = webSelected.has(p.url);
        card.classList.toggle("is-selected", sel);
        card.setAttribute("aria-checked", sel ? "true" : "false");
        card.querySelector(".web-check").textContent = sel ? "✓" : "";
        updateWebSelectionUi();
      };
      card.addEventListener("click", (e) => {
        if (e.target.closest(".web-preview-btn")) return;
        toggle();
      });
      card.addEventListener("keydown", (e) => {
        if (e.key === " " || e.key === "Enter") { e.preventDefault(); toggle(); }
      });
    });
    scroll.querySelectorAll(".web-preview-btn").forEach((b) => {
      b.addEventListener("click", (e) => {
        e.stopPropagation();
        const i = Number(b.dataset.wprev);
        openLightbox(webPhotos.map((p) => ({ url: p.proxy_url, path: p.url })), i, "apple");
      });
    });
    updateWebSelectionUi();
  }

  async function fetchPanelWebPhotos() {
    if (webLoading) return;
    const query = $("panelWebQuery").value.trim();
    if (!query) { showToast("Enter an actress name to search for."); $("panelWebQuery").focus(); return; }
    if (!$("panelWebAlbum").value.trim()) $("panelWebAlbum").value = query;
    const sources = selectedWebSources();
    if (!sources.length) { showToast("Tick at least one source."); return; }
    const limit = Number($("panelWebLimit").value) || 40;
    const seq = ++webSeq;
    webLoading = true;
    webPhotos = [];
    webSelected = new Set();
    $("panelWebFetchBtn").disabled = true;
    $("panelWebFetchBtn").textContent = "Fetching…";
    $("panelWebResult").classList.add("hidden");
    renderWebBadges(null, sources);
    $("panelWebSelectRow").classList.add("hidden");
    $("panelWebScroll").innerHTML = '<div class="panel-web-loading" id="panelWebLoading"><div class="spinner"></div><div>Searching ' + sources.length + " site" + (sources.length === 1 ? "" : "s") + " for “" + esc(query) + "”…<br>This can take up to a minute.</div></div>";
    updateWebSelectionUi();
    try {
      const data = await api("/api/web-photos/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query, sources, limit }),
      });
      if (seq !== webSeq) return;
      webPhotos = data.photos || [];
      renderWebBadges(data.sources || {});
      webLoading = false;
      if (!webPhotos.length) {
        $("panelWebScroll").innerHTML = '<div class="ap-status">No usable photos found for “' + esc(query) + "”. Try another spelling or different sources.</div>";
        updateWebSelectionUi();
      } else {
        renderPanelWebGrid();
      }
    } catch (err) {
      if (seq !== webSeq) return;
      webLoading = false;
      renderWebBadges(null);
      $("panelWebScroll").innerHTML = '<div class="ap-status">Web search failed: ' + esc(err.message) + "</div>";
      updateWebSelectionUi();
    } finally {
      if (seq === webSeq) {
        webLoading = false;
        $("panelWebFetchBtn").disabled = false;
        $("panelWebFetchBtn").textContent = "Fetch from Web";
      }
    }
  }

  async function importSelectedWebPhotos() {
    if (webImporting || !webSelected.size) return;
    const album = $("panelWebAlbum").value.trim();
    if (!album) { showToast("Enter the Apple Photos album to import into."); $("panelWebAlbum").focus(); return; }
    const urls = webPhotos.filter((p) => webSelected.has(p.url)).map((p) => p.url);
    webImporting = true;
    updateWebSelectionUi();
    const result = $("panelWebResult");
    result.classList.remove("hidden", "is-error");
    result.textContent = "Downloading " + urls.length + " photo" + (urls.length === 1 ? "" : "s") + " and importing into Apple Photos album “" + album + "”…";
    try {
      const data = await api("/api/web-photos/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ album, urls }),
      });
      const imported = Number(data.imported || 0);
      const failed = data.failed || [];
      webLastAlbum = data.album || album;
      let msg = "Imported " + imported + " photo" + (imported === 1 ? "" : "s") + " into Apple Photos album “" + webLastAlbum + "”.";
      if (failed.length) msg += " " + failed.length + " skipped.";
      result.innerHTML = "<span>" + esc(msg) + "</span>" +
        (failed.length ? "<ul>" + failed.slice(0, 6).map((f) => "<li>" + esc(f.error || "failed") + ": " + esc(String(f.url || "").split("/").pop()) + "</li>").join("") + "</ul>" : "");
      if (imported) {
        webSelected = new Set();
        renderPanelWebGrid();
        try { localStorage.setItem("sg_photos_web_actress", $("panelWebQuery").value.trim() || album); } catch (_) {}
        loadPhotosAlbumNames(true);
        showToast(msg);
      }
    } catch (err) {
      result.classList.add("is-error");
      result.textContent = "Import failed: " + err.message;
    } finally {
      webImporting = false;
      updateWebSelectionUi();
    }
  }

  async function showImportedAlbumInAppleTab(album) {
    apForcedAlbum = album || "";
    try {
      await setPhotosPanelTab("apple");
    } finally {
      apForcedAlbum = "";
    }
    const s = stories.find((x) => x.id === activeReaderId);
    try {
      const data = await api("/api/apple-photos/albums");
      apAlbums = (data.albums || []).map((a) => (typeof a === "string" ? a : a && a.name)).filter(Boolean);
    } catch (_) {}
    if (s) panelStoryId = s.id;
    let match = apAlbums.find((a) => a.toLowerCase() === String(album || "").toLowerCase()) || album;
    if (match && !apAlbums.includes(match)) {
      // Newly created album: keep it selectable even if the album list lags behind.
      apAlbums = apAlbums.concat([match]).sort((a, b) => a.toLowerCase().localeCompare(b.toLowerCase()));
    }
    renderPanelAlbumOptions(match);
    if (match) await loadPanelApAlbum(match, true);
  }

  $("panelWebFetchBtn").addEventListener("click", fetchPanelWebPhotos);
  $("panelWebQuery").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); fetchPanelWebPhotos(); }
  });
  $("panelWebSelectAllBtn").addEventListener("click", () => {
    webPhotos.forEach((p) => webSelected.add(p.url));
    renderPanelWebGrid();
  });
  $("panelWebClearBtn").addEventListener("click", () => {
    webSelected = new Set();
    renderPanelWebGrid();
  });
  $("panelWebImportBtn").addEventListener("click", importSelectedWebPhotos);



  // --- Homepage sections: Stories | Actresses | Photos -------------------------
  let homeSection = "stories"; // stories | actresses | photos
  let actressDetail = ""; // actress name when viewing one actress's stories
  let photosTab = "web"; // web | downloads
  let actressSort = "az";
  let actressRandomOrderMap = new Map();

  function reshuffleActresses() {
    const names = buildActressGroups().map((g) => g.name);
    for (let i = names.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [names[i], names[j]] = [names[j], names[i]];
    }
    actressRandomOrderMap = new Map(names.map((name, idx) => [name, idx]));
  }

  // Shuffle sits next to the sort menu on Stories and on the Actresses grid
  // (not inside one actress's stories, and not in Photos).
  function updateShuffleButtonVisibility() {
    if (!$("shuffleBtn")) return;
    const show = homeSection === "stories" || (homeSection === "actresses" && !actressDetail);
    $("shuffleBtn").classList.toggle("hidden", !show);
  }
  let photosAlbumNames = [];
  let applyingRoute = false;

  const STORY_SORT_HTML = $("sortSelect").innerHTML;

  function sectionHash() {
    if (homeSection === "actresses") {
      return "#section=actresses" + (actressDetail ? "&actress=" + encodeURIComponent(actressDetail) : "");
    }
    if (homeSection === "photos") {
      return "#section=photos" + (photosTab === "downloads" ? "&tab=downloads" : "");
    }
    return "";
  }

  function readSectionFromUrl() {
    const raw = (location.hash || "").replace(/^#/, "");
    const params = new URLSearchParams(raw);
    if (params.get("story")) return null; // story reader owns the URL
    const sec = params.get("section");
    return {
      section: sec === "actresses" || sec === "photos" ? sec : "stories",
      actress: params.get("actress") || "",
      tab: params.get("tab") === "downloads" ? "downloads" : "web",
    };
  }

  function writeSectionUrl(mode) {
    if (activeReaderId) return;
    const url = location.pathname + location.search + sectionHash();
    if (location.pathname + location.search + location.hash === url) return;
    try {
      if (mode === "push") history.pushState({ sgSection: homeSection }, "", url);
      else history.replaceState({ sgSection: homeSection }, "", url);
    } catch (_) {}
  }

  function applySectionFromUrl() {
    const r = readSectionFromUrl();
    if (!r) return;
    applyingRoute = true;
    try {
      actressDetail = r.section === "actresses" ? r.actress : "";
      if (r.section === "photos") photosTab = r.tab;
      setHomeSection(r.section, { history: null });
    } finally {
      applyingRoute = false;
    }
  }

  function setHomeSection(section, opts = {}) {
    homeSection = ["stories", "actresses", "photos"].includes(section) ? section : "stories";
    if (homeSection !== "actresses" && opts.keepActress !== true) actressDetail = "";
    $("galleryWrap").classList.toggle("hidden", homeSection !== "stories");
    $("actressesWrap").classList.toggle("hidden", homeSection !== "actresses");
    $("photosWrap").classList.toggle("hidden", homeSection !== "photos");
    document.querySelectorAll("#sectionSwitch .seg-btn").forEach((b) => {
      const on = b.dataset.section === homeSection;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    document.body.dataset.homeSection = homeSection;
    // Toolbar controls that only make sense for the story grid.
    updateShuffleButtonVisibility();
    $("sortSelect").classList.toggle("hidden", homeSection === "photos");
    $("searchInput").placeholder = homeSection === "actresses" ? "Search actresses…"
      : homeSection === "photos" ? (photosTab === "downloads" ? "Filter downloads by filename…" : "Search…") : "Search stories, people, tags…";
    if (homeSection === "actresses" && !actressDetail) {
      if ($("sortSelect").dataset.mode !== "actresses") {
        $("sortSelect").dataset.mode = "actresses";
        $("sortSelect").innerHTML = '<option value="az">Actress A–Z</option><option value="za">Actress Z–A</option>' +
          '<option value="stories">Most Stories</option><option value="photos">Most Photos</option><option value="random">Randomize</option>';
      }
      $("sortSelect").value = actressSort;
    } else if ($("sortSelect").dataset.mode === "actresses") {
      $("sortSelect").dataset.mode = "stories";
      $("sortSelect").innerHTML = STORY_SORT_HTML;
      $("sortSelect").value = sortBy;
    }
    if (opts.history) writeSectionUrl(opts.history);
    renderHome();
    if (homeSection === "photos") activatePhotosTab(photosTab);
  }

  function renderHome() {
    if (homeSection === "actresses") renderActressesSection();
    else if (homeSection === "photos") renderPhotosSectionChrome();
    else renderGrid();
  }

  function activeLibraryStories() {
    return stories.filter((s) => !s.backlog);
  }

  function actressGroupName(s) {
    const a = displayCardActress(s);
    return a || "Unknown";
  }

  function actressGroupNames(s) {
    const individual = storyActresses(s);
    const previous = actressGroupName(s);
    if (!individual.length) return [previous];
    // Retain the existing aggregate group for multi-actress stories.
    const names = previous === "Multiple" ? individual.concat(["Multiple"]) : individual.slice();
    const seen = new Set();
    return names.filter((name) => {
      const key = name.toLowerCase();
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  }

  function buildActressGroups() {
    const groups = new Map();
    activeLibraryStories().forEach((s) => {
      actressGroupNames(s).forEach((name) => {
        const key = name.toLowerCase();
        if (!groups.has(key)) groups.set(key, { name, stories: [], photos: 0, cover: "" });
        const g = groups.get(key);
        g.stories.push(s);
        g.photos += (s.gallery || []).length;
        if (!g.cover && s.cover_url) g.cover = s.cover_url;
      });
    });
    return [...groups.values()];
  }

  function storyCardHtml(s) {
    const lang = s.language || "English";
    const media = s.cover_url
      ? '<img src="' + esc(s.cover_url) + '" loading="lazy" alt="' + esc(s.title) + '" />'
      : '<div class="photo-fallback"><span>📖</span></div>';
    const n = (s.gallery || []).length;
    return '<article class="photo-card" data-id="' + esc(s.id) + '"><div class="photo-media">' + media +
      '<div class="card-hover-layer"><div class="card-hover-top"><span class="card-photo-count">' + n + " " + (n === 1 ? "photo" : "photos") +
      '</span><div class="card-hover-actions"><button class="card-action-btn ' + (s.favorite ? "is-fav" : "") + '" data-action="fav">' + (s.favorite ? "♥" : "♡") +
      '</button><button class="card-action-btn" data-action="edit">✎</button></div></div>' +
      '<div class="card-hover-bottom"><div class="hover-meta-col"><div class="hover-sub">' + esc(displayCardActress(s)) +
      '</div></div><span class="hover-pill">' + esc(lang) + "</span></div></div></div>" +
      '<div class="card-hover-story-name">' + esc(displayStoryTitle(s)) + "</div></article>";
  }

  function bindStoryCards(container) {
    container.querySelectorAll(".photo-card").forEach((card) => {
      const id = card.dataset.id;
      card.addEventListener("click", (e) => {
        const actBtn = e.target.closest("[data-action]");
        if (actBtn) {
          e.stopPropagation();
          const st = stories.find((x) => x.id === id);
          if (!st) return;
          if (actBtn.dataset.action === "fav") toggleFavorite(st);
          if (actBtn.dataset.action === "edit") openEditor(st);
          return;
        }
        openReader(id);
      });
    });
  }

  function renderActressesSection() {
    updateShuffleButtonVisibility();
    const grid = $("actressGrid");
    const storyGrid = $("actressStoryGrid");
    const empty = $("actressEmpty");
    const bar = $("actressDetailBar");
    if (actressDetail) {
      const key = actressDetail.toLowerCase();
      let list = activeLibraryStories().filter((s) => actressGroupNames(s).some((name) => name.toLowerCase() === key));
      if (searchQuery) {
        list = list.filter((s) => (s.title + " " + storyActresses(s).join(" ") + " " + (s.tags || []).join(" ")).toLowerCase().includes(searchQuery) || storyIdMatchesSearch(s));
      }
      list.sort((a, b) => (b.created_at || 0) - (a.created_at || 0));
      bar.classList.remove("hidden");
      grid.classList.add("hidden");
      storyGrid.classList.remove("hidden");
      const photos = list.reduce((n, s) => n + (s.gallery || []).length, 0);
      $("actressDetailTitle").textContent = actressDetail;
      $("actressFindWebBtn").classList.toggle("hidden", actressDetail === "Multiple" || actressDetail === "Unknown");
      $("actressFindWebBtn").dataset.actress = actressDetail;
      $("viewTitle").textContent = actressDetail;
      $("viewCount").textContent = list.length + (list.length === 1 ? " story" : " stories") + " · " + photos + (photos === 1 ? " photo" : " photos");
      storyGrid.innerHTML = list.map(storyCardHtml).join("");
      bindStoryCards(storyGrid);
      empty.classList.toggle("hidden", list.length > 0);
      return;
    }
    bar.classList.add("hidden");
    storyGrid.classList.add("hidden");
    grid.classList.remove("hidden");
    let groups = buildActressGroups();
    if (searchQuery) groups = groups.filter((g) => g.name.toLowerCase().includes(searchQuery));
    if (actressSort === "random" && actressRandomOrderMap.size === 0) reshuffleActresses();
    groups.sort((a, b) => {
      if (actressSort === "random") {
        const ra = actressRandomOrderMap.has(a.name) ? actressRandomOrderMap.get(a.name) : 999999;
        const rb = actressRandomOrderMap.has(b.name) ? actressRandomOrderMap.get(b.name) : 999999;
        return ra - rb || a.name.localeCompare(b.name);
      }
      if (actressSort === "za") return b.name.localeCompare(a.name);
      if (actressSort === "stories") return b.stories.length - a.stories.length || a.name.localeCompare(b.name);
      if (actressSort === "photos") return b.photos - a.photos || a.name.localeCompare(b.name);
      return a.name.localeCompare(b.name);
    });
    $("viewTitle").textContent = "Actresses";
    $("viewCount").textContent = groups.length + (groups.length === 1 ? " actress" : " actresses");
    grid.innerHTML = groups.map((g) => {
      const media = g.cover ? '<img src="' + esc(g.cover) + '" loading="lazy" alt="' + esc(g.name) + '" />'
        : '<div class="photo-fallback"><span>◉</span></div>';
      const ns = g.stories.length;
      const storyLabel = ns + (ns === 1 ? " story" : " stories");
      const photoLabel = g.photos + (g.photos === 1 ? " photo" : " photos");
      // Mirrors the story cards: photo only at rest, details on hover.
      // The actress name also appears below the photo in the story-name style.
      return '<article class="photo-card actress-card" data-actress="' + esc(g.name) + '" tabindex="0"><div class="photo-media">' + media +
        '<div class="card-hover-layer">' +
        '<div class="card-hover-top"><span class="card-photo-count actress-photo-count">' + photoLabel + "</span></div>" +
        '<div class="card-hover-bottom"><div class="hover-meta-col"><div class="actress-hover-name">' + esc(g.name) + "</div></div>" +
        '<span class="hover-pill actress-story-count">' + storyLabel + "</span></div>" +
        "</div></div>" +
        '<div class="card-hover-story-name">' + esc(g.name) + "</div></article>";
    }).join("");
    grid.querySelectorAll(".actress-card").forEach((card) => {
      const open = () => {
        actressDetail = card.dataset.actress;
        writeSectionUrl("push");
        renderActressesSection();
        $("actressesWrap").scrollTop = 0;
      };
      card.addEventListener("click", open);
      card.addEventListener("keydown", (e) => { if (e.key === "Enter") open(); });
    });
    empty.classList.toggle("hidden", groups.length > 0);
  }

  function renderPhotosSectionChrome() {
    $("viewTitle").textContent = "Photos";
    $("viewCount").textContent = photosTab === "downloads" ? "From Downloads" : "Find Web";
    $("photosSectionHint").textContent = photosTab === "downloads"
      ? "Sort images in ~/Downloads into Apple Photos albums."
      : "Find photos on the web and import them into an Apple Photos album.";
  }

  function actressNamesForPicker() {
    return buildActressGroups().map((g) => g.name).filter((n) => n !== "Multiple" && n !== "Unknown")
      .sort((a, b) => a.localeCompare(b));
  }

  function refreshPhotosPickers() {
    const pick = $("photosWebActressPick");
    const cur = pick.value;
    pick.innerHTML = '<option value="">Pick actress…</option>' + actressNamesForPicker().map((n) => '<option value="' + esc(n) + '">' + esc(n) + "</option>").join("");
    if ([...pick.options].some((o) => o.value === cur)) pick.value = cur;
    const names = [...new Set(actressNamesForPicker().concat(photosAlbumNames))].sort((a, b) => a.localeCompare(b));
    $("photosAlbumDatalist").innerHTML = names.map((n) => '<option value="' + esc(n) + '"></option>').join("");
  }

  async function loadPhotosAlbumNames(refresh) {
    try {
      const data = await api("/api/apple-photos/albums" + (refresh ? "?refresh=1" : ""));
      photosAlbumNames = (data.albums || []).map((a) => (typeof a === "string" ? a : a && a.name)).filter(Boolean);
    } catch (_) {}
    refreshPhotosPickers();
  }

  function activatePhotosTab(tab) {
    photosTab = tab === "downloads" ? "downloads" : "web";
    $("photosTabWeb").classList.toggle("active", photosTab === "web");
    $("photosTabDownloads").classList.toggle("active", photosTab === "downloads");
    $("photosFindWebPane").classList.toggle("hidden", photosTab !== "web");
    $("photosDownloadsPane").classList.toggle("hidden", photosTab !== "downloads");
    renderPhotosSectionChrome();
    $("searchInput").placeholder = photosTab === "downloads" ? "Filter downloads by filename…" : "Search…";
    refreshPhotosPickers();
    if (photosTab === "web") preparePanelFindWeb(null);
    if (photosTab === "downloads") loadDownloads();
    if (!photosAlbumNames.length) loadPhotosAlbumNames(false);
  }

  function openPhotosFindWebFor(name) {
    if (activeReaderId) closeReader();
    photosTab = "web";
    setHomeSection("photos", { history: "push" });
    if (name) {
      $("panelWebQuery").value = name;
      $("panelWebAlbum").value = name;
      const pick = $("photosWebActressPick");
      pick.value = [...pick.options].some((o) => o.value === name) ? name : "";
      try { localStorage.setItem("sg_photos_web_actress", name); } catch (_) {}
    }
    $("panelWebQuery").focus();
  }

  $("sectionSwitch").addEventListener("click", (e) => {
    const b = e.target.closest("[data-section]");
    if (!b) return;
    if (b.dataset.section === "actresses") actressDetail = "";
    setHomeSection(b.dataset.section, { history: "push" });
  });
  $("actressBackBtn").addEventListener("click", () => {
    actressDetail = "";
    writeSectionUrl("push");
    renderActressesSection();
  });
  $("actressFindWebBtn").addEventListener("click", () => openPhotosFindWebFor($("actressFindWebBtn").dataset.actress || actressDetail));
  $("photosTabs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-photos-tab]");
    if (!b) return;
    activatePhotosTab(b.dataset.photosTab);
    writeSectionUrl("push");
  });
  $("photosWebActressPick").addEventListener("change", (e) => {
    const name = e.target.value;
    if (!name) return;
    $("panelWebQuery").value = name;
    $("panelWebAlbum").value = name;
    try { localStorage.setItem("sg_photos_web_actress", name); } catch (_) {}
  });


  // --- Photos → From Downloads -------------------------------------------------
  let dlImages = [];
  let dlSelected = new Set(); // rel_path
  let dlImporting = false;
  let dlTrashing = false;
  let dlLoadedOnce = false;
  let dlSeq = 0;
  let dlFolder = "all";

  function dlVisibleImages() {
    if (homeSection === "photos" && photosTab === "downloads" && searchQuery) {
      return dlImages.filter((im) => (im.name + " " + im.folder).toLowerCase().includes(searchQuery));
    }
    return dlImages;
  }

  function fmtBytes(n) {
    n = Number(n) || 0;
    if (n >= 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + " MB";
    return Math.max(1, Math.round(n / 1024)) + " KB";
  }

  function updateDlSelectionUi() {
    const n = dlSelected.size;
    $("dlSelectedCount").textContent = n + " selected";
    const btn = $("dlImportBtn");
    btn.disabled = n === 0 || dlImporting;
    btn.textContent = dlImporting ? "Importing…" : (n ? "Import Selected to Apple Photos (" + n + ")" : "Import Selected to Apple Photos");
    const trashBtn = $("dlTrashBtn");
    if (trashBtn) {
      trashBtn.disabled = n === 0 || dlImporting || dlTrashing;
      trashBtn.textContent = dlTrashing ? "Moving to Trash…" : (n ? "Move to Trash (" + n + ")" : "Move to Trash");
    }
    btn.disabled = n === 0 || dlImporting || dlTrashing;
    $("dlSelectRow").classList.toggle("hidden", !dlImages.length);
  }

  function renderDownloadsGrid() {
    const scroll = $("dlScroll");
    const list = dlVisibleImages();
    if (!dlImages.length) {
      scroll.innerHTML = '<div class="ap-status">No images found in this Downloads folder.</div>';
      updateDlSelectionUi();
      return;
    }
    if (!list.length) {
      scroll.innerHTML = '<div class="ap-status">No Downloads images match “' + esc(searchQuery) + "”.</div>";
      updateDlSelectionUi();
      return;
    }
    scroll.innerHTML = '<div class="downloads-grid" id="dlGrid">' + list.map((im) => {
      const sel = dlSelected.has(im.rel_path);
      const when = im.mtime ? new Date(im.mtime * 1000).toLocaleDateString() : "";
      return '<div class="dl-card' + (sel ? " is-selected" : "") + '" data-dl="' + esc(im.rel_path) + '" role="checkbox" aria-checked="' + (sel ? "true" : "false") + '" tabindex="0" title="' + esc(im.rel_path + " · " + fmtBytes(im.size) + (when ? " · " + when : "")) + '">' +
        '<div class="dl-thumb"><img src="' + esc(im.url) + '" alt="' + esc(im.name) + '" loading="lazy" />' +
        '<span class="web-check" aria-hidden="true">' + (sel ? "✓" : "") + "</span>" +
        '<button type="button" class="web-preview-btn dl-preview-btn" data-dlprev="' + esc(im.rel_path) + '" title="View full size (or double-click the photo)">⤢ Full size</button></div>' +
        '<div class="dl-caption"><span class="dl-name">' + esc(im.name) + '</span><span class="dl-size">' + esc(fmtBytes(im.size)) + "</span></div>" +
        "</div>";
    }).join("") + "</div>";
    scroll.querySelectorAll(".dl-card").forEach((card) => {
      const toggle = () => {
        const rel = card.dataset.dl;
        if (dlSelected.has(rel)) dlSelected.delete(rel);
        else dlSelected.add(rel);
        const sel = dlSelected.has(rel);
        card.classList.toggle("is-selected", sel);
        card.setAttribute("aria-checked", sel ? "true" : "false");
        card.querySelector(".web-check").textContent = sel ? "✓" : "";
        updateDlSelectionUi();
      };
      card.addEventListener("click", (e) => {
        if (e.target.closest(".web-preview-btn")) return;
        toggle();
      });
      card.addEventListener("dblclick", (e) => {
        if (e.target.closest(".web-preview-btn")) return;
        const pb = card.querySelector("[data-dlprev]");
        if (pb) pb.click();
      });
      card.addEventListener("keydown", (e) => {
        if (e.key === " " || e.key === "Enter") { e.preventDefault(); toggle(); }
      });
    });
    scroll.querySelectorAll("[data-dlprev]").forEach((b) => {
      b.addEventListener("click", (e) => {
        e.stopPropagation();
        const rel = b.dataset.dlprev;
        const items = list.map((im) => ({ url: im.url, path: im.rel_path }));
        openLightbox(items, Math.max(0, list.findIndex((im) => im.rel_path === rel)), "downloads");
      });
    });
    updateDlSelectionUi();
  }

  async function loadDownloads() {
    const seq = ++dlSeq;
    const folder = $("dlFolderSelect").value || dlFolder || "all";
    const sort = $("dlSortSelect").value || "newest";
    if (!dlLoadedOnce) $("dlScroll").innerHTML = '<div class="ap-status">Loading images from Downloads…</div>';
    try {
      const data = await api("/api/downloads/images?folder=" + encodeURIComponent(folder) + "&sort=" + encodeURIComponent(sort));
      if (seq !== dlSeq) return;
      dlLoadedOnce = true;
      dlImages = data.images || [];
      const present = new Set(dlImages.map((im) => im.rel_path));
      dlSelected = new Set([...dlSelected].filter((p) => present.has(p)));
      const sel = $("dlFolderSelect");
      sel.innerHTML = (data.folders || []).map((f) => '<option value="' + esc(f.id) + '">' + esc(f.label) + " (" + f.count + ")</option>").join("");
      sel.value = [...sel.options].some((o) => o.value === folder) ? folder : "all";
      dlFolder = sel.value;
      $("dlCount").textContent = data.count + (data.count === 1 ? " image" : " images");
      renderDownloadsGrid();
    } catch (err) {
      if (seq !== dlSeq) return;
      $("dlScroll").innerHTML = '<div class="ap-status">Could not read Downloads: ' + esc(err.message) + "</div>";
    }
  }

  async function importSelectedDownloads() {
    if (dlImporting || !dlSelected.size) return;
    const album = $("dlAlbum").value.trim();
    if (!album) { showToast("Enter the Apple Photos album to import into."); $("dlAlbum").focus(); return; }
    const paths = dlImages.filter((im) => dlSelected.has(im.rel_path)).map((im) => im.rel_path);
    const moveToTrash = $("dlMoveToTrash").checked;
    dlImporting = true;
    updateDlSelectionUi();
    const result = $("dlResult");
    result.classList.remove("hidden", "is-error");
    result.textContent = "Importing " + paths.length + (paths.length === 1 ? " photo" : " photos") + " into Apple Photos album “" + album + "”…";
    try {
      const data = await api("/api/downloads/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ album, paths, move_to_trash: moveToTrash }),
      });
      const imported = Number(data.imported || 0);
      const failed = data.failed || [];
      let msg = "Imported " + imported + (imported === 1 ? " photo" : " photos") + " into Apple Photos album “" + (data.album || album) + "”.";
      if (failed.length) msg += " " + failed.length + " skipped.";
      if (moveToTrash) msg += " Moved " + Number(data.trashed || 0) + " to Trash.";
      result.innerHTML = "<span>" + esc(msg) + "</span>" +
        (failed.length ? "<ul>" + failed.slice(0, 6).map((f) => "<li>" + esc(f.error || "failed") + ": " + esc(f.path || "") + "</li>").join("") + "</ul>" : "");
      if (imported) {
        dlSelected = new Set();
        showToast(msg);
        loadPhotosAlbumNames(true);
        if (moveToTrash) await loadDownloads();
        else renderDownloadsGrid();
      }
    } catch (err) {
      result.classList.add("is-error");
      result.textContent = "Import failed: " + err.message;
    } finally {
      dlImporting = false;
      updateDlSelectionUi();
    }
  }

  $("dlFolderSelect").addEventListener("change", () => { dlFolder = $("dlFolderSelect").value; loadDownloads(); });
  $("dlSortSelect").addEventListener("change", () => loadDownloads());
  $("dlRefreshBtn").addEventListener("click", () => loadDownloads());
  $("dlSelectAllBtn").addEventListener("click", () => {
    dlVisibleImages().forEach((im) => dlSelected.add(im.rel_path));
    renderDownloadsGrid();
  });
  $("dlClearBtn").addEventListener("click", () => { dlSelected = new Set(); renderDownloadsGrid(); });
  async function trashSelectedDownloads() {
    if (dlTrashing || dlImporting || !dlSelected.size) return;
    const paths = dlImages.filter((im) => dlSelected.has(im.rel_path)).map((im) => im.rel_path);
    if (!paths.length) return;
    const n = paths.length;
    dlTrashing = true;
    updateDlSelectionUi();
    const result = $("dlResult");
    result.classList.remove("hidden", "is-error");
    result.textContent = "Moving " + n + (n === 1 ? " photo" : " photos") + " to Trash…";
    try {
      const data = await api("/api/downloads/trash", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ paths }),
      });
      const trashed = Number(data.trashed || 0);
      const failed = data.failed || [];
      let msg = "Moved " + trashed + (trashed === 1 ? " photo" : " photos") + " to Trash.";
      if (failed.length) msg += " " + failed.length + " skipped.";
      const gone = new Set(data.trashed_paths || (failed.length ? [] : paths));
      dlImages = dlImages.filter((im) => !gone.has(im.rel_path));
      gone.forEach((p) => dlSelected.delete(p));
      result.innerHTML = "<span>" + esc(msg) + "</span>" +
        (failed.length ? "<ul>" + failed.slice(0, 6).map((f) => "<li>" + esc(f.error || "failed") + ": " + esc(f.path || "") + "</li>").join("") + "</ul>" : "");
      renderDownloadsGrid();
      // Refresh folder counts/labels; keep the status message visible.
      await loadDownloads();
      result.classList.remove("hidden");
    } catch (err) {
      result.classList.add("is-error");
      result.textContent = "Move to Trash failed: " + err.message;
    } finally {
      dlTrashing = false;
      updateDlSelectionUi();
    }
  }

  $("dlImportBtn").addEventListener("click", importSelectedDownloads);
  $("dlTrashBtn").addEventListener("click", trashSelectedDownloads);

  initTheme();
  loadStories();
})();
