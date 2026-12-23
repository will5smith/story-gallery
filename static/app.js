(() => {
  let stories = [];
  let filter = { type: "library", value: "all" };
  let searchQuery = "";
  let sortBy = "random";
  let randomOrderMap = new Map();
  let aspectMode = "portrait";
  let activeReaderId = null;
  let activeFormat = "pdf";
  let stripOpen = false;
  let editorGallery = []; // [{path, url}]
  let lightboxItems = [];
  let lightboxIndex = 0;
  let isLocked = false;

  const $ = (id) => document.getElementById(id);

  const removedPhotoUndoByStory = {};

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

  // Zoom & Aspect
  const savedZoom = localStorage.getItem("sg-zoom") || "250";
  $("zoomSlider").value = savedZoom;
  document.documentElement.style.setProperty("--tile-size", `${savedZoom}px`);
  $("zoomSlider").addEventListener("input", (e) => {
    document.documentElement.style.setProperty("--tile-size", `${e.target.value}px`);
    localStorage.setItem("sg-zoom", e.target.value);
  });

  $("aspectToggle").addEventListener("click", () => {
    const modes = ["portrait", "square", "fit"];
    aspectMode = modes[(modes.indexOf(aspectMode) + 1) % modes.length];
    $("aspectToggle").textContent = { portrait: "Portrait", square: "Square", fit: "Full Fit" }[aspectMode];
    const grid = $("photoGrid");
    grid.classList.toggle("square-mode", aspectMode === "square");
    grid.classList.toggle("fit-mode", aspectMode === "fit");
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
            $("readerFrame").src = res.story.html_url + "?t=" + Date.now();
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
  }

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
      if (sortBy === "actress-asc" || sortBy === "actress") return (a.actress || "zzz").localeCompare(b.actress || "zzz") || a.title.localeCompare(b.title);
      if (sortBy === "actress-desc") return (b.actress || "").localeCompare(a.actress || "") || a.title.localeCompare(b.title);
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

  function displayStoryTitle(s) {
    const raw = (s.title || "").trim();
    if (!raw) return "";
    const idx = raw.indexOf(" — ");
    if (idx > 0 && s.actress) {
      const prefix = raw.slice(0, idx).trim().toLowerCase();
      const act = s.actress.trim().toLowerCase();
      if (prefix === act || prefix.includes(act) || act.includes(prefix)) {
        return raw.slice(idx + 3).trim();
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
        const subMeta = s.actress || "";
        return `
          <article class="photo-card" data-id="${esc(s.id)}">
            <div class="photo-media">
              ${media}
              <div class="card-hover-layer">
                <div class="card-hover-top">
                  <button class="card-action-btn ${s.favorite ? "is-fav" : ""}" data-action="fav">${s.favorite ? "♥" : "♡"}</button>
                  <button class="card-action-btn" data-action="edit">✎</button>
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
      renderPhotoStrip(updated);
    }
  }

  // Reader + Photo Strip + Lightbox
  async function openReader(id) {
    const s = stories.find((x) => x.id === id);
    if (!s) return;
    activeReaderId = id;
    activeFormat = s.has_html ? "html" : (s.has_pdf ? "pdf" : "photos");
    stripOpen = false;
    $("readerOverlay").classList.remove("hidden");
    syncReaderChrome(s);
    loadReaderView(s);
    renderPhotoStrip(s);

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

    const gLen = (s.gallery || []).length;
    $("segPdf").classList.toggle("hidden", !s.has_pdf);
    $("segHtml").classList.toggle("hidden", !s.has_html);
    $("segPhotos").classList.remove("hidden");
    $("segPhotos").textContent = `Photos (${gLen})`;
    $("stripToggleBtn").classList.remove("hidden");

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
    if (activeFormat === "photos") loadReaderView(res.story);
    else if (activeFormat === "html" && res.story.html_url) {
      $("readerFrame").src = res.story.html_url + "?t=" + Date.now();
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
      if (activeFormat === "photos") loadReaderView(res.story);
      else if (activeFormat === "html" && res.story.html_url) {
        $("readerFrame").src = res.story.html_url + "?t=" + Date.now();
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
    if (activeFormat === "photos") loadReaderView(res.story);
    else if (activeFormat === "html" && res.story.html_url) {
      $("readerFrame").src = res.story.html_url + "?t=" + Date.now();
    }
    const n = newPaths.length;
    showToast(res.added_to_html ? `Added ${n} ${n === 1 ? "photo" : "photos"} to story & gallery!` : `Added ${n} ${n === 1 ? "photo" : "photos"}!`);
  }

  window.addEventListener("message", (e) => {
    if (e.data && e.data.type === "story-updated" && e.data.story) {
      if (e.data.undo_id || e.data.removed_path) {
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

  // Apple Photos Picker
  let apAlbums = [];
  let apSelectedPaths = new Set();
  let apHideAdded = false;
  let apCurrentItems = [];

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

  async function openApplePhotosPicker() {
    apSelectedPaths = new Set();
    syncApSelectedBtn();
    $("applePhotosOverlay").classList.remove("hidden");
    $("apAlbumFilter").value = "";
    $("apGridWrap").innerHTML = '<div class="ap-status">Loading Apple Photos albums…</div>';

    if (!apAlbums.length) {
      try {
        const data = await api("/api/apple-photos/albums");
        apAlbums = data.albums || [];
      } catch (err) {
        $("apGridWrap").innerHTML = '<div class="ap-status">Could not read Apple Photos albums.</div>';
        return;
      }
    }

    const activeStory = stories.find((x) => x.id === activeReaderId);
    const actress = ((activeStory && activeStory.actress) || "").toLowerCase();
    renderApAlbumOptions("");

    let best = "";
    if (actress) {
      const firstWord = actress.split(/\s+/)[0];
      best = apAlbums.find((a) => a.toLowerCase() === actress)
        || apAlbums.find((a) => a.toLowerCase().includes(actress) || actress.includes(a.toLowerCase()))
        || (firstWord.length >= 4 ? apAlbums.find((a) => a.toLowerCase().includes(firstWord)) : "")
        || "";
    }
    if (!best && apAlbums.length) best = apAlbums[0];
    if (best) {
      $("apAlbumSelect").value = best;
      loadApAlbum(best, false);
    } else {
      $("apGridWrap").innerHTML = '<div class="ap-status">No Apple Photos albums found.</div>';
    }
  }

  function renderApAlbumOptions(q) {
    const query = (q || "").trim().toLowerCase();
    const filtered = query ? apAlbums.filter((a) => a.toLowerCase().includes(query)) : apAlbums;
    const prev = $("apAlbumSelect").value;
    $("apAlbumSelect").innerHTML = filtered.map((a) => `<option value="${esc(a)}">${esc(a)}</option>`).join("");
    if (prev && filtered.includes(prev)) $("apAlbumSelect").value = prev;
  }

  function renderApGrid() {
    const items = apCurrentItems || [];
    if (!items.length) return;
    const addedKeys = getAddedKeysForActiveStory();
    let addedCount = 0;
    const decorated = items.map((it) => {
      const added = isApItemAlreadyAdded(it, addedKeys);
      if (added) addedCount++;
      return { ...it, added };
    });
    const visible = apHideAdded ? decorated.filter((it) => !it.added) : decorated;

    const metaBar = `
      <div class="ap-meta-bar">
        <span>${items.length} photos in album${addedCount ? ` · <strong>${addedCount}</strong> already added` : ""}</span>
        ${addedCount ? `<label class="ap-hide-toggle"><input type="checkbox" id="apHideAddedChk" ${apHideAdded ? "checked" : ""}/> Hide already added</label>` : ""}
      </div>`;

    const gridHtml = visible.length
      ? `<div class="ap-grid">${visible.map((it) => {
          const isSel = apSelectedPaths.has(it.path);
          return `
        <div class="ap-tile${it.added ? " already-added" : ""}${isSel ? " selected" : ""}" data-path="${esc(it.path)}">
          <img src="${esc(it.url)}" loading="lazy" />
          ${it.added ? '<div class="ap-added-badge">Added ✓</div>' : ""}
          <div class="ap-check">✓</div>
        </div>`;
        }).join("")}</div>`
      : `<div class="ap-status">All ${items.length} photos in this album have already been added to this story.</div>`;

    $("apGridWrap").innerHTML = metaBar + gridHtml;

    const chk = $("apHideAddedChk");
    if (chk) {
      chk.onchange = () => {
        apHideAdded = chk.checked;
        renderApGrid();
      };
    }

    $("apGridWrap").querySelectorAll(".ap-tile").forEach((tile) => {
      tile.onclick = () => {
        const p = tile.dataset.path;
        if (apSelectedPaths.has(p)) {
          apSelectedPaths.delete(p);
          tile.classList.remove("selected");
        } else {
          apSelectedPaths.add(p);
          tile.classList.add("selected");
        }
        syncApSelectedBtn();
      };
    });
  }

  async function loadApAlbum(albumName, forceRefresh = false) {
    if (!albumName) return;
    apSelectedPaths = new Set();
    apCurrentItems = [];
    syncApSelectedBtn();
    $("apGridWrap").innerHTML = `<div class="ap-status">Loading all photos from “${esc(albumName)}”… (first load may take a moment for large albums)</div>`;
    try {
      const qs = `name=${encodeURIComponent(albumName)}&limit=0${forceRefresh ? "&refresh=1" : ""}`;
      const data = await api(`/api/apple-photos/album?${qs}`);
      const items = data.items || [];
      if (!items.length) {
        $("apGridWrap").innerHTML = `<div class="ap-status">No photos found in “${esc(albumName)}”.</div>`;
        return;
      }
      apCurrentItems = items;
      renderApGrid();
    } catch (err) {
      $("apGridWrap").innerHTML = `<div class="ap-status">Error loading album: ${esc(err.message)}</div>`;
    }
  }

  function syncApSelectedBtn() {
    const n = apSelectedPaths.size;
    $("apSelectedCount").textContent = `${n} selected`;
    $("apAddSelectedBtn").disabled = n === 0;
  }

  function closeApplePhotosPicker() {
    $("applePhotosOverlay").classList.add("hidden");
  }

  $("readerApplePhotosBtn").addEventListener("click", openApplePhotosPicker);
  $("apClose").addEventListener("click", closeApplePhotosPicker);
  $("apCancel").addEventListener("click", closeApplePhotosPicker);
  $("apAlbumSelect").addEventListener("change", () => loadApAlbum($("apAlbumSelect").value, false));
  $("apRefreshBtn").addEventListener("click", () => loadApAlbum($("apAlbumSelect").value, true));
  $("apAlbumFilter").addEventListener("input", (e) => {
    renderApAlbumOptions(e.target.value);
    if ($("apAlbumSelect").value) loadApAlbum($("apAlbumSelect").value, false);
  });
  $("apAddSelectedBtn").addEventListener("click", async () => {
    const paths = [...apSelectedPaths];
    if (!paths.length) return;
    $("apAddSelectedBtn").disabled = true;
    await addPhotosToActiveStory(paths);
    recordAddedApPhotos(paths);
    closeApplePhotosPicker();
  });

  function loadReaderView(s) {
    if (activeFormat === "photos") {
      $("readerFrame").classList.add("hidden");
      $("readerFrame").src = "about:blank";
      const pv = $("readerPhotosView");
      pv.classList.remove("hidden");
      const items = s.gallery || [];
      pv.innerHTML = `
        <div class="photos-toolbar">
          <div class="photos-toolbar-left">${items.length} ${items.length === 1 ? "photo" : "photos"} in this story — click any photo to view, set as cover, or remove.</div>
          <div class="photos-toolbar-right">
            <button class="secondary-btn" id="pvApplePhotosBtn">📷 Apple Photos</button>
            <button class="secondary-btn" id="pvUploadBtn">+ Upload Photos</button>
            <button class="primary-btn" id="pvBrowseBtn">+ Browse Mac…</button>
          </div>
        </div>
        <div class="reader-photos-grid">
          ${items.map((g, idx) => `
            <div class="reader-photo-tile" data-gidx="${idx}">
              <img src="${esc(g.url)}" loading="lazy" />
              ${g.path === s.cover_path ? '<span class="tile-cover-tag">Cover</span>' : ''}
              <div class="tile-overlay-btns">
                <button class="tile-mini-btn cov" data-covidx="${idx}" title="Set as Cover">Cover</button>
                <button class="tile-mini-btn del" data-delidx="${idx}" title="Remove Photo">✕</button>
              </div>
            </div>`).join("")}
        </div>`;

      $("pvApplePhotosBtn").onclick = () => openApplePhotosPicker();
      $("pvUploadBtn").onclick = () => $("readerAddPhotosInput").click();
      $("pvBrowseBtn").onclick = async () => {
        const picked = await pickMacFile("gallery", true);
        if (picked && picked.items) await addPhotosToActiveStory(picked.items.map((x) => x.path));
      };

      pv.querySelectorAll(".reader-photo-tile").forEach((el) => {
        el.onclick = async (e) => {
          const delBtn = e.target.closest("[data-delidx]");
          if (delBtn) {
            e.stopPropagation();
            const g = items[Number(delBtn.dataset.delidx)];
            if (g) await removePhotoFromActiveStory(g.path);
            return;
          }
          const covBtn = e.target.closest("[data-covidx]");
          if (covBtn) {
            e.stopPropagation();
            const g = items[Number(covBtn.dataset.covidx)];
            if (g) {
              const res = await api(`/api/stories/${s.id}`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ cover_path: g.path }),
              });
              updateLocalStory(res.story);
              loadReaderView(res.story);
              showToast("Updated cover photo!");
            }
            return;
          }
          openLightbox(items, Number(el.dataset.gidx));
        };
      });
    } else {
      $("readerPhotosView").classList.add("hidden");
      $("readerFrame").classList.remove("hidden");
      const url = activeFormat === "pdf" ? s.pdf_url : s.html_url;
      $("readerFrame").src = url || "about:blank";
    }
  }

  function renderPhotoStrip(s) {
    const g = s.gallery || [];
    const bar = $("photoStripBar");
    if (!stripOpen || activeFormat === "photos") {
      bar.classList.add("hidden");
      return;
    }
    bar.classList.remove("hidden");
    const undoStack = removedPhotoUndoByStory[s.id] || [];
    const undoBtnHtml = undoStack.length
      ? `<button class="strip-undo-btn" id="stripUndoPhotoBtn" title="Restore last removed photo">↩ Undo (${undoStack.length})</button>`
      : "";
    $("photoStripTrack").innerHTML =
      g.map((item, i) => `<button class="strip-thumb" data-gidx="${i}" title="View Photo ${i + 1}"><img src="${esc(item.url)}" loading="lazy" /></button>`).join("") +
      `<button class="strip-add-btn" id="stripAddPhotoBtn" title="Add Photos to Story">+</button>` +
      undoBtnHtml;
    $("photoStripTrack").querySelectorAll(".strip-thumb").forEach((btn) => {
      btn.onclick = () => openLightbox(g, Number(btn.dataset.gidx));
    });
    $("stripAddPhotoBtn").onclick = () => $("readerAddPhotosInput").click();
    const undoBtn = $("stripUndoPhotoBtn");
    if (undoBtn) undoBtn.onclick = () => undoLastPhotoRemoval(s.id);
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

  $("readerAddPhotoBtn").addEventListener("click", () => $("readerAddPhotosInput").click());

  $("stripToggleBtn").addEventListener("click", () => {
    stripOpen = !stripOpen;
    const s = stories.find((x) => x.id === activeReaderId);
    if (s) renderPhotoStrip(s);
  });

  function openLightbox(items, idx) {
    if (!items.length) return;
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
    if (!item || !activeReaderId) return;
    const res = await api(`/api/stories/${activeReaderId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cover_path: item.path }),
    });
    updateLocalStory(res.story);
    showToast("Updated cover photo!");
  });

  function closeReader() {
    activeReaderId = null;
    $("readerOverlay").classList.add("hidden");
    $("readerFrame").src = "about:blank";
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
    activeFormat = btn.dataset.fmt;
    syncReaderChrome(s);
    loadReaderView(s);
    renderPhotoStrip(s);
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

  initTheme();
  loadStories();
})();
