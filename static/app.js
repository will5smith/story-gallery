(() => {
  let stories = [];
  let filter = { type: "library", value: "all" };
  let searchQuery = "";
  let sortBy = "actress-asc";
  let randomOrderMap = new Map();
  let activeReaderId = null;
  let activeFormat = "pdf";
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
      : "Restore the last removed text";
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
          setReaderFrameUrl(res.story.html_url + "?t=" + Date.now());
        }
        showToast(entry.kind === "section" ? "Section restored!" : "Text restored!");
      }
    } catch (err) {
      showToast("Could not undo — that removal can no longer be restored.");
    }
    refreshTextUndoButton();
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
    $("homeCardSizeGroup").querySelectorAll(".size-pill-btn").forEach((b) => {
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
  $("searchInput").addEventListener("input", (e) => { searchQuery = e.target.value.trim().toLowerCase(); renderGrid(); });
  $("sortSelect").addEventListener("change", (e) => {
    sortBy = e.target.value;
    if (sortBy === "random") reshuffleStories();
    renderGrid();
  });

  if ($("shuffleBtn")) {
    $("shuffleBtn").addEventListener("click", () => {
      sortBy = "random";
      $("sortSelect").value = "random";
      reshuffleStories();
      renderGrid();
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
        const res = await api(`/api/stories/${s.id}/html-images/redistribute`, { method: "POST" });
        if (res && res.story) {
          const stack = (removedPhotoUndoByStory[s.id] = removedPhotoUndoByStory[s.id] || []);
          stack.push({ undo_id: res.undo_id || "", path: "" });
          updateLocalStory(res.story);
          if (activeFormat === "html" && res.story.html_url) {
            setReaderFrameUrl(res.story.html_url + "?t=" + Date.now());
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
      renderGrid();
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
    renderGrid();
    populateDatalists();
    await syncReaderFromUrl();
  }

  // --- URL <-> open story sync (so refresh keeps the current story open) -----
  function readStoryFromUrl() {
    const raw = (location.hash || "").replace(/^#/, "");
    if (!raw) return null;
    const params = new URLSearchParams(raw);
    const id = params.get("story");
    if (!id) return null;
    return { id, fmt: params.get("fmt") || "" };
  }

  function storyHash(id, fmt) {
    let h = "#story=" + encodeURIComponent(id);
    if (fmt) h += "&fmt=" + encodeURIComponent(fmt);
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

  function urlFormat(fmt) {
    return fmt === "html" || fmt === "pdf" ? fmt : "";
  }

  async function syncReaderFromUrl() {
    const target = readStoryFromUrl();
    if (!target) {
      if (activeReaderId) closeReader({ fromHistory: true });
      return;
    }
    const s = stories.find((x) => x.id === target.id);
    if (!s) {
      if (activeReaderId) closeReader({ fromHistory: true });
      writeStoryUrl(null, null, "replace");
      return;
    }
    if (activeReaderId === s.id) {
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
    await openReader(s.id, { fromHistory: true, format: target.fmt });
  }

  window.addEventListener("popstate", () => { syncReaderFromUrl(); });
  window.addEventListener("hashchange", () => { syncReaderFromUrl(); });


  function populateDatalists() {
    const albums = [...new Set(stories.map((s) => s.album).filter(Boolean))].sort();
    const actresses = [...new Set(stories.map((s) => s.actress).filter(Boolean))].sort();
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
    $("count-unread").textContent = activeStories.filter((s) => s.status === "unread").length;
    $("count-reading").textContent = activeStories.filter((s) => s.status === "reading").length;
    $("count-finished").textContent = activeStories.filter((s) => s.status === "finished").length;
    $("count-backlog").textContent = backlogStories.length;

    const albumCounts = {};
    const actressCounts = {};
    activeStories.forEach((s) => {
      if (s.album) albumCounts[s.album] = (albumCounts[s.album] || 0) + 1;
      if (s.actress) actressCounts[s.actress] = (actressCounts[s.actress] || 0) + 1;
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
        $("sidebar").classList.remove("open");
        renderSidebar();
        renderGrid();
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
      else if (filter.type === "actress" && s.actress !== filter.value) return false;

      if (searchQuery) {
        const hay = `${s.title} ${s.actress} ${s.album} ${(s.tags || []).join(" ")} ${s.notes}`.toLowerCase();
        if (!hay.includes(searchQuery)) return false;
      }
      return true;
    });

    if (sortBy === "random" && randomOrderMap.size === 0 && stories.length) {
      reshuffleStories();
    }
    list.sort((a, b) => {
      if (sortBy === "random") {
        const ra = randomOrderMap.has(a.id) ? randomOrderMap.get(a.id) : 999999;
        const rb = randomOrderMap.has(b.id) ? randomOrderMap.get(b.id) : 999999;
        return ra - rb;
      }
      if (sortBy === "recent") return (b.last_opened || 0) - (a.last_opened || 0) || b.created_at - a.created_at;
      if (sortBy === "title") return a.title.localeCompare(b.title);
      if (sortBy === "actress-asc" || sortBy === "actress") return (displayCardActress(a) || "zzz").localeCompare(displayCardActress(b) || "zzz") || a.title.localeCompare(b.title);
      if (sortBy === "actress-desc") return (displayCardActress(b) || "").localeCompare(displayCardActress(a) || "") || a.title.localeCompare(b.title);
      if (sortBy === "photos-desc") return (b.gallery?.length || 0) - (a.gallery?.length || 0) || a.title.localeCompare(b.title);
      if (sortBy === "photos-asc") return (a.gallery?.length || 0) - (b.gallery?.length || 0) || a.title.localeCompare(b.title);
      return (b.created_at || 0) - (a.created_at || 0);
    });
    return list;
  }

  function viewHeading() {
    if (filter.type === "backlog") return "To Build Later";
    if (filter.type === "library") return { all: "All Stories", favorites: "Favorites", recent: "Recently Read" }[filter.value] || "All Stories";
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

  function renderGrid() {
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
    renderGrid();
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
    const wasOpen = !!activeReaderId && !$("readerOverlay").classList.contains("hidden");
    activeReaderId = id;
    activeFormat = defaultFormat(s);
    if (opts.format && formatAllowed(s, opts.format)) activeFormat = opts.format;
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
    $("readerStatus").value = s.status || "unread";
    $("readerFav").textContent = s.favorite ? "♥" : "♡";
    $("readerFav").classList.toggle("is-fav", !!s.favorite);

    $("segPdf").classList.toggle("hidden", !s.has_pdf);
    $("segHtml").classList.toggle("hidden", !s.has_html);
    // Nothing to switch between when the story has no HTML/PDF file.
    $("formatSwitch").classList.toggle("hidden", !s.has_pdf && !s.has_html);

    $("formatSwitch").querySelectorAll(".seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.fmt === activeFormat);
    });
  }

  async function removePhotoFromActiveStory(photoPath) {
    const s = stories.find((x) => x.id === activeReaderId);
    if (!s) return;
    let res;
    if (s.has_html) {
      res = await api(`/api/stories/${s.id}/html-images/remove`, {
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
      setReaderFrameUrl(res.story.html_url + "?t=" + Date.now());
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
      res = await api(`/api/stories/${sid}/html-images/undo`, {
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
        setReaderFrameUrl(res.story.html_url + "?t=" + Date.now());
      }
      showToast("Photo restored!");
    }
  }

  async function addPhotosToActiveStory(newPaths) {
    const s = stories.find((x) => x.id === activeReaderId);
    if (!s || !newPaths.length) return;
    let res;
    if (s.has_html) {
      res = await api(`/api/stories/${s.id}/html-images/add`, {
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
      setReaderFrameUrl(res.story.html_url + "?t=" + Date.now());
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
    panelTab = tab === "story" ? "story" : "apple";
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
    const url = activeFormat === "pdf" ? s.pdf_url : s.html_url;
    setReaderFrameUrl(url || "about:blank");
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
    const storyOnly = source !== "apple";
    $("lightboxSetCover").classList.toggle("hidden", !storyOnly);
    $("lightboxRemovePhoto").classList.toggle("hidden", !storyOnly);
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
    activeReaderId = null;
    refreshTextUndoButton();
    if (!opts.fromHistory && readStoryFromUrl()) writeStoryUrl(null, null, "replace");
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
    if (!formatAllowed(s, btn.dataset.fmt)) return;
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
    const url = activeFormat === "html" ? s.html_url : s.pdf_url;
    if (url) window.open(url, "_blank");
  });

  $("readerReveal").addEventListener("click", async () => {
    const s = stories.find((x) => x.id === activeReaderId);
    if (!s) return;
    const path = activeFormat === "html" ? s.html_path : s.pdf_path;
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
    renderGrid();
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

  initTheme();
  loadStories();
})();
