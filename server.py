#!/usr/bin/env python3
"""
Story Gallery — Local Apple Photos-style gallery, photo strip, privacy lock & PDF/HTML reader.
Runs locally on http://127.0.0.1:8765 using only Python 3 standard library.
"""
import html as html_mod
import json
import mimetypes
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from html.parser import HTMLParser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
# Optional environment overrides (used by the isolated E2E test server).
# When unset, paths are exactly the defaults next to server.py.
def _env_dir(name, default):
    val = (os.environ.get(name) or "").strip()
    return os.path.abspath(os.path.expanduser(val)) if val else default


DATA_DIR = _env_dir("STORY_GALLERY_DATA_DIR", os.path.join(BASE_DIR, "data"))
UPLOADS_DIR = _env_dir("STORY_GALLERY_UPLOADS_DIR", os.path.join(BASE_DIR, "uploads"))
UPLOAD_COVERS = os.path.join(UPLOADS_DIR, "covers")
UPLOAD_STORIES = os.path.join(UPLOADS_DIR, "stories")
UPLOAD_GALLERY = os.path.join(UPLOADS_DIR, "gallery")
DB_PATH = os.path.join(DATA_DIR, "stories.json")
PORT = int(os.environ.get("STORY_GALLERY_PORT", "8765"))
PHOTO_UNDO_STACK = {}  # undo_id -> {story_id, html_path, html_raw, gallery_paths, cover_path, target}
PHOTO_UNDO_ORDER = []
TEXT_UNDO_STACK = {}  # undo_id -> {story_id, html_path, html_raw, kind}
TEXT_UNDO_ORDER = []


def push_text_undo(sid, html_path, kind):
    """Snapshot a story's HTML before a text/section removal so it can be undone."""
    hp_exp = expand_path(html_path or "")
    if not hp_exp or not os.path.isfile(hp_exp):
        return ""
    undo_id = uuid.uuid4().hex[:12]
    TEXT_UNDO_STACK[undo_id] = {
        "story_id": sid,
        "html_path": hp_exp,
        "html_raw": pathlib.Path(hp_exp).read_text(encoding="utf-8", errors="ignore"),
        "kind": kind,
    }
    TEXT_UNDO_ORDER.append(undo_id)
    while len(TEXT_UNDO_ORDER) > 60:
        TEXT_UNDO_STACK.pop(TEXT_UNDO_ORDER.pop(0), None)
    return undo_id


def drop_text_undo(undo_id):
    if undo_id and TEXT_UNDO_STACK.pop(undo_id, None) is not None and undo_id in TEXT_UNDO_ORDER:
        TEXT_UNDO_ORDER.remove(undo_id)

sys.path.insert(0, BASE_DIR)
import sync_story  # noqa: E402

mimetypes.add_type("application/pdf", ".pdf")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("image/heic", ".heic")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/manifest+json", ".webmanifest")


def expand_path(p):
    if not p:
        return ""
    p = p.strip()
    if p.startswith(("http://", "https://")):
        return p
    return os.path.abspath(os.path.expanduser(p))


def load_db():
    os.makedirs(DATA_DIR, exist_ok=True)
    if not os.path.exists(DB_PATH):
        data = {"stories": []}
        save_db(data)
        return data
    with open(DB_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_db(data):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = DB_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, DB_PATH)


def file_to_url(path):
    if not path:
        return ""
    if path.startswith(("http://", "https://")):
        return path
    abs_p = expand_path(path)
    if not os.path.exists(abs_p):
        return ""
    return "/local-file" + urllib.parse.quote(abs_p)



def detect_story_language(s):
    if s.get("language"):
        return s["language"]
    blob = " ".join([
        s.get("title") or "",
        s.get("album") or "",
        " ".join(s.get("tags") or []),
    ])
    if re.search(r"[\u0C00-\u0C7F]", blob) or "telugu" in blob.lower():
        return "Telugu"
    if re.search(r"[\u0900-\u097F]", blob) or "hindi" in blob.lower():
        return "Hindi"
    if re.search(r"[\u0B80-\u0BFF]", blob) or "tamil" in blob.lower():
        return "Tamil"
    hp = expand_path(s.get("html_path", ""))
    if hp and os.path.isfile(hp):
        try:
            with open(hp, "r", encoding="utf-8", errors="ignore") as f:
                sample = f.read(4096)
            if re.search(r"[\u0C00-\u0C7F]", sample):
                return "Telugu"
            if re.search(r"[\u0900-\u097F]", sample):
                return "Hindi"
            if re.search(r"[\u0B80-\u0BFF]", sample):
                return "Tamil"
        except Exception:
            pass
    return "English"


def serialize_story(s):
    out = dict(s)
    out["cover_url"] = file_to_url(s.get("cover_path", ""))
    out["pdf_url"] = file_to_url(s.get("pdf_path", ""))
    hp = expand_path(s.get("html_path", ""))
    out["html_url"] = f"/story-html/{urllib.parse.quote(s['id'])}" if (hp and os.path.isfile(hp)) else ""
    out["has_pdf"] = bool(out["pdf_url"])
    out["has_html"] = bool(out["html_url"])
    tp = tenglish_html_file(s)
    out["tenglish_html_url"] = f"/story-html/{urllib.parse.quote(s['id'])}?lang=en" if tp else ""
    out["has_tenglish"] = bool(tp)
    out["language"] = detect_story_language(s)
    gpaths = list(s.get("gallery_paths") or [])
    gallery = []
    seen_keys = set()

    def _add_gallery_item(raw_p, html_dir=""):
        if not raw_p:
            return
        rp = raw_p.strip()
        if not rp or rp.startswith("data:"):
            return
        norm = normalize_img_key(rp, html_dir=html_dir)
        if not norm:
            return
        key = norm if norm.startswith(("http://", "https://")) else os.path.basename(norm)
        if norm in seen_keys or (key and key in seen_keys):
            return
        u = file_to_url(norm)
        if u:
            seen_keys.add(norm)
            if key:
                seen_keys.add(key)
            gallery.append({"path": norm, "url": u})

    for gp in gpaths:
        _add_gallery_item(gp)

    # Also include every unique <img> actually inside the HTML story so the photo strip never misses story photos
    if hp and os.path.isfile(hp):
        html_dir = os.path.dirname(hp)
        try:
            raw_html = pathlib.Path(hp).read_text(encoding="utf-8", errors="ignore")
            for m_img in re.finditer(r'<img\b[^>]*\bsrc\s*=\s*(["\'])([^"\']+)\1', raw_html, re.I):
                _add_gallery_item(m_img.group(2), html_dir=html_dir)
        except Exception:
            pass

    out["gallery"] = gallery
    out["gallery_paths"] = [g["path"] for g in gallery]
    return out



STORY_LIBRARY_DIR = _env_dir("STORY_GALLERY_LIBRARY_DIR", os.path.expanduser("~/StoryLibrary"))


def normalize_img_key(src, html_dir=""):
    """Normalize an img src or local path to a comparable absolute path or URL."""
    if not src:
        return ""
    s = src.strip()
    if s.startswith("/local-file/"):
        return os.path.abspath(urllib.parse.unquote(s[len("/local-file"):]))
    if s.startswith("file://"):
        return os.path.abspath(urllib.parse.unquote(s[len("file://"):]))
    if s.startswith(("http://", "https://", "data:")):
        return s
    if html_dir:
        return os.path.abspath(os.path.join(html_dir, urllib.parse.unquote(s)))
    return os.path.abspath(os.path.expanduser(s))


def tenglish_html_file(story):
    """Absolute path of the story's Tenglish (English-script) HTML, or '' if none."""
    tp = expand_path(story.get("tenglish_html_path", "") or "")
    return tp if (tp and os.path.isfile(tp)) else ""


def requested_html_lang(query):
    qs = urllib.parse.parse_qs(query or "")
    val = ((qs.get("lang") or qs.get("variant") or [""])[0] or "").strip().lower()
    return "en" if val in ("en", "english", "tenglish") else "te"


def editable_html_path(story, lang):
    """HTML file that reader edits apply to: the Tenglish file when ?lang=en is active."""
    if lang == "en":
        tp = tenglish_html_file(story)
        if tp:
            return tp
    return story.get("html_path") or ""


def render_editable_html(story, html_path_override=None, lang="te"):
    html_path = expand_path(html_path_override or story.get("html_path", ""))
    if not html_path or not os.path.isfile(html_path):
        return None
    html_dir = os.path.dirname(html_path)
    raw = pathlib.Path(html_path).read_text(encoding="utf-8", errors="ignore")

    def rewrite_img(m):
        tag = m.group(0)
        src_m = re.search(r'\bsrc\s*=\s*(["\'])([^"\']+)\1' , tag, re.I)
        if not src_m:
            return tag
        q, orig_src = src_m.group(1), src_m.group(2)
        if orig_src.startswith(("http://", "https://", "data:", "/local-file/")):
            display_src = orig_src
            norm_path = normalize_img_key(orig_src, html_dir)
        elif orig_src.startswith("file://"):
            abs_p = os.path.abspath(urllib.parse.unquote(orig_src[len("file://"):]))
            display_src = "/local-file" + urllib.parse.quote(abs_p) if os.path.exists(abs_p) else orig_src
            norm_path = abs_p
        else:
            abs_p = os.path.abspath(os.path.join(html_dir, urllib.parse.unquote(orig_src)))
            display_src = "/local-file" + urllib.parse.quote(abs_p) if os.path.exists(abs_p) else orig_src
            norm_path = abs_p
        new_tag = tag[:src_m.start()] + f'src={q}{display_src}{q} data-sg-path="{urllib.parse.quote(norm_path)}"' + tag[src_m.end():]
        return new_tag

    rewritten = re.sub(r"<img\b[^>]*>", rewrite_img, raw, flags=re.I)

    sid_json = json.dumps(story["id"])
    edit_qs_json = json.dumps("?lang=en" if lang == "en" else "")
    inject = f"""
<style id="sg-inline-style">
.sg-img-wrap {{ position: relative; display: block; width: fit-content; max-width: 100%; margin: 16px auto; }}
.sg-img-wrap > img {{ display: block; max-width: 100%; margin: 0 auto; }}
.story-added-photo .sg-img-wrap {{ display: block; position: relative; width: fit-content; max-width: 100%; margin: 0 auto; }}
.story-added-photo.sg-photo-landscape:not(.sg-photo-small) .sg-img-wrap {{ width: 100%; }}
.story-added-photo .sg-img-wrap > img {{ width: auto; max-width: 100%; height: auto; }}
.sg-img-del {{
  position: absolute; top: 10px; right: 10px; z-index: 999;
  padding: 5px 10px; border-radius: 999px; border: 1px solid rgba(255,255,255,0.28);
  background: rgba(20, 20, 24, 0.78); color: #fff; font: 600 12px -apple-system, BlinkMacSystemFont, sans-serif;
  cursor: pointer; opacity: 0; transition: opacity 0.16s ease, background 0.16s ease;
  backdrop-filter: blur(8px); -webkit-backdrop-filter: blur(8px);
}}
.sg-img-wrap:hover .sg-img-del {{ opacity: 1; }}
.sg-img-del:hover {{ background: #ff3b30; }}
.story-added-photo.sg-photo-small .sg-img-del {{
  top: auto; bottom: calc(100% + 6px); right: 0; padding: 4px 8px; font-size: 11px;
}}
.story-gallery-insert {{
  margin: 28px auto; padding-top: 20px; border-top: 1px solid rgba(128,128,128,0.22);
  display: flex; flex-direction: column; align-items: center; gap: 18px;
}}
.story-added-photo {{ margin: 1.5em auto; max-width: 100%; text-align: center; }}
.story-added-photo img {{
  display: block; margin: 0 auto; height: auto; max-width: 100%;
  object-fit: contain; border-radius: 10px;
  box-shadow: 0 10px 28px rgba(0,0,0,0.16);
}}
.story-added-photo.sg-photo-landscape img {{ width: 100%; max-width: 100%; max-height: min(72vh, 820px); }}
.story-added-photo.sg-photo-portrait img {{ width: auto; max-width: min(420px, 100%); max-height: min(78vh, 860px); }}
.story-added-photo.sg-photo-square img {{ width: auto; max-width: min(560px, 100%); max-height: min(72vh, 760px); }}
.story-added-photo.sg-photo-small img {{ width: auto; max-height: none; }}
.story-added-photo.sg-photo-small.sg-photo-landscape img {{ width: auto; max-width: 100%; }}
.sg-block-wrap {{ position: relative; transition: outline 0.15s ease, background 0.15s ease; }}
.sg-block-del {{
  position: absolute; top: 8px; right: 8px; z-index: 998;
  padding: 4px 10px; border-radius: 999px; border: 1px solid rgba(255,255,255,0.22);
  background: rgba(28, 28, 32, 0.72); color: #fff; font: 600 11.5px -apple-system, BlinkMacSystemFont, sans-serif;
  cursor: pointer; opacity: 0; transition: opacity 0.15s ease, background 0.15s ease;
  backdrop-filter: blur(8px); -webkit-backdrop-filter: blur(8px);
}}
.sg-block-wrap:hover > .sg-block-del {{ opacity: 1; }}
.sg-block-del:hover {{ background: #ff3b30; }}
.sg-block-wrap.sg-del-hover {{ outline: 2px dashed rgba(255, 59, 48, 0.7); outline-offset: 4px; border-radius: 8px; }}
.sg-sel-bar {{
  position: fixed; z-index: 10000; display: none;
  padding: 5px 12px; border-radius: 999px; border: 1px solid rgba(255,255,255,0.22);
  background: rgba(20, 20, 24, 0.92); color: #fff; font: 600 12px -apple-system, BlinkMacSystemFont, sans-serif;
  cursor: pointer; box-shadow: 0 8px 24px rgba(0,0,0,0.35);
  backdrop-filter: blur(10px); -webkit-backdrop-filter: blur(10px);
}}
.sg-sel-bar:hover {{ background: #ff3b30; }}
.sg-sel-bar .sg-sel-key {{
  display: inline-block; margin-left: 6px; padding: 0 5px; border-radius: 5px;
  border: 1px solid rgba(255,255,255,0.35); font-size: 11px; font-weight: 500; opacity: 0.8;
}}

.sg-edit-mode .sg-img-del, .sg-edit-mode .sg-block-del, .sg-edit-mode .sg-sel-bar {{ display: none !important; opacity: 0 !important; }}
.sg-edit-mode .sg-block-wrap.sg-del-hover {{ outline: none; }}
.sg-edit-mode [data-sg-edit-block] {{ cursor: text; transition: background 0.12s ease, box-shadow 0.12s ease; border-radius: 4px; }}
.sg-edit-mode [data-sg-edit-block]:hover {{ box-shadow: 0 0 0 1px rgba(0, 113, 227, 0.18); }}
.sg-edit-mode [data-sg-edit-block]:focus {{ outline: none; background: rgba(0, 113, 227, 0.045); box-shadow: 0 0 0 2px rgba(0, 113, 227, 0.32); }}
.sg-edit-mode [data-sg-edit-block]:empty::before {{ content: " "; }}
</style>
<script id="sg-inline-script">
(function() {{
  const STORY_ID = {sid_json};
  const SG_EDIT_QS = {edit_qs_json};
  function enhanceImages() {{
    document.querySelectorAll("img").forEach((img) => {{
      if (img.dataset.sgBound) return;
      img.dataset.sgBound = "1";
      const wrap = document.createElement("span");
      wrap.className = "sg-img-wrap";
      img.parentNode.insertBefore(wrap, img);
      wrap.appendChild(img);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "sg-img-del";
      btn.textContent = "✕ Remove from Story";
      btn.title = "Remove this photo from the story and photo strip";
      btn.addEventListener("click", async (e) => {{
        e.preventDefault();
        e.stopPropagation();
        const sgPath = decodeURIComponent(img.dataset.sgPath || img.getAttribute("src") || "");
        btn.disabled = true;
        btn.textContent = "Removing…";
        try {{
          const res = await fetch("/api/stories/" + encodeURIComponent(STORY_ID) + "/html-images/remove" + SG_EDIT_QS, {{
            method: "POST",
            headers: {{ "Content-Type": "application/json" }},
            body: JSON.stringify({{ path: sgPath }}),
          }});
          const data = await res.json();
          if (res.ok) {{
            const fig = wrap.closest("figure.story-added-photo") || wrap.closest("figure");
            if (fig && fig.querySelectorAll("img").length <= 1) fig.remove();
            else wrap.remove();
            if (window.parent && window.parent !== window) {{
              window.parent.postMessage({{ type: "story-updated", story: data.story, message: "Photo removed from story.", undo_id: data.undo_id || "", removed_path: sgPath }}, "*");
            }}
          }} else {{
            btn.disabled = false;
            btn.textContent = "✕ Remove from Story";
          }}
        }} catch (_) {{
          btn.disabled = false;
          btn.textContent = "✕ Remove from Story";
        }}
      }});
      wrap.appendChild(btn);
    }});
  }}
  function enhanceBlocks() {{
    const selector = "article, blockquote, div.post, div.comment, div.message, div.forum-post, div.reply, section.post, section.comment, section.comments, section.message";
    const blocks = Array.from(document.querySelectorAll(selector));
    blocks.forEach((blk, idx) => {{
      if (blk.dataset.sgBlockBound) return;
      blk.dataset.sgBlockBound = "1";
      blk.classList.add("sg-block-wrap");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "sg-block-del";
      btn.textContent = "✕ Remove Section";
      btn.title = "Remove this post or comment section from the story";
      btn.addEventListener("mouseenter", () => blk.classList.add("sg-del-hover"));
      btn.addEventListener("mouseleave", () => blk.classList.remove("sg-del-hover"));
      btn.addEventListener("click", async (e) => {{
        e.preventDefault();
        e.stopPropagation();
        btn.disabled = true;
        btn.textContent = "Removing…";
        const currentBlocks = Array.from(document.querySelectorAll(selector));
        const liveIdx = currentBlocks.indexOf(blk);
        try {{
          const res = await fetch("/api/stories/" + encodeURIComponent(STORY_ID) + "/html-blocks/remove" + SG_EDIT_QS, {{
            method: "POST",
            headers: {{ "Content-Type": "application/json" }},
            body: JSON.stringify({{ block_id: blk.id || "", block_index: liveIdx }}),
          }});
          const data = await res.json();
          if (res.ok && data.removed) {{
            blk.remove();
            if (window.parent && window.parent !== window) {{
              window.parent.postMessage({{ type: "story-updated", story: data.story, message: "Section removed from story.", text_undo_id: data.undo_id || "", text_kind: "section" }}, "*");
            }}
          }} else {{
            btn.disabled = false;
            btn.textContent = "✕ Remove Section";
          }}
        }} catch (_) {{
          btn.disabled = false;
          btn.textContent = "✕ Remove Section";
        }}
      }});
      blk.appendChild(btn);
    }});
  }}
  function initTextRemover() {{
    const bar = document.createElement("button");
    bar.type = "button";
    bar.className = "sg-sel-bar";
    const BAR_LABEL = '✕ Remove Selected Text <span class="sg-sel-key" aria-hidden="true">⌫</span>';
    bar.innerHTML = BAR_LABEL;
    bar.title = "Remove the highlighted text (Backspace ⌫ or Delete)";
    document.body.appendChild(bar);
    let savedText = "";
    let savedRange = null;
    let removing = false;

    function hideBar() {{ bar.style.display = "none"; }}

    // Prevent clicking the floating button from clearing selection or hiding itself
    bar.addEventListener("mousedown", (e) => {{
      e.preventDefault();
      e.stopPropagation();
    }});
    bar.addEventListener("mouseup", (e) => {{
      e.stopPropagation();
    }});

    document.addEventListener("mouseup", (e) => {{
      if (e.target === bar || bar.contains(e.target)) return;
      if (sgEditMode) {{ hideBar(); return; }}
      setTimeout(() => {{
        const sel = window.getSelection();
        const txt = sel ? sel.toString().trim() : "";
        if (!txt || txt.length < 2 || sel.rangeCount === 0) {{
          hideBar();
          return;
        }}
        savedText = txt;
        savedRange = sel.getRangeAt(0).cloneRange();
        const rect = savedRange.getBoundingClientRect();
        if (!rect || (rect.width === 0 && rect.height === 0)) {{ hideBar(); return; }}
        bar.style.display = "block";
        const top = Math.max(10, rect.top - 40);
        const left = Math.min(window.innerWidth - bar.offsetWidth - 10, Math.max(10, rect.left + rect.width / 2 - bar.offsetWidth / 2));
        bar.style.top = top + "px";
        bar.style.left = left + "px";
      }}, 15);
    }});

    document.addEventListener("mousedown", (e) => {{
      if (e.target !== bar && !bar.contains(e.target)) hideBar();
    }});

    async function removeSavedSelection() {{
      if (!savedText || removing) return;
      removing = true;
      const toRemove = savedText;
      bar.textContent = "Removing…";
      bar.disabled = true;
      try {{
        const res = await fetch("/api/stories/" + encodeURIComponent(STORY_ID) + "/html-text/remove" + SG_EDIT_QS, {{
          method: "POST",
          headers: {{ "Content-Type": "application/json" }},
          body: JSON.stringify({{ text: toRemove }}),
        }});
        const data = await res.json();
        if (res.ok && data.removed) {{
          try {{ if (savedRange) savedRange.deleteContents(); }} catch (_) {{}}
          try {{ window.getSelection().removeAllRanges(); }} catch (_) {{}}
          if (window.parent && window.parent !== window) {{
            window.parent.postMessage({{ type: "story-updated", story: data.story, message: "Selected text removed from story.", text_undo_id: data.undo_id || "", text_kind: "text" }}, "*");
          }}
        }} else if (window.parent && window.parent !== window) {{
          window.parent.postMessage({{ type: "story-toast", message: "Could not match that exact snippet — try selecting a slightly shorter phrase." }}, "*");
        }}
      }} catch (err) {{
        if (window.parent && window.parent !== window) {{
          window.parent.postMessage({{ type: "story-toast", message: "Error removing text: " + err.message }}, "*");
        }}
      }}
      bar.innerHTML = BAR_LABEL;
      bar.disabled = false;
      savedText = "";
      savedRange = null;
      removing = false;
      hideBar();
    }}

    bar.addEventListener("click", (e) => {{
      e.preventDefault();
      e.stopPropagation();
      removeSavedSelection();
    }});

    // Keyboard shortcut: Backspace (⌫) or Delete removes the highlighted text,
    // using exactly the same action as the floating "Remove Selected Text" button.
    function isEditableTarget(el) {{
      if (!el || el.nodeType !== 1) return false;
      const tag = (el.tagName || "").toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select") return true;
      return !!(el.isContentEditable || (el.closest && el.closest("[contenteditable=''], [contenteditable='true'], [contenteditable='plaintext-only']")));
    }}

    function liveSelection() {{
      const sel = window.getSelection();
      if (!sel || sel.rangeCount === 0 || sel.isCollapsed) return null;
      const txt = sel.toString().trim();
      if (!txt || txt.length < 2) return null;
      const range = sel.getRangeAt(0);
      const node = range.commonAncestorContainer;
      const el = node && node.nodeType === 1 ? node : (node && node.parentElement);
      if (!el || !document.body.contains(el) || isEditableTarget(el)) return null;
      return {{ text: txt, range: range.cloneRange() }};
    }}

    function handleRemoveShortcut(e) {{
      if (sgEditMode) return false;
      if (!e || (e.key !== "Backspace" && e.key !== "Delete")) return false;
      if (e.metaKey || e.ctrlKey || e.altKey || e.repeat || e.isComposing) return false;
      if (isEditableTarget(e.target) || isEditableTarget(document.activeElement)) return false;
      if (removing) return false;
      const live = liveSelection();
      if (!live) return false;
      e.preventDefault();
      e.stopPropagation();
      savedText = live.text;
      savedRange = live.range;
      removeSavedSelection();
      return true;
    }}

    document.addEventListener("keydown", handleRemoveShortcut);

    // The parent page forwards Backspace/Delete here when keyboard focus is
    // outside the reader iframe but text is still highlighted inside it.
    window.addEventListener("message", (e) => {{
      if (e.source !== window.parent || !e.data || e.data.type !== "sg-remove-selected-text") return;
      if (sgEditMode) return;
      if (removing) return;
      const live = liveSelection();
      if (!live) return;
      savedText = live.text;
      savedRange = live.range;
      removeSavedSelection();
    }});
  }}

  // ----- Inline Edit mode (toggled from the parent story toolbar) -----
  let sgEditMode = false;
  let sgEditOriginals = [];
  let sgEditBaselines = [];
  const SG_EDIT_TAGS = new Set(["p", "h1", "h2", "h3", "h4", "blockquote", "li"]);
  const SG_EDIT_EXCLUDED = ["meta", "story-the-end", "the-end"];

  function sgIsEditCandidate(el) {{
    if (!el || el.nodeType !== 1) return false;
    if (!SG_EDIT_TAGS.has((el.tagName || "").toLowerCase())) return false;
    for (const c of SG_EDIT_EXCLUDED) if (el.classList.contains(c)) return false;
    if (el.closest("figure, script, style, button, .sg-sel-bar")) return false;
    return true;
  }}
  function sgHasCandidateDescendant(el) {{
    for (const d of el.querySelectorAll("p, h1, h2, h3, h4, blockquote, li")) {{
      if (sgIsEditCandidate(d)) return true;
    }}
    return false;
  }}
  function sgEditableBlocks() {{
    return Array.from(document.body.querySelectorAll("p, h1, h2, h3, h4, blockquote, li"))
      .filter((el) => sgIsEditCandidate(el) && !sgHasCandidateDescendant(el));
  }}
  function sgCleanBlockHtml(el) {{
    const clone = el.cloneNode(true);
    clone.querySelectorAll(".sg-img-del, .sg-block-del, .sg-sel-bar, script#sg-inline-script, style#sg-inline-style").forEach((n) => n.remove());
    clone.querySelectorAll(".sg-img-wrap").forEach((wrap) => {{
      while (wrap.firstChild) wrap.parentNode.insertBefore(wrap.firstChild, wrap);
      wrap.remove();
    }});
    [clone, ...clone.querySelectorAll("*")].forEach((n) => {{
      Array.from(n.attributes).forEach((a) => {{
        const name = a.name.toLowerCase();
        if (name === "contenteditable" || name === "spellcheck" || name.startsWith("data-sg-")) n.removeAttribute(a.name);
      }});
      if (n.classList && n.classList.contains("sg-block-wrap")) {{
        n.classList.remove("sg-block-wrap", "sg-del-hover");
        if (!n.getAttribute("class")) n.removeAttribute("class");
      }}
    }});
    return clone.innerHTML;
  }}
  function sgNotifyParent(msg) {{
    try {{ if (window.parent && window.parent !== window) window.parent.postMessage(msg, "*"); }} catch (_) {{}}
  }}
  function sgEnableEditMode() {{
    if (sgEditMode) return;
    sgEditMode = true;
    document.body.classList.add("sg-edit-mode");
    sgEditOriginals = sgEditableBlocks();
    sgEditBaselines = sgEditOriginals.map((el) => sgCleanBlockHtml(el));
    sgEditOriginals.forEach((el) => {{
      el.setAttribute("data-sg-edit-block", "1");
      el.setAttribute("contenteditable", "true");
      el.setAttribute("spellcheck", "true");
    }});
    const bar = document.querySelector(".sg-sel-bar");
    if (bar) bar.style.display = "none";
  }}
  function sgDisableEditMode() {{
    sgEditMode = false;
    document.body.classList.remove("sg-edit-mode");
    document.querySelectorAll("[contenteditable]").forEach((el) => {{
      el.removeAttribute("contenteditable");
      el.removeAttribute("spellcheck");
    }});
    document.querySelectorAll("[data-sg-edit-block]").forEach((el) => el.removeAttribute("data-sg-edit-block"));
  }}
  function sgCollectEdits() {{
    const current = sgEditableBlocks();
    const blocks = current.map((el) => {{
      const idx = sgEditOriginals.indexOf(el);
      const html = sgCleanBlockHtml(el);
      if (idx < 0) return {{ index: null, tag: (el.tagName || "p").toLowerCase(), html: html }};
      return {{ index: idx, tag: (el.tagName || "p").toLowerCase(), html: html, changed: html !== sgEditBaselines[idx] }};
    }});
    const dirty = blocks.some((b) => b.index === null || b.changed) || blocks.filter((b) => b.index !== null).length !== sgEditOriginals.length;
    return {{ original_count: sgEditOriginals.length, blocks: blocks, dirty: dirty }};
  }}
  function sgIsSaveShortcut(e) {{
    return (e.metaKey || e.ctrlKey) && !e.altKey && (e.key === "s" || e.key === "S");
  }}
  document.addEventListener("input", (e) => {{
    if (!sgEditMode) return;
    sgNotifyParent({{ type: "sg-edit-dirty", dirty: sgCollectEdits().dirty }});
  }}, true);
  document.addEventListener("paste", (e) => {{
    if (!sgEditMode) return;
    const t = e.target;
    const host = t && t.nodeType === 1 ? t : (t && t.parentElement);
    if (!host || !host.closest("[contenteditable='true']")) return;
    e.preventDefault();
    const text = ((e.clipboardData || window.clipboardData) || {{ getData: () => "" }}).getData("text/plain") || "";
    // Insert as plain text; line breaks become <br> inside the same block.
    const lines = text.split(String.fromCharCode(13)).join("").split(String.fromCharCode(10));
    lines.forEach((line, i) => {{
      if (i > 0) document.execCommand("insertLineBreak");
      if (line) document.execCommand("insertText", false, line);
    }});
    sgNotifyParent({{ type: "sg-edit-dirty", dirty: sgCollectEdits().dirty }});
  }}, true);
  document.addEventListener("keydown", (e) => {{
    if (!sgEditMode) return;
    if (sgIsSaveShortcut(e)) {{
      e.preventDefault();
      e.stopPropagation();
      sgNotifyParent({{ type: "sg-edit-save" }});
    }} else if (e.key === "Escape") {{
      e.preventDefault();
      e.stopPropagation();
      sgNotifyParent({{ type: "sg-edit-cancel" }});
    }}
  }}, true);
  window.__sgInlineEdit = {{
    enable: sgEnableEditMode,
    disable: sgDisableEditMode,
    collect: sgCollectEdits,
    isOn: () => sgEditMode,
  }};
  window.addEventListener("message", (e) => {{
    if (e.source !== window.parent || !e.data) return;
    if (e.data.type === "sg-edit-mode") {{
      if (e.data.enabled) sgEnableEditMode();
      else sgDisableEditMode();
    }}
  }});

  function initAll() {{ enhanceImages(); enhanceBlocks(); initTextRemover(); }}
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", initAll);
  else initAll();
}})();
</script>
"""
    if re.search(r"</body>", rewritten, re.I):
        rewritten = re.sub(r"</body>", inject + "</body>", rewritten, count=1, flags=re.I)
    else:
        rewritten += inject
    return rewritten.encode("utf-8")




SERIF_READER_CSS = """
<style id="sg-serif-reader-style">
  /* Free-flowing serif editorial layout */
  html { background: #faf9f6 !important; }
  body {
    background: #faf9f6 !important;
    color: #2c2c2e !important;
    max-width: 720px !important;
    margin: 0 auto !important;
    padding: 40px 36px 64px !important;
    font-family: Georgia, "Iowan Old Style", "Palatino Linotype", "Times New Roman", serif !important;
    font-size: 16.5px !important;
    line-height: 1.84 !important;
  }
  h1 {
    text-align: center !important;
    font-family: Georgia, "Iowan Old Style", "Palatino Linotype", "Times New Roman", serif !important;
    font-size: 28px !important;
    font-weight: 600 !important;
    color: #1d1d1f !important;
    border-bottom: none !important;
    padding-bottom: 0 !important;
    margin: 0 0 6px 0 !important;
    letter-spacing: 0.01em;
  }
  h2.story-subtitle {
    text-align: center !important;
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Helvetica Neue", sans-serif !important;
    font-size: 15px !important;
    font-weight: 500 !important;
    color: #6e6b64 !important;
    margin: 4px 0 14px 0 !important;
  }
  .meta {
    text-align: center !important;
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Helvetica Neue", sans-serif !important;
    font-size: 13px !important;
    color: #7c7a74 !important;
  }
  /* Subtle short decorative rule below the header */
  body > h1:first-of-type::after,
  body > .story-subtitle::after {
    content: none;
  }
  body > h2.story-subtitle::after {
    content: "";
    display: block;
    width: 56px;
    height: 1px;
    margin: 16px auto 30px;
    background: #cfcabe;
  }
  body > h1:first-of-type:not(:has(+ h2.story-subtitle))::after {
    content: "";
    display: block;
    width: 56px;
    height: 1px;
    margin: 16px auto 30px;
    background: #cfcabe;
  }

  /* Flatten boxed post cards into one continuous page */
  .post {
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
    border-radius: 0 !important;
    padding: 0 !important;
    margin: 0 !important;
  }
  .post + .post { margin-top: 8px !important; }

  /* Quiet centered part dividers */
  .post-header {
    display: flex !important;
    align-items: center;
    justify-content: center;
    gap: 14px;
    text-align: center !important;
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Helvetica Neue", sans-serif !important;
    font-size: 12px !important;
    font-weight: 600 !important;
    letter-spacing: 0.16em;
    text-transform: uppercase;
    color: #8c887e !important;
    border-bottom: none !important;
    padding: 0 !important;
    margin: 40px 0 24px 0 !important;
  }
  .post-header::before, .post-header::after {
    content: "";
    flex: 1 1 0;
    max-width: 120px;
    height: 1px;
    background: #ddd8cc;
  }
  .post:first-of-type .post-header { margin-top: 6px !important; }

  /* Prose */
  .post-content p, body p {
    margin: 0 0 18px 0 !important;
  }

  /* English: justified body paragraphs with auto-hyphenation (headings, meta,
     part dividers and the end marker keep their own centering). */
  html:not([lang="te"]) .post-content p,
  html:not([lang="te"]) body > p {
    text-align: justify;
    hyphens: auto;
    -webkit-hyphens: auto;
    text-justify: inter-word;
  }
  /* Telugu stays left-aligned (justification leaves wide gaps between words). */
  html[lang="te"] .post-content p,
  html[lang="te"] body p {
    text-align: left;
    hyphens: manual;
    -webkit-hyphens: manual;
  }

  /* Telugu: keep TeluguSerif, generous leading, dialogue left-rule */
  html[lang="te"] body {
    font-family: "TeluguSerif", "Kohinoor Telugu", "Telugu MN", Georgia, "Times New Roman", serif !important;
    font-size: 17.5px !important;
    line-height: 2.08 !important;
  }
  html[lang="te"] h1 {
    font-family: "TeluguSerif", "Kohinoor Telugu", "Telugu MN", Georgia, serif !important;
  }
  html[lang="te"] .post-content p.d {
    padding-left: 16px !important;
    border-left: 3px solid #d8d3c6 !important;
  }
  html[lang="te"] .post-header { letter-spacing: 0.06em; text-transform: none; font-size: 13px !important; }

  /* Inline photos */
  img {
    display: block !important;
    margin: 26px auto !important;
    max-width: 100% !important;
    height: auto !important;
    border-radius: 12px !important;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.12) !important;
  }
  .sg-img-wrap { margin: 26px auto !important; }
  .sg-img-wrap > img { margin: 0 auto !important; }
  figure { margin: 26px auto !important; text-align: center; }

  /* Disclaimer / footer / end marker */
  .disclaimer {
    background: #f3f1ea !important;
    border: 1px solid #e4e0d5 !important;
    color: #6e6b64 !important;
    border-radius: 10px !important;
    font-size: 13.5px !important;
  }
  .story-the-end {
    text-align: center !important;
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Helvetica Neue", sans-serif !important;
    font-weight: 600 !important;
    letter-spacing: 0.28em !important;
    font-size: 12px !important;
    color: #8c887e !important;
    border-top: 1px solid #ddd8cc !important;
    margin: 48px auto 10px auto !important;
    padding-top: 20px !important;
  }
  .story-the-end + .meta { color: #9a968c !important; font-size: 12px !important; }
</style>
"""


def inject_serif_reader_style(html_bytes):
    """Inject the free-flowing serif stylesheet before </head> for every HTML story (in memory only)."""
    html = html_bytes.decode("utf-8", errors="ignore")
    if 'id="sg-serif-reader-style"' in html:
        return html_bytes
    if re.search(r"</head>", html, re.I):
        html = re.sub(r"</head>", lambda m: SERIF_READER_CSS + m.group(0), html, count=1, flags=re.I)
    else:
        html = SERIF_READER_CSS + html
    return html.encode("utf-8")


VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

def _line_col_to_offset(text, line, col, line_starts):
    return line_starts[line - 1] + col

def _is_removable_block(tag, attrs_dict):
    t = tag.lower()
    cls = set((attrs_dict.get("class") or "").split())
    if t == "article":
        return True
    if t == "blockquote":
        return True
    if t == "div" and ({"post", "comment", "message", "forum-post", "reply"} & cls):
        return True
    if t == "section" and ({"post", "comment", "message", "comments"} & cls):
        return True
    return False

def remove_block_from_html_file(html_path, block_id="", block_index=-1):
    html_path = expand_path(html_path)
    if not html_path or not os.path.isfile(html_path):
        return False
    raw = pathlib.Path(html_path).read_text(encoding="utf-8", errors="ignore")
    line_starts = [0]
    for m in re.finditer(r"\n", raw):
        line_starts.append(m.end())

    class BlockFinder(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=False)
            self.stack = []
            self.blocks = []  # list of (start_off, end_off, id_str)

        def handle_starttag(self, tag, attrs):
            t = tag.lower()
            if t in VOID_TAGS:
                return
            line, col = self.getpos()
            start_off = _line_col_to_offset(raw, line, col, line_starts)
            attrs_d = dict(attrs)
            is_blk = _is_removable_block(t, attrs_d)
            self.stack.append((t, start_off, is_blk, attrs_d.get("id") or ""))

        def handle_endtag(self, tag):
            t = tag.lower()
            for i in range(len(self.stack) - 1, -1, -1):
                st_tag, start_off, is_blk, elem_id = self.stack[i]
                if st_tag == t:
                    line, col = self.getpos()
                    end_tag_start = _line_col_to_offset(raw, line, col, line_starts)
                    end_off = raw.find(">", end_tag_start)
                    if end_off == -1:
                        end_off = len(raw)
                    else:
                        end_off += 1
                    if is_blk:
                        self.blocks.append((start_off, end_off, elem_id))
                    del self.stack[i:]
                    break

    finder = BlockFinder()
    finder.feed(raw)
    # Sort blocks in document order (by start offset)
    finder.blocks.sort(key=lambda x: x[0])

    target_span = None
    if block_id:
        for s_off, e_off, eid in finder.blocks:
            if eid == block_id:
                target_span = (s_off, e_off)
                break
    if target_span is None and isinstance(block_index, int) and 0 <= block_index < len(finder.blocks):
        s_off, e_off, _ = finder.blocks[block_index]
        target_span = (s_off, e_off)

    if not target_span:
        return False
    s_off, e_off = target_span
    updated = raw[:s_off] + raw[e_off:]
    pathlib.Path(html_path).write_text(updated, encoding="utf-8")
    return True



def redistribute_images_in_html_file(html_path):
    html_path = expand_path(html_path)
    if not html_path or not os.path.isfile(html_path):
        return 0
    html_dir = os.path.dirname(html_path)
    raw = pathlib.Path(html_path).read_text(encoding="utf-8", errors="ignore")

    # 1. Collect all unique images in order of appearance
    seen = set()
    photo_paths = []
    for m in re.finditer(r'<img\b[^>]*\bsrc\s*=\s*(["\'])([^"\']+)\1[^>]*>', raw, flags=re.I):
        src = m.group(2).strip()
        if not src:
            continue
        norm = normalize_img_key(src, html_dir)
        key = norm.lower()
        if key in seen:
            continue
        seen.add(key)
        photo_paths.append(norm if (norm and not norm.startswith(("http://", "https://")) and os.path.isfile(norm)) else src)

    if not photo_paths:
        return 0

    # 2. Strip existing single-image <figure> wrappers and standalone <img> tags
    def strip_single_img_figure(m):
        block = m.group(0)
        imgs = re.findall(r'<img\b', block, flags=re.I)
        if len(imgs) >= 1 and not re.sub(r'<[^>]+>', '', block).strip():
            return ""
        return block

    cleaned = re.sub(r'<figure\b[^>]*>.*?</figure>', strip_single_img_figure, raw, flags=re.I | re.S)
    cleaned = re.sub(r'<img\b[^>]*>', '', cleaned, flags=re.I)
    # Remove empty paragraphs/breaks left behind by stripped images
    cleaned = re.sub(r'<p\b[^>]*>(?:\s|&nbsp;|<br\s*/?>)*</p>', '', cleaned, flags=re.I)

    # 3. Re-insert evenly across .post-content paragraph slots with size-aware layout
    figures = []
    for p in photo_paths:
        src = _photo_src_for_html(p, html_dir)
        dims = None if p.startswith(("http://", "https://")) else read_image_dimensions(p)
        width = dims[0] if dims else None
        height = dims[1] if dims else None
        figures.append(photo_figure_html(src, width, height))

    slots = find_story_insertion_slots(cleaned)
    slot_indexes = choose_spread_slot_indexes(len(figures), len(slots))
    grouped = {}
    for fig, slot_idx in zip(figures, slot_indexes):
        grouped.setdefault(slot_idx, []).append(fig)

    updated = cleaned
    for slot_idx in sorted(grouped.keys(), reverse=True):
        offset = slots[min(slot_idx, len(slots) - 1)]
        snippet = "\n" + "\n".join(grouped[slot_idx]) + "\n"
        updated = updated[:offset] + snippet + updated[offset:]

    updated = ensure_story_photo_styles(updated)
    pathlib.Path(html_path).write_text(updated, encoding="utf-8")
    return len(figures)


def remove_image_from_html_file(html_path, target_path):
    html_path = expand_path(html_path)
    if not html_path or not os.path.isfile(html_path):
        return False
    html_dir = os.path.dirname(html_path)
    target_norm = normalize_img_key(target_path, html_dir)
    target_base = os.path.basename(target_norm) if target_norm and not target_norm.startswith(("http://", "https://")) else ""
    raw = pathlib.Path(html_path).read_text(encoding="utf-8", errors="ignore")
    removed = False

    def matches_src(src_val):
        cand_norm = normalize_img_key(src_val, html_dir)
        if cand_norm == target_norm or src_val.strip() == target_path.strip():
            return True
        if target_base and not cand_norm.startswith(("http://", "https://")) and os.path.basename(cand_norm) == target_base:
            return True
        return False

    # First try removing wrapping <figure ...>...<img ...>...</figure> if it contains a single matching img
    def repl_figure(m):
        nonlocal removed
        block = m.group(0)
        imgs = re.findall(r'<img\b[^>]*\bsrc\s*=\s*(["\'])([^"\']+)\1[^>]*>' , block, flags=re.I)
        if len(imgs) == 1 and matches_src(imgs[0][1]):
            removed = True
            return ""
        return block

    updated = re.sub(r"<figure\b[^>]*>.*?</figure>", repl_figure, raw, flags=re.I | re.S)

    # Next remove any standalone matching <img ...> tags
    def repl_img(m):
        nonlocal removed
        tag = m.group(0)
        src_m = re.search(r'\bsrc\s*=\s*(["\'])([^"\']+)\1' , tag, flags=re.I)
        if src_m and matches_src(src_m.group(2)):
            removed = True
            return ""
        return tag

    updated = re.sub(r"<img\b[^>]*>", repl_img, updated, flags=re.I)

    if removed:
        pathlib.Path(html_path).write_text(updated, encoding="utf-8")
    return removed


def copy_photo_to_story_library(photo_path, story):
    """If photo_path is a local file outside ~/StoryLibrary, copy it into the actress's gallery folder when possible."""
    if not photo_path or photo_path.startswith(("http://", "https://")):
        return photo_path
    abs_p = expand_path(photo_path)
    if not os.path.isfile(abs_p):
        return abs_p
    if abs_p.startswith(os.path.abspath(STORY_LIBRARY_DIR)):
        return abs_p
    actress = (story.get("actress") or "").strip()
    if actress:
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", actress).strip("_")
        dest_dir = os.path.join(STORY_LIBRARY_DIR, "Actresses", safe_name, "gallery")
        os.makedirs(dest_dir, exist_ok=True)
        base_name = os.path.basename(abs_p)
        dest = os.path.join(dest_dir, base_name)
        if os.path.exists(dest) and os.path.getsize(dest) != os.path.getsize(abs_p):
            stem, ext = os.path.splitext(base_name)
            dest = os.path.join(dest_dir, f"{stem}_{uuid.uuid4().hex[:6]}{ext}")
        if not os.path.exists(dest):
            shutil.copy2(abs_p, dest)
        return dest
    return abs_p


STORY_PHOTO_STYLE_ID = "sg-added-photo-style"
STORY_PHOTO_CSS = """
.story-added-photo { margin: 1.5em auto; max-width: 100%; text-align: center; }
.story-added-photo img {
  display: block; margin: 0 auto; height: auto; max-width: 100%;
  object-fit: contain; border-radius: 10px;
  box-shadow: 0 10px 28px rgba(0,0,0,0.16);
}
.story-added-photo.sg-photo-landscape img { width: 100%; max-width: 100%; max-height: min(72vh, 820px); }
.story-added-photo.sg-photo-portrait img { width: auto; max-width: min(420px, 100%); max-height: min(78vh, 860px); }
.story-added-photo.sg-photo-square img { width: auto; max-width: min(560px, 100%); max-height: min(72vh, 760px); }
.story-added-photo.sg-photo-small img { width: auto; max-height: none; }
.story-added-photo.sg-photo-small.sg-photo-landscape img { width: auto; max-width: 100%; }
""".strip()

_BLOCK_TAGS = {
    "p", "div", "section", "article", "blockquote", "figure", "pre",
    "ul", "ol", "table", "h1", "h2", "h3", "h4", "h5", "h6", "hr",
    "header", "footer", "main", "aside", "nav",
}
_POST_CLASSES = {"post", "turn", "comment", "message", "forum-post", "reply"}
_HEADER_CLASSES = {"header", "title", "story-title", "byline", "subtitle", "story-header"}
_FOOTER_CLASSES = {"meta", "footer", "source", "the-end", "story-gallery-insert"}
_WRAPPER_TAGS = {"article", "main", "div", "section"}
_THE_END_RE = re.compile(r"(?:THE[\s\-–—_]*END|END OF (?:THE )?STORY)", re.I)
_SOURCE_LINE_RE = re.compile(r"^\s*(?:Source|Sources)\s*:", re.I)
_JPEG_SOF_MARKERS = {
    0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
}


def _html_attr(value):
    return html_mod.escape(str(value or ""), quote=True)


def _read_file_prefix(path, nbytes=65536):
    try:
        with open(path, "rb") as f:
            return f.read(nbytes)
    except OSError:
        return b""


def _png_dimensions(data):
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    if data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    if width > 0 and height > 0:
        return int(width), int(height)
    return None


def _gif_dimensions(data):
    if len(data) < 10 or data[:6] not in (b"GIF87a", b"GIF89a"):
        return None
    width, height = struct.unpack("<HH", data[6:10])
    if width > 0 and height > 0:
        return int(width), int(height)
    return None


def _jpeg_dimensions(data):
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    i = 2
    n = len(data)
    while i + 3 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            break
        marker = data[i]
        i += 1
        if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7) or marker == 0x01:
            continue
        if i + 1 >= n:
            break
        seglen = struct.unpack(">H", data[i:i + 2])[0]
        if seglen < 2:
            break
        if marker in _JPEG_SOF_MARKERS and i + 6 < n:
            height, width = struct.unpack(">HH", data[i + 3:i + 7])
            if width > 0 and height > 0:
                return int(width), int(height)
            return None
        i += seglen
    return None


def _webp_dimensions(data):
    if len(data) < 16 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    offset = 12
    n = len(data)
    while offset + 8 <= n:
        tag = data[offset:offset + 4]
        size = struct.unpack("<I", data[offset + 4:offset + 8])[0]
        payload = offset + 8
        if tag == b"VP8X" and payload + 10 <= n:
            width = 1 + int.from_bytes(data[payload + 4:payload + 7], "little")
            height = 1 + int.from_bytes(data[payload + 7:payload + 10], "little")
            if width > 0 and height > 0:
                return width, height
        elif tag == b"VP8L" and payload + 5 <= n and data[payload] == 0x2F:
            bits = int.from_bytes(data[payload + 1:payload + 5], "little")
            width = (bits & 0x3FFF) + 1
            height = ((bits >> 14) & 0x3FFF) + 1
            if width > 0 and height > 0:
                return width, height
        elif tag == b"VP8 " and payload + 10 <= n:
            if data[payload + 3:payload + 6] == b"\x9d\x01\x2a":
                width = struct.unpack("<H", data[payload + 6:payload + 8])[0] & 0x3FFF
                height = struct.unpack("<H", data[payload + 8:payload + 10])[0] & 0x3FFF
                if width > 0 and height > 0:
                    return int(width), int(height)
        offset = payload + size + (size & 1)
    return None


def _sips_dimensions(path):
    try:
        res = subprocess.run(
            ["sips", "-g", "pixelWidth", "-g", "pixelHeight", path],
            capture_output=True,
            text=True,
            timeout=8,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None
    if res.returncode != 0:
        return None
    width = height = None
    for line in (res.stdout or "").splitlines():
        if "pixelWidth:" in line:
            try:
                width = int(line.split(":")[-1].strip())
            except ValueError:
                width = None
        elif "pixelHeight:" in line:
            try:
                height = int(line.split(":")[-1].strip())
            except ValueError:
                height = None
    if width and height and width > 0 and height > 0:
        return width, height
    return None


def read_image_dimensions(path):
    """Return (width, height) using stdlib header parsing, with a macOS sips fallback."""
    if not path or path.startswith(("http://", "https://", "data:")):
        return None
    abs_p = expand_path(path)
    if not abs_p or not os.path.isfile(abs_p):
        return None
    data = _read_file_prefix(abs_p)
    for parser in (_png_dimensions, _gif_dimensions, _jpeg_dimensions, _webp_dimensions):
        dims = parser(data)
        if dims:
            return dims
    return _sips_dimensions(abs_p)


def classify_photo_layout(width, height):
    """Classify a photo as landscape/portrait/square and whether it is small."""
    if not width or not height:
        return "unknown", False
    small = max(width, height) <= 420 or (width <= 520 and height <= 360)
    ratio = width / float(height)
    if ratio >= 1.15:
        kind = "landscape"
    elif ratio <= 0.87:
        kind = "portrait"
    else:
        kind = "square"
    return kind, small


def photo_img_style(kind, small, width, height):
    styles = [
        "display:block",
        "margin:0 auto",
        "height:auto",
        "object-fit:contain",
        "border-radius:10px",
        "box-shadow:0 10px 28px rgba(0,0,0,0.16)",
    ]
    if small and width:
        styles.append("width:auto")
        styles.append(f"max-width:min(100%, {int(width)}px)")
        if height:
            styles.append(f"max-height:{int(height)}px")
    elif kind == "portrait":
        styles.extend([
            "width:auto",
            "max-width:min(420px, 100%)",
            "max-height:min(78vh, 860px)",
        ])
    elif kind == "square":
        styles.extend([
            "width:auto",
            "max-width:min(560px, 100%)",
            "max-height:min(72vh, 760px)",
        ])
    elif kind == "landscape":
        styles.extend([
            "width:100%",
            "max-width:100%",
            "max-height:min(72vh, 820px)",
        ])
    else:
        styles.extend(["width:auto", "max-width:100%", "max-height:min(78vh, 860px)"])
    return "; ".join(styles)


def photo_figure_html(src, width=None, height=None):
    kind, small = classify_photo_layout(width, height)
    classes = ["story-added-photo"]
    if kind != "unknown":
        classes.append(f"sg-photo-{kind}")
    if small:
        classes.append("sg-photo-small")
    attrs = [f'src="{_html_attr(src)}"', 'loading="lazy"']
    attrs.append(f'style="{_html_attr(photo_img_style(kind, small, width, height))}"')
    return (
        f'<figure class="{" ".join(classes)}">'
        f'<img {" ".join(attrs)} />'
        f"</figure>"
    )


def _photo_src_for_html(photo_path, html_dir):
    if photo_path.startswith(("http://", "https://")):
        return photo_path
    abs_p = expand_path(photo_path)
    try:
        rel = os.path.relpath(abs_p, html_dir)
        if not rel.startswith("../../../../"):
            return rel.replace(os.sep, "/")
    except ValueError:
        pass
    return "file://" + urllib.parse.quote(abs_p)


def ensure_story_photo_styles(raw):
    if f'id="{STORY_PHOTO_STYLE_ID}"' in raw:
        return raw
    block = f'<style id="{STORY_PHOTO_STYLE_ID}">\n{STORY_PHOTO_CSS}\n</style>\n'
    if re.search(r"</head>", raw, re.I):
        return re.sub(r"</head>", block + "</head>", raw, count=1, flags=re.I)
    if re.search(r"<body\b", raw, re.I):
        return re.sub(r"<body\b", block + "<body", raw, count=1, flags=re.I)
    return block + raw


class _StoryElem:
    __slots__ = ("tag", "classes", "start", "end", "parent", "children", "text_parts")

    def __init__(self, tag, classes, start, parent):
        self.tag = tag
        self.classes = classes
        self.start = start
        self.end = start
        self.parent = parent
        self.children = []
        self.text_parts = []

    @property
    def text(self):
        bits = list(self.text_parts)
        for child in self.children:
            bits.append(child.text)
        return re.sub(r"\s+", " ", "".join(bits)).strip()


def _parse_story_tree(raw):
    line_starts = [0]
    for m in re.finditer(r"\n", raw):
        line_starts.append(m.end())

    root = _StoryElem("#document", set(), 0, None)
    root.end = len(raw)

    class TreeParser(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=False)
            self.stack = [root]

        def _off(self):
            line, col = self.getpos()
            return _line_col_to_offset(raw, line, col, line_starts)

        def handle_starttag(self, tag, attrs):
            t = tag.lower()
            start = self._off()
            parent = self.stack[-1]
            classes = set()
            for k, v in attrs:
                if k.lower() == "class" and v:
                    classes = set(v.split())
                    break
            elem = _StoryElem(t, classes, start, parent)
            parent.children.append(elem)
            if t in VOID_TAGS:
                gt = raw.find(">", start)
                elem.end = (gt + 1) if gt != -1 else start
                return
            self.stack.append(elem)

        def handle_startendtag(self, tag, attrs):
            self.handle_starttag(tag, attrs)
            t = tag.lower()
            if t not in VOID_TAGS and self.stack[-1].tag == t:
                elem = self.stack.pop()
                gt = raw.find(">", elem.start)
                elem.end = (gt + 1) if gt != -1 else elem.start

        def handle_endtag(self, tag):
            t = tag.lower()
            for i in range(len(self.stack) - 1, 0, -1):
                if self.stack[i].tag == t:
                    elem = self.stack[i]
                    end_tag_start = self._off()
                    gt = raw.find(">", end_tag_start)
                    elem.end = (gt + 1) if gt != -1 else len(raw)
                    del self.stack[i:]
                    return

        def handle_data(self, data):
            if data:
                self.stack[-1].text_parts.append(data)

        def handle_entityref(self, name):
            self.stack[-1].text_parts.append(f"&{name};")

        def handle_charref(self, name):
            self.stack[-1].text_parts.append(f"&#{name};")

    parser = TreeParser()
    try:
        parser.feed(raw)
        parser.close()
    except Exception:
        pass
    for leftover in parser.stack[1:]:
        if leftover.end <= leftover.start:
            leftover.end = len(raw)
    return root


def _find_body_elem(root):
    stack = [root]
    while stack:
        node = stack.pop()
        if node.tag == "body":
            return node
        stack.extend(reversed(node.children))
    return root


def _is_post_like(elem):
    return bool(_POST_CLASSES & elem.classes) or elem.tag == "article"


def _is_header_elem(elem, at_start=False):
    if elem.tag in {"header", "h1"}:
        return True
    if _HEADER_CLASSES & elem.classes:
        return True
    if at_start and elem.tag in {"h2", "h3"}:
        return True
    if at_start and elem.tag == "p" and ({"byline", "subtitle", "meta", "date"} & elem.classes):
        return True
    return False


def _is_footer_elem(elem):
    if elem.tag == "footer":
        return True
    if _FOOTER_CLASSES & elem.classes:
        return True
    text = elem.text
    if text and _SOURCE_LINE_RE.match(text):
        return True
    if text and _THE_END_RE.search(text) and len(text) <= 80:
        return True
    return False


def _direct_block_children(elem):
    return [c for c in elem.children if c.tag in _BLOCK_TAGS]


def _unwrap_content_root(elem):
    current = elem
    for _ in range(4):
        kids = _direct_block_children(current)
        if len(kids) != 1:
            break
        only = kids[0]
        if only.tag not in _WRAPPER_TAGS:
            break
        if _is_post_like(only) or _is_header_elem(only) or _is_footer_elem(only):
            break
        current = only
    return current


def _collect_post_like_units(elem, body_start, body_end):
    found = []

    def walk(node):
        for child in node.children:
            if child.start < body_start or child.end > body_end:
                if child.children:
                    walk(child)
                continue
            if _is_post_like(child) and child.end > child.start:
                found.append(child)
                continue
            walk(child)

    walk(elem)
    found.sort(key=lambda e: e.start)
    # Keep outermost post-like blocks only.
    outermost = []
    for item in found:
        if outermost and item.start >= outermost[-1].start and item.end <= outermost[-1].end:
            continue
        outermost.append(item)
    return outermost


def _body_region_children(content_root):
    kids = _direct_block_children(content_root)
    if not kids:
        return [], content_root.start, content_root.end

    header_end_idx = 0
    saw_title = False
    while header_end_idx < len(kids):
        kid = kids[header_end_idx]
        at_start = header_end_idx == 0 or saw_title
        if _is_header_elem(kid, at_start=at_start and not saw_title):
            saw_title = True
            header_end_idx += 1
            continue
        if saw_title and kid.tag in {"h2", "p"} and (
            {"byline", "subtitle", "meta", "date"} & kid.classes or kid.tag == "h2"
        ):
            header_end_idx += 1
            continue
        break

    footer_start_idx = len(kids)
    while footer_start_idx > header_end_idx:
        kid = kids[footer_start_idx - 1]
        if _is_footer_elem(kid):
            footer_start_idx -= 1
            continue
        break

    body_kids = kids[header_end_idx:footer_start_idx]
    region_start = kids[header_end_idx].start if header_end_idx < len(kids) else (
        kids[header_end_idx - 1].end if header_end_idx else content_root.start
    )
    if footer_start_idx < len(kids):
        region_end = kids[footer_start_idx].start
    elif body_kids:
        region_end = body_kids[-1].end
    else:
        region_end = content_root.end
    return body_kids, region_start, region_end


def find_story_insertion_slots(raw):
    """Return sorted insertion offsets INSIDE story posts/paragraphs (never between post cards)."""
    root = _parse_story_tree(raw)
    body = _find_body_elem(root)
    content_root = _unwrap_content_root(body)
    body_kids, region_start, region_end = _body_region_children(content_root)

    def _is_post_header(el):
        cls = el.classes
        if cls & {"post-header", "turn-header", "msg-header", "author", "post-meta", "meta"}:
            return True
        if el.tag in ("h1", "h2", "h3", "h4", "header"):
            return True
        return False

    def _find_inner_content_container(post_el):
        # Prefer explicit .post-content / .turn-body / .message-body child when present
        for ch in post_el.children:
            cls = ch.classes
            if cls & {"post-content", "turn-content", "turn-body", "post-body", "message-body", "content", "entry-content"}:
                return ch
        return post_el

    def _inner_slots_of_container(container):
        inner = []
        # Collect end offsets of paragraphs and block children inside the post content
        for ch in container.children:
            if _is_post_header(ch) or _is_footer_elem(ch) or _is_header_elem(ch):
                continue
            if ch.tag in ("p", "blockquote", "figure", "ul", "ol", "pre", "div", "section"):
                if ch.end > ch.start:
                    inner.append(ch.end)
        if inner:
            return inner
        # If the container has plain text separated by <br><br> instead of <p> tags, use those breaks
        seg = raw[container.start:container.end]
        br_hits = [container.start + m.end() for m in re.finditer(r'(?:<br\s*/?>\s*){2,}', seg, re.I)]
        if br_hits:
            return br_hits
        # Otherwise insert just before the closing tag of the container (still INSIDE the post)
        close_m = re.search(rf"</{re.escape(container.tag)}\s*>$", seg, re.I)
        if close_m:
            return [container.start + close_m.start()]
        return []

    slots = []
    post_units = _collect_post_like_units(content_root, region_start, region_end)
    if post_units:
        for post_el in post_units:
            container = _find_inner_content_container(post_el)
            slots.extend(_inner_slots_of_container(container))
    else:
        # Non-post-card HTML: collect paragraph/block slots inside the main reading region
        for kid in body_kids:
            if _is_footer_elem(kid) or _is_header_elem(kid):
                continue
            if kid.end > kid.start and region_start <= kid.end <= region_end + 1:
                slots.append(kid.end)

    if not slots:
        fallback = region_end if region_end > region_start else (
            body.end if body.tag == "body" else len(raw)
        )
        close_body = re.search(r"</body>", raw, re.I)
        if close_body and fallback >= close_body.start():
            fallback = close_body.start()
        slots = [fallback]

    # Unique, sorted order
    uniq = []
    for off in sorted(slots):
        if not uniq or uniq[-1] != off:
            uniq.append(off)
    return uniq


def choose_spread_slot_indexes(photo_count, slot_count):
    """Pick evenly spaced slot indexes for photo_count photos across slot_count slots."""
    if photo_count <= 0:
        return []
    if slot_count <= 0:
        return [0] * photo_count
    if photo_count == 1:
        return [max(0, (slot_count - 1) // 2)]
    indexes = []
    for i in range(photo_count):
        if photo_count <= slot_count:
            idx = int((i + 1) * slot_count / (photo_count + 1))
            idx = min(slot_count - 1, max(0, idx))
        else:
            idx = min(slot_count - 1, (i * slot_count) // photo_count)
        indexes.append(idx)
    return indexes


def add_images_to_html_file(html_path, photo_paths):
    html_path = expand_path(html_path)
    if not html_path or not os.path.isfile(html_path) or not photo_paths:
        return 0
    html_dir = os.path.dirname(html_path)
    raw = pathlib.Path(html_path).read_text(encoding="utf-8", errors="ignore")

    figures = []
    for p in photo_paths:
        src = _photo_src_for_html(p, html_dir)
        dims = None if p.startswith(("http://", "https://")) else read_image_dimensions(p)
        width = dims[0] if dims else None
        height = dims[1] if dims else None
        figures.append(photo_figure_html(src, width, height))

    slots = find_story_insertion_slots(raw)
    slot_indexes = choose_spread_slot_indexes(len(figures), len(slots))
    grouped = {}
    for fig, slot_idx in zip(figures, slot_indexes):
        grouped.setdefault(slot_idx, []).append(fig)

    updated = raw
    for slot_idx in sorted(grouped.keys(), reverse=True):
        offset = slots[min(slot_idx, len(slots) - 1)]
        snippet = "\n" + "\n".join(grouped[slot_idx]) + "\n"
        updated = updated[:offset] + snippet + updated[offset:]

    updated = ensure_story_photo_styles(updated)
    pathlib.Path(html_path).write_text(updated, encoding="utf-8")
    return len(figures)



AP_CACHE_DIR = "/tmp/story-gallery-ap-cache"


def list_apple_photos_albums():
    script = 'tell application "Photos" to get name of every album'
    res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=15)
    if res.returncode != 0:
        return []
    raw = res.stdout.strip()
    if not raw:
        return []
    names = [n.strip() for n in raw.split(",") if n.strip()]
    return sorted(set(names), key=lambda x: x.lower())


AP_PAGE_SIZE = 24
AP_MAX_PAGE_SIZE = 200
AP_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")
_AP_LOCKS = {}
_AP_LOCKS_GUARD = threading.Lock()


def _ap_album_lock(safe_slug):
    with _AP_LOCKS_GUARD:
        lock = _AP_LOCKS.get(safe_slug)
        if lock is None:
            lock = threading.Lock()
            _AP_LOCKS[safe_slug] = lock
        return lock


def _ap_list_images(folder):
    if not os.path.isdir(folder):
        return []
    names = [f for f in os.listdir(folder) if f.lower().endswith(AP_IMAGE_EXTS)]

    def sort_key(fn):
        m = re.match(r"^(\d{4})_", fn)
        return (0, int(m.group(1)), fn) if m else (1, 0, fn)

    names.sort(key=sort_key)
    return [os.path.join(folder, f) for f in names]


def _ap_convert_heic(folder):
    """Convert HEIC exports to JPG (keeping any NNNN_ album-order prefix)."""
    for fn in list(os.listdir(folder)):
        if fn.lower().endswith(".heic"):
            src_p = os.path.join(folder, fn)
            dst_p = os.path.join(folder, os.path.splitext(fn)[0] + ".jpg")
            try:
                subprocess.run(["sips", "-s", "format", "jpeg", src_p, "--out", dst_p], capture_output=True, timeout=30)
            except Exception:
                pass
            if os.path.isfile(dst_p):
                try:
                    os.remove(src_p)
                except OSError:
                    pass


AP_VIDEO_EXTS = (".mp4", ".mov", ".m4v", ".avi", ".3gp")


def _ap_read_meta(album_dir):
    try:
        data = json.loads(pathlib.Path(os.path.join(album_dir, ".meta.json")).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _ap_read_meta_total(album_dir):
    total = _ap_read_meta(album_dir).get("total")
    try:
        return int(total) if total is not None else None
    except (TypeError, ValueError):
        return None


def _ap_write_meta(album_dir, **fields):
    data = _ap_read_meta(album_dir)
    data.update(fields)
    data["updated"] = time.time()
    try:
        tmp = os.path.join(album_dir, ".meta.json.tmp")
        pathlib.Path(tmp).write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, os.path.join(album_dir, ".meta.json"))
    except Exception:
        pass


def _ap_write_meta_total(album_dir, total):
    _ap_write_meta(album_dir, total=int(total))


def _ap_photo_total(album_name, album_dir, media_total=None):
    """Number of non-video items in the album (cached in .meta.json).

    Used for the "Showing X of Y photos" status and has_more, so videos in an
    album don't make the count look short. Falls back to the media count.
    """
    cached = _ap_read_meta(album_dir).get("photo_total")
    if cached is not None:
        try:
            return int(cached)
        except (TypeError, ValueError):
            pass
    esc_album = album_name.replace("\\", "\\\\").replace('"', '\\"')
    script = f'tell application "Photos" to get filename of media items of album "{esc_album}"'
    try:
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=60)
    except Exception:
        return media_total
    if res.returncode != 0:
        return media_total
    raw = res.stdout.strip()
    names = [n.strip() for n in raw.split(",") if n.strip()] if raw else []
    if not names:
        return media_total if media_total is not None else 0
    count = sum(1 for n in names if not n.lower().endswith(AP_VIDEO_EXTS))
    _ap_write_meta(album_dir, photo_total=count)
    return count


def _ap_clear_album_cache(album_dir):
    if os.path.isdir(album_dir):
        shutil.rmtree(album_dir, ignore_errors=True)
    os.makedirs(album_dir, exist_ok=True)


def _ap_legacy_full_cache(album_dir):
    """Older versions exported the whole album flat into the album dir."""
    marker = os.path.join(album_dir, ".complete_all")
    if not os.path.isfile(marker):
        return None
    files = _ap_list_images(album_dir)
    return files or None


def _ap_export_slice(album_name, page_dir, offset, limit):
    """Export album items (offset+1) thru min(total, offset+limit) via AppleScript.

    limit <= 0 means "through the end of the album". Each exported file is
    prefixed with its 1-based album position (NNNN_) so the page keeps album
    order. Returns (ok, total_or_None).
    """
    esc_album = album_name.replace("\\", "\\\\").replace('"', '\\"')
    esc_dir = page_dir.replace("\\", "\\\\").replace('"', '\\"')
    start_idx = offset + 1
    if limit and limit > 0:
        end_expr = f"offsetBase + {int(limit)}"
    else:
        end_expr = "totalCount"
    script = f"""
    tell application "Photos"
        set targetAlbum to first album whose name is "{esc_album}"
        set allItems to media items of targetAlbum
        set totalCount to count of allItems
        set offsetBase to {int(offset)}
        set startIdx to {int(start_idx)}
        set endIdx to {end_expr}
        if endIdx > totalCount then set endIdx to totalCount
    end tell
    set outDir to POSIX file "{esc_dir}"
    if startIdx <= endIdx and startIdx <= totalCount then
        repeat with i from startIdx to endIdx
            tell application "Photos"
                set itm to item i of allItems
                set fn to filename of itm
            end tell
            set idxText to text -4 thru -1 of ("0000" & i)
            set isVideo to false
            ignoring case
                repeat with vext in {{".mp4", ".mov", ".m4v", ".avi", ".3gp"}}
                    if fn ends with (vext as text) then set isVideo to true
                end repeat
            end ignoring
            if not isVideo then
            try
                tell application "Photos" to export {{itm}} to outDir with using originals
                do shell script "cd " & quoted form of "{esc_dir}" & " && if [ -f " & quoted form of fn & " ]; then mv -f " & quoted form of fn & " " & quoted form of (idxText & "_" & fn) & "; fi"
            end try
            end if
        end repeat
    end if
    return totalCount
    """
    try:
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=300)
    except Exception:
        return False, None
    if res.returncode != 0:
        return False, None
    try:
        return True, int(res.stdout.strip())
    except ValueError:
        return True, None


def get_apple_photos_album_page(album_name, offset=0, limit=AP_PAGE_SIZE, force_refresh=False):
    """Return one page of an album: dict with photos, offset, limit, total, has_more, next_offset."""
    offset = max(0, int(offset or 0))
    limit = int(limit or 0)
    if limit < 0:
        limit = AP_PAGE_SIZE
    if limit > AP_MAX_PAGE_SIZE:
        limit = AP_MAX_PAGE_SIZE

    def payload(photos, total, media_total=None):
        """total = photo count shown to the user; media_total = album item count,
        which drives next_offset/has_more because offsets are album positions."""
        if total is None:
            total = offset + len(photos)
        else:
            total = max(int(total), 0)
        span_total = media_total if media_total is not None else _ap_read_meta_total(album_dir) if album_name else None
        if span_total is None:
            span_total = total
        span_total = max(int(span_total), 0)
        if limit > 0:
            next_offset = min(span_total, offset + limit)
        else:
            next_offset = span_total
        has_more = next_offset < span_total
        return {
            "album": album_name,
            "photos": photos,
            "items": photos,  # backward compatible key
            "offset": offset,
            "limit": limit,
            "total": total,
            "next_offset": next_offset,
            "has_more": has_more,
        }

    if not album_name:
        return payload([], 0)

    safe_slug = re.sub(r"[^A-Za-z0-9._-]+", "_", album_name).strip("_") or "album"
    album_dir = os.path.join(AP_CACHE_DIR, safe_slug)
    page_dir = os.path.join(album_dir, f"page_{offset}_{limit if limit > 0 else 'all'}")
    done_marker = os.path.join(page_dir, ".done")

    def to_items(paths):
        return [{"path": p, "url": file_to_url(p), "name": os.path.basename(p)} for p in paths]

    with _ap_album_lock(safe_slug):
        if force_refresh:
            _ap_clear_album_cache(album_dir)
        os.makedirs(album_dir, exist_ok=True)

        # 1) Page already exported -> serve straight from disk (no AppleScript).
        if os.path.isfile(done_marker):
            total = _ap_read_meta(album_dir).get("photo_total")
            if total is None:
                total = _ap_read_meta_total(album_dir)
            return payload(to_items(_ap_list_images(page_dir)), total)

        # 2) Legacy full-album cache from older versions -> slice it, no AppleScript.
        legacy = None if force_refresh else _ap_legacy_full_cache(album_dir)
        if legacy is not None:
            total = len(legacy)
            sliced = legacy[offset:] if limit <= 0 else legacy[offset: offset + limit]
            return payload(to_items(sliced), total)

        # 3) Export just this slice.
        if os.path.isdir(page_dir):
            shutil.rmtree(page_dir, ignore_errors=True)
        os.makedirs(page_dir, exist_ok=True)
        ok, total = _ap_export_slice(album_name, page_dir, offset, limit)
        _ap_convert_heic(page_dir)
        files = _ap_list_images(page_dir)
        if ok:
            if total is not None:
                _ap_write_meta_total(album_dir, total)
            total = _ap_photo_total(album_name, album_dir, total)
            try:
                pathlib.Path(done_marker).write_text(str(len(files)), encoding="utf-8")
            except OSError:
                pass
        elif total is None:
            total = _ap_read_meta_total(album_dir)
        return payload(to_items(files), total)


def get_apple_photos_album_items(album_name, limit=0, force_refresh=False):
    """Backward compatible helper: whole album (limit<=0) or first `limit` items."""
    return get_apple_photos_album_page(album_name, offset=0, limit=limit, force_refresh=force_refresh)["items"]


def _char_to_html_pat(ch):
    if ch == "'":
        return r"(?:'|&#x27;|&#39;|&apos;|&rsquo;|&lsquo;|’|‘)"
    if ch == '"':
        return r'(?:"|&quot;|&#34;|&ldquo;|&rdquo;|“|”)'
    if ch == "&":
        return r"(?:&amp;|&)"
    if ch == "<":
        return r"(?:&lt;|<)"
    if ch == ">":
        return r"(?:&gt;|>)"
    if ch in ("-", "–", "—"):
        return r"(?:-|&ndash;|&mdash;|–|—)"
    return re.escape(ch)


def _token_to_html_pat(tok):
    return "".join(_char_to_html_pat(c) for c in tok)


def remove_text_from_html_file(html_path, selected_text):
    html_path = expand_path(html_path)
    if not html_path or not os.path.isfile(html_path):
        return False
    text = (selected_text or "").strip()
    if len(text) < 2:
        return False
    raw = pathlib.Path(html_path).read_text(encoding="utf-8", errors="ignore")

    # 1. Exact literal match
    if text in raw:
        pathlib.Path(html_path).write_text(raw.replace(text, "", 1), encoding="utf-8")
        return True

    # 2. HTML-escaped literal match
    esc_text = html_mod.escape(text, quote=True)
    if esc_text in raw:
        pathlib.Path(html_path).write_text(raw.replace(esc_text, "", 1), encoding="utf-8")
        return True

    # 3. Entity- & tag-aware regex match across whitespace, &nbsp;, and inline/block tags
    tokens = [_token_to_html_pat(tok) for tok in re.split(r"[\s\u00a0]+", text) if tok]
    if tokens:
        sep = r"(?:[\s\u00a0]|&nbsp;|<[^>]{1,120}>)*"
        pat = sep.join(tokens)
        m = re.search(pat, raw, flags=re.S)
        if m:
            updated = raw[:m.start()] + raw[m.end():]
            pathlib.Path(html_path).write_text(updated, encoding="utf-8")
            return True

    return False



# ---------------------------------------------------------------------------
# Find Web tab: fetch candidate photos from public gallery sites
# (Bollywood Hungama, Ragalahari, Idlebrain, Gethu Cinema) and import the
# user's selection into an Apple Photos album. Stdlib only.
# ---------------------------------------------------------------------------
import concurrent.futures
import hashlib
import html as _html_entities
import ipaddress
import socket
import tempfile
import urllib.error
import urllib.request
import zlib

WEB_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
WEB_SOURCES = [
    ("bollywoodhungama", "Bollywood Hungama", "BH"),
    ("ragalahari", "Ragalahari", "RL"),
    ("idlebrain", "Idlebrain", "IB"),
    ("gethucinema", "Gethu Cinema", "GC"),
]
WEB_SOURCE_IDS = [s[0] for s in WEB_SOURCES]
WEB_SOURCE_LABELS = {s[0]: s[1] for s in WEB_SOURCES}
WEB_SOURCE_SHORT = {s[0]: s[2] for s in WEB_SOURCES}
WEB_REFERERS = {
    "bollywoodhungama": "https://www.bollywoodhungama.com/",
    "ragalahari": "https://www.ragalahari.com/",
    "idlebrain": "https://www.idlebrain.com/",
    "gethucinema": "https://www.gethucinema.com/",
}
WEB_DEFAULT_LIMIT = 40
WEB_MAX_LIMIT = 80
WEB_MAX_IMAGE_BYTES = 30 * 1024 * 1024
WEB_MIN_IMPORT_BYTES = 20 * 1024
WEB_MIN_SIDE = 300
WEB_CACHE_DIR = os.path.join(tempfile.gettempdir(), "story-gallery-web-cache")
_WEB_PAGE_CACHE = {}
_WEB_PAGE_CACHE_LOCK = threading.Lock()
_WEB_PAGE_TTL = 15 * 60


class WebFetchError(Exception):
    def __init__(self, message, status=None, blocked=False):
        super().__init__(message)
        self.status = status
        self.blocked = blocked


def _web_host_is_public(host):
    host = (host or "").strip().strip("[]").lower()
    if not host or host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except Exception:
        return False
    if not infos:
        return False
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr.split("%")[0])
        except ValueError:
            return False
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
                or ip.is_reserved or ip.is_unspecified):
            return False
    return True


def web_url_is_safe(url):
    """http/https only, and the host must resolve only to public IP addresses."""
    try:
        p = urllib.parse.urlparse(url)
    except Exception:
        return False
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    if p.username or p.password:
        return False
    return _web_host_is_public(p.hostname)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not web_url_is_safe(newurl):
            raise WebFetchError("Blocked redirect to a non-public address", blocked=True)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_WEB_OPENER = urllib.request.build_opener(_SafeRedirectHandler())


def _web_referer_for(url):
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    for key in WEB_REFERERS:
        if key in host:
            return WEB_REFERERS[key]
    p = urllib.parse.urlparse(url)
    return f"{p.scheme}://{p.netloc}/"


def web_http_get(url, timeout=20, max_bytes=WEB_MAX_IMAGE_BYTES, accept=None, referer=None):
    """GET a URL with browser-like headers. Returns (bytes, content_type, final_url)."""
    if not web_url_is_safe(url):
        raise WebFetchError("URL is not allowed (only public http/https addresses)", blocked=True)
    headers = {
        "User-Agent": WEB_UA,
        "Accept": accept or "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/*,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate",
        "Referer": referer or _web_referer_for(url),
    }
    req = urllib.request.Request(url, headers=headers)
    try:
        with _WEB_OPENER.open(req, timeout=timeout) as resp:
            data = resp.read(max_bytes + 1)
            enc = (resp.headers.get("Content-Encoding") or "").lower()
            ctype = resp.headers.get("Content-Type") or ""
            final = resp.geturl()
    except urllib.error.HTTPError as e:
        blocked = e.code in (401, 403, 429, 503)
        raise WebFetchError(f"HTTP {e.code}", status=e.code, blocked=blocked)
    except WebFetchError:
        raise
    except Exception as e:
        # Some endpoints (e.g. Gethu Cinema's WordPress REST search) stall HTTP/1.1
        # clients, which is all urllib speaks. Retry once through the system curl,
        # which negotiates HTTP/2.
        if isinstance(e, WebFetchError):
            raise
        return _web_curl_get(url, headers, timeout=timeout, max_bytes=max_bytes, cause=e)
    if len(data) > max_bytes:
        raise WebFetchError("Response too large")
    if enc == "gzip":
        try:
            data = zlib.decompress(data, 16 + zlib.MAX_WBITS)
        except Exception:
            pass
    elif enc == "deflate":
        try:
            data = zlib.decompress(data)
        except Exception:
            try:
                data = zlib.decompress(data, -zlib.MAX_WBITS)
            except Exception:
                pass
    return data, ctype, final


def _web_curl_get(url, headers, timeout=20, max_bytes=WEB_MAX_IMAGE_BYTES, cause=None):
    curl = "/usr/bin/curl" if os.path.exists("/usr/bin/curl") else shutil.which("curl")
    if not curl:
        raise WebFetchError(f"{type(cause).__name__}: {cause}")
    last = None
    for attempt in range(2):
        cmd = [curl, "-sS", "-L", "--compressed", "--max-time", str(int(timeout) + 10),
               "--max-redirs", "5", "-w", "\n%{http_code} %{url_effective}"]
        for k, v in headers.items():
            if k.lower() == "accept-encoding":
                continue
            cmd += ["-H", f"{k}: {v}"]
        cmd.append(url)
        try:
            res = subprocess.run(cmd, capture_output=True, timeout=timeout + 15)
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
            continue
        out = res.stdout
        body, _, trailer = out.rpartition(b"\n")
        parts = trailer.decode("utf-8", "ignore").split(" ", 1)
        try:
            code = int(parts[0])
        except (ValueError, IndexError):
            code = 0
        final = parts[1].strip() if len(parts) > 1 else url
        if code == 0:
            last = (res.stderr.decode("utf-8", "ignore").strip() or f"curl exit {res.returncode}")
            continue
        if not web_url_is_safe(final):
            raise WebFetchError("Blocked redirect to a non-public address", blocked=True)
        if code >= 400:
            raise WebFetchError(f"HTTP {code}", status=code, blocked=code in (401, 403, 429, 503))
        if len(body) > max_bytes:
            raise WebFetchError("Response too large")
        return body, "", final
    raise WebFetchError(f"Timed out ({last})")


def web_get_text(url, timeout=20, cache=True):
    now = time.time()
    if cache:
        with _WEB_PAGE_CACHE_LOCK:
            hit = _WEB_PAGE_CACHE.get(url)
            if hit and now - hit[0] < _WEB_PAGE_TTL:
                return hit[1], hit[2]
    data, _ctype, final = web_http_get(url, timeout=timeout, max_bytes=20 * 1024 * 1024)
    text = data.decode("utf-8", errors="ignore")
    if cache:
        with _WEB_PAGE_CACHE_LOCK:
            if len(_WEB_PAGE_CACHE) > 300:
                _WEB_PAGE_CACHE.clear()
            _WEB_PAGE_CACHE[url] = (now, text, final)
    return text, final


def _web_parallel(fn, items, workers=8, timeout=60):
    """Map fn over items concurrently, keeping order; failures/timeouts become None."""
    items = list(items)
    if not items:
        return []
    results = [None] * len(items)
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=min(workers, len(items)))
    try:
        futs = {ex.submit(fn, it): i for i, it in enumerate(items)}
        done, _not_done = concurrent.futures.wait(futs, timeout=timeout)
        for f in done:
            try:
                results[futs[f]] = f.result()
            except Exception:
                results[futs[f]] = None
    finally:
        ex.shutdown(wait=False)
    return results


def _web_abs(base, link):
    link = _html_entities.unescape((link or "").strip())
    if link.startswith("~/"):
        link = "/" + link[2:]
    if link.startswith("//"):
        link = "https:" + link
    return urllib.parse.urljoin(base, link)


def _web_norm_tokens(text):
    text = _html_entities.unescape(text or "").lower()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return [t for t in text.split() if t]


def _web_collapse(tok):
    return re.sub(r"(.)\1+", r"\1", tok)


def _web_tokens_match(query_tokens, name_tokens):
    """True when name is the queried person: equal tokens, spelling variants
    (aggarwal/agarwal), or the site uses a shorter form ("Trisha" for "Trisha Krishnan")."""
    if not query_tokens or not name_tokens:
        return False
    q = [_web_collapse(t) for t in query_tokens]
    n = [_web_collapse(t) for t in name_tokens]
    if q == n:
        return True
    if len(n) < len(q) and q[:len(n)] == n:
        return True
    return False


def _web_slug(text):
    return "-".join(_web_norm_tokens(text))


def _web_image_kind(data):
    if not data or len(data) < 12:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _web_image_dims(data):
    for parser in (_png_dimensions, _gif_dimensions, _jpeg_dimensions, _webp_dimensions):
        try:
            d = parser(data)
        except Exception:
            d = None
        if d:
            return d
    return None


_WEB_JUNK_RE = re.compile(
    r"(logo|favicon|icon|avatar|placeholder|banner|advert|sprite|spacer|blank|loader|preload|"
    r"galthumb|galpreload|button|badge|watermark)",
    re.I,
)


def _web_is_junk_url(url):
    path = urllib.parse.urlparse(url).path.lower()
    if not re.search(r"\.(jpe?g|png|webp)$", path):
        return True
    name = path.rsplit("/", 1)[-1]
    return bool(_WEB_JUNK_RE.search(name)) or "taboola" in url.lower()


def _web_dedupe_key(url):
    p = urllib.parse.urlparse(url)
    path = p.path.lower()
    path = re.sub(r"-\d{2,4}x\d{2,4}(?=\.(?:jpe?g|png|webp)$)", "", path)
    return path


# --- Bollywood Hungama -------------------------------------------------------

def _bh_find_slug(query):
    qtokens = _web_norm_tokens(query)
    slug = _web_slug(query)
    tried = []

    def check(cand, loose=False):
        if not cand or cand in tried:
            return None
        tried.append(cand)
        try:
            text, _final = web_get_text(f"https://www.bollywoodhungama.com/celebrity/{cand}/")
        except WebFetchError as e:
            if e.status == 404:
                return None
            raise
        m = re.search(r'rel="canonical" href="https://www\.bollywoodhungama\.com/celebrity/([^/"]+)/', text)
        final_slug = m.group(1) if m else cand
        t = re.search(r"<title>([^<]*)", text)
        title = _html_entities.unescape(t.group(1)).strip() if t else ""
        name = title.split(",")[0].strip()
        names = (_web_norm_tokens(name), _web_norm_tokens(final_slug.replace("-", " ")))
        for n in names:
            if _web_tokens_match(qtokens, n):
                return final_slug
            # Search-derived candidate for a one-word query: accept "Trisha Krishnan" for "Trisha".
            if loose and len(qtokens) == 1 and n[:1] == qtokens:
                return final_slug
        return None

    found = check(slug)
    if found:
        return found
    # Fall back to the site's search results (celebrity links and photo gallery URLs carry the slug).
    try:
        text, _ = web_get_text("https://www.bollywoodhungama.com/?s=" + urllib.parse.quote_plus(query))
    except WebFetchError:
        text = ""
    cands = []
    for m in re.finditer(r'href="https://www\.bollywoodhungama\.com/celebrity/([^/"?]+)/[^"]*"[^>]*title="([^"]*)"', text):
        if _web_tokens_match(qtokens, _web_norm_tokens(m.group(2))) and m.group(1) not in cands:
            cands.append(m.group(1))
    for m in re.finditer(r'bollywoodhungama\.com/photos/[a-z\-]+/([^/"?]+)/', text):
        s = m.group(1)
        stoks = _web_norm_tokens(s.replace("-", " "))
        # A one-word query ("Trisha") may map to a fuller slug ("trisha-krishnan").
        first_word = len(qtokens) == 1 and stoks[:1] == qtokens and s != "thug-life"
        if s not in cands and (_web_tokens_match(qtokens, stoks) or first_word):
            cands.append(s)
    for c in cands[:4]:
        found = check(c, loose=True)
        if found:
            return found
    return None


def _bh_listing_entries(slug, category, max_pages=4):
    entries = []
    for page in range(1, max_pages + 1):
        url = f"https://www.bollywoodhungama.com/photos/{category}/{slug}/"
        if page > 1:
            url += f"page/{page}/"
        try:
            text, _ = web_get_text(url)
        except WebFetchError as e:
            if e.status == 404:
                break
            raise
        pat = re.compile(
            r'<a[^>]*href="(https://www\.bollywoodhungama\.com/photos/' + re.escape(category) + r"/" + re.escape(slug)
            + r'/[^"/]+/)"[^>]*>(.*?)</a>', re.S)
        new = 0
        for m in pat.finditer(text):
            imgs = re.findall(r'(?:data-src|src)=[\'"](https?://[^\'"]+\.(?:jpe?g|png|webp))', m.group(2), re.I)
            if not imgs:
                continue
            full = re.sub(r"-\d{2,4}x\d{2,4}(?=\.(?:jpe?g|png|webp)$)", "", imgs[0], flags=re.I)
            if not any(e[0] == full for e in entries):
                entries.append((full, m.group(1)))
                new += 1
        if new == 0:
            break
    return entries


def fetch_bollywoodhungama(query, cap):
    slug = _bh_find_slug(query)
    if not slug:
        return [], f"No Bollywood Hungama celebrity page matched “{query}”"
    groups = [_bh_listing_entries(slug, cat) for cat in ("celeb-photos", "celeb-wallpapers")]
    out = []
    idx = 0
    # Interleave photos and wallpapers, newest listings first.
    while any(idx < len(g) for g in groups):
        for g in groups:
            if idx < len(g):
                full, page = g[idx]
                out.append({"url": full, "page": page,
                            "title": page.rstrip("/").rsplit("/", 1)[-1].replace("-", " ")})
        idx += 1
    return out, f"Celebrity page: {slug.replace('-', ' ').title()}"


# --- Ragalahari --------------------------------------------------------------

def _rl_find_profile(query):
    qtokens = _web_norm_tokens(query)
    if not qtokens or not qtokens[0][0].isalpha():
        return None, None
    first = qtokens[0][0]
    best = None
    want = [_web_collapse(t) for t in qtokens]
    for listing in (f"https://www.ragalahari.com/actress/{first}/starzonesearch.aspx",
                    f"https://www.ragalahari.com/{first}/starzonesearch.aspx"):
        try:
            text, _final = web_get_text(listing)
        except WebFetchError as e:
            if e.status == 404:
                continue
            raise
        exact, loose = [], []
        for m in re.finditer(r'<a[^>]*href=[\'"](/stars/profile/\d+/[^\'"]+\.aspx)[\'"][^>]*>([^<]*)</a>', text, re.I):
            name = _html_entities.unescape(m.group(2)).strip()
            ntok = _web_norm_tokens(re.sub(r"\(\d+\)", "", name))
            if [_web_collapse(t) for t in ntok] == want:
                exact.append((m.group(1), name))
            elif _web_tokens_match(qtokens, ntok):
                loose.append((m.group(1), name))
        if exact:
            best = exact[0]
            break
        if loose and not best:
            best = loose[0]
    if not best:
        return None, None
    return _web_abs("https://www.ragalahari.com/", best[0]), best[1]


def _rl_gallery_images(gallery_url):
    try:
        text, final = web_get_text(gallery_url)
    except WebFetchError:
        return []
    found = []
    for m in re.finditer(r"<img[^>]+>", text, re.I):
        tag = m.group(0)
        for s in re.findall(r'(?:data-srcset|src)=[\'"]\s*([^\'"]+)', tag):
            s = s.strip()
            low = s.lower()
            if re.search(r"\d t\.jpe?g$".replace(" ", ""), low) and "thumb.jpg" not in low:
                full = _web_abs(final, re.sub(r"t(\.(?:jpe?g|png|webp))$", r"\1", s, flags=re.I))
                if "ragalahari.com" in full and full not in found:
                    found.append(full)
                break
    return found


def fetch_ragalahari(query, cap):
    profile, name = _rl_find_profile(query)
    if not profile:
        return [], f"No Ragalahari star profile matched “{query}”"
    text, final = web_get_text(profile)
    start = text.find("_pagecontent_acitemgalleries")
    end = text.find("_pagecontent_acitemmovies", start + 1) if start >= 0 else -1
    section = text[start:end] if start >= 0 and end > start else ""
    galleries = []
    for m in re.finditer(r'class="galimg" href=[\'"]([^\'"]+)[\'"]', section):
        g = _web_abs(final, m.group(1))
        if g not in galleries and "/stars/wallpapers/" not in g:
            galleries.append(g)
    if not galleries:
        return [], f"Ragalahari profile “{name}” has no galleries"
    use = galleries[:10]
    per_gallery = _web_parallel(_rl_gallery_images, use, workers=6, timeout=60)
    lists = [(use[i], g) for i, g in enumerate(per_gallery) if g]
    out = []
    idx = 0
    while any(idx < len(g) for _, g in lists) and len(out) < cap * 3:
        for gurl, g in lists:
            if idx < len(g):
                out.append({"url": g[idx], "page": gurl, "title": name})
        idx += 1
    return out, f"Profile: {name} ({len(galleries)} galler{'y' if len(galleries) == 1 else 'ies'})"


# --- Idlebrain ---------------------------------------------------------------

_IB_LISTINGS = [
    "https://www.idlebrain.com/news/functions/index.html",
    "https://www.idlebrain.com/news/index.html",
]


def _ib_name_in(text, qtokens):
    toks = [_web_collapse(t) for t in _web_norm_tokens(text)]
    q = [_web_collapse(t) for t in qtokens]
    if not q:
        return False
    for i in range(0, len(toks) - len(q) + 1):
        if toks[i:i + len(q)] == q:
            return True
    if len(q) > 1 and "".join(q) in "".join(toks):
        return True
    return False


def _ib_event_images(page_url):
    try:
        text, final = web_get_text(page_url)
    except WebFetchError:
        return []
    out = []
    for m in re.finditer(r'<img[^>]+src=[\'"]([^\'"]+)[\'"]', text, re.I):
        src = m.group(1).strip()
        if src.startswith("th_"):
            src = src[3:]
        else:
            src = src.replace("/th_", "/", 1)
        u = _web_abs(final, src)
        if _web_is_junk_url(u):
            continue
        if "idlebrain" not in (urllib.parse.urlparse(u).hostname or ""):
            continue
        if u not in out:
            out.append(u)
    return out


def fetch_idlebrain(query, cap):
    qtokens = _web_norm_tokens(query)
    candidates = []
    listing_errors = 0
    for listing in _IB_LISTINGS:
        try:
            text, final = web_get_text(listing, timeout=30)
        except WebFetchError:
            listing_errors += 1
            continue
        for m in re.finditer(r'<a[^>]*href=[\'"]([^\'"]+)[\'"][^>]*>(.*?)</a>', text, re.I | re.S):
            href = m.group(1).strip()
            label = _html_entities.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
            if not re.search(r"\.html?$", href, re.I):
                continue
            # news/index.html links are written relative to the site root.
            if listing.endswith("/news/index.html") and not href.startswith(("http", "/", "..")):
                u = _web_abs("https://www.idlebrain.com/", href)
            else:
                u = _web_abs(final, href)
            if "idlebrain.com" not in u:
                continue
            path = urllib.parse.urlparse(u).path
            if _ib_name_in(label + " " + path.replace("/", " ").replace("-", " "), qtokens):
                if u not in [c[0] for c in candidates]:
                    candidates.append((u, label))
    if not candidates:
        if listing_errors == len(_IB_LISTINGS):
            raise WebFetchError("Could not load Idlebrain listing pages")
        return [], f"No Idlebrain gallery pages mention “{query}”"
    # Prefer pages whose URL names the actress, then the rest.
    joined = "".join(qtokens)
    candidates.sort(key=lambda c: 0 if joined in urllib.parse.urlparse(c[0]).path.lower().replace("-", "") else 1)
    pages = candidates[:14]
    results = _web_parallel(lambda c: _ib_event_images(c[0]), pages, workers=8, timeout=70)
    lists = []
    dead = 0
    for c, imgs in zip(pages, results):
        if imgs:
            lists.append((c, imgs))
        else:
            dead += 1
    out = []
    idx = 0
    while any(idx < len(g) for _, g in lists) and len(out) < cap * 3:
        for c, g in lists:
            if idx < len(g):
                out.append({"url": g[idx], "page": c[0], "title": c[1]})
        idx += 1
    note = f"{len(lists)} gallery page(s) matched"
    if dead:
        note += f", {dead} unavailable"
    return out, note


# --- Gethu Cinema ------------------------------------------------------------

def _gc_person_from_title(title):
    t = _html_entities.unescape(title or "").strip()
    t = re.sub(r"^(actress|actor|heroine|model)\s+", "", t, flags=re.I)
    t = re.split(r"\s+(?:HD|Most|Top|Latest|Instagram|Photos|Hot|Stills|Images|Wallpapers|New)\b", t, maxsplit=1)[0]
    t = re.sub(r"(?:'s|’s)$", "", t.strip())
    return t.strip()


def _gc_post_images(post_url):
    try:
        text, final = web_get_text(post_url)
    except WebFetchError:
        return []
    out = []
    for m in re.finditer(r"<img[^>]+>", text, re.I):
        tag = m.group(0)
        if "tdb-logo" in tag:
            continue
        u = None
        mo = re.search(r'data-orig-file=[\'"]([^\'"]+)', tag)
        if mo:
            u = mo.group(1)
        elif "wp-image-" in tag or "size-full" in tag or "size-large" in tag:
            ms = re.search(r'\ssrc=[\'"]([^\'"]+)', tag)
            if ms:
                u = ms.group(1)
        if not u:
            continue
        u = _web_abs(final, u)
        u = re.sub(r"-\d{2,4}x\d{2,4}(?=\.(?:jpe?g|png|webp)$)", "", u, flags=re.I)
        if "/wp-content/uploads/" not in u or _web_is_junk_url(u):
            continue
        if u not in out:
            out.append(u)
    return out


def fetch_gethucinema(query, cap):
    qtokens = _web_norm_tokens(query)
    api = "https://www.gethucinema.com/wp-json/wp/v2/search?per_page=100&search=" + urllib.parse.quote_plus(query)
    text, _ = web_get_text(api, timeout=40)
    try:
        data = json.loads(text)
    except Exception:
        raise WebFetchError("Gethu Cinema search returned an unexpected response")
    posts = []
    for item in data if isinstance(data, list) else []:
        title = item.get("title") or ""
        url = item.get("url") or ""
        if not url or "wishes" in url.lower():
            continue
        person = _gc_person_from_title(title)
        if _web_tokens_match(qtokens, _web_norm_tokens(person)) and url not in [p[0] for p in posts]:
            posts.append((url, _html_entities.unescape(title)))
    if not posts:
        return [], f"No Gethu Cinema gallery posts matched “{query}”"
    pages = posts[:8]
    results = _web_parallel(lambda p: _gc_post_images(p[0]), pages, workers=6, timeout=70)
    lists = [(p, imgs) for p, imgs in zip(pages, results) if imgs]
    out = []
    idx = 0
    while any(idx < len(g) for _, g in lists) and len(out) < cap * 3:
        for p, g in lists:
            if idx < len(g):
                out.append({"url": g[idx], "page": p[0], "title": p[1]})
        idx += 1
    return out, f"{len(posts)} gallery post(s) matched"


WEB_FETCHERS = {
    "bollywoodhungama": fetch_bollywoodhungama,
    "ragalahari": fetch_ragalahari,
    "idlebrain": fetch_idlebrain,
    "gethucinema": fetch_gethucinema,
}


def _web_probe_image(url):
    """Download an image and return (data, kind, dims) or None if unusable."""
    try:
        data, _ctype, _ = web_http_get(url, timeout=25, accept="image/avif,image/webp,image/*,*/*;q=0.8")
    except WebFetchError:
        return None
    kind = _web_image_kind(data)
    if not kind or kind == "gif":
        return None
    return data, kind, _web_image_dims(data)


def web_photos_search(query, sources=None, limit=WEB_DEFAULT_LIMIT):
    query = (query or "").strip()
    if not query:
        raise ValueError("Search text is empty")
    sources = [s for s in (sources or WEB_SOURCE_IDS) if s in WEB_FETCHERS]
    if not sources:
        sources = list(WEB_SOURCE_IDS)
    sources = [s for s in WEB_SOURCE_IDS if s in sources]
    try:
        limit = int(limit or WEB_DEFAULT_LIMIT)
    except (TypeError, ValueError):
        limit = WEB_DEFAULT_LIMIT
    limit = max(1, min(WEB_MAX_LIMIT, limit))
    per_source_cap = limit if len(sources) == 1 else max(1, min(15, max(12, -(-limit // len(sources)) + 4)))

    status = {}
    raw = {}

    def run(src):
        t0 = time.time()
        try:
            items, note = WEB_FETCHERS[src](query, per_source_cap)
            return src, items, note, None, time.time() - t0
        except WebFetchError as e:
            return src, [], "", e, time.time() - t0
        except Exception as e:
            return src, [], "", WebFetchError(f"{type(e).__name__}: {e}"), time.time() - t0

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(sources)) as ex:
        for src, items, note, err, dt in ex.map(run, sources):
            raw[src] = items
            if err is not None:
                status[src] = {"status": "blocked" if getattr(err, "blocked", False) else "error",
                               "message": str(err), "found": 0, "seconds": round(dt, 1)}
            else:
                status[src] = {"status": "ok" if items else "empty", "message": note,
                               "found": len(items), "seconds": round(dt, 1)}

    seen = set()
    queues = {}
    for src in sources:
        q = []
        for it in raw.get(src, []):
            u = it["url"]
            if _web_is_junk_url(u):
                continue
            k = _web_dedupe_key(u)
            if k in seen:
                continue
            seen.add(k)
            q.append(it)
        queues[src] = q

    accepted = {src: [] for src in sources}
    rejected = {src: 0 for src in sources}
    positions = {src: 0 for src in sources}
    probe_budget = limit * 3
    probed = 0

    def total_accepted():
        return sum(len(v) for v in accepted.values())

    while total_accepted() < limit and probed < probe_budget:
        batch = []
        while len(batch) < 12:
            progressed = False
            for src in sources:
                pending = sum(1 for b in batch if b[0] == src)
                if len(accepted[src]) + pending >= per_source_cap:
                    continue
                if positions[src] < len(queues[src]):
                    batch.append((src, queues[src][positions[src]]))
                    positions[src] += 1
                    progressed = True
                    if len(batch) >= 12:
                        break
            if not progressed:
                break
        if not batch:
            break
        probed += len(batch)
        results = _web_parallel(lambda b: _web_probe_image(b[1]["url"]), batch, workers=10, timeout=60)
        for (src, it), res in zip(batch, results):
            if not res:
                rejected[src] += 1
                continue
            data, kind, dims = res
            w, h = dims if dims else (0, 0)
            if len(data) < WEB_MIN_IMPORT_BYTES or (dims and max(w, h) < WEB_MIN_SIDE):
                rejected[src] += 1
                continue
            if len(accepted[src]) >= per_source_cap:
                continue
            accepted[src].append({
                "url": it["url"],
                "source": src,
                "source_label": WEB_SOURCE_LABELS[src],
                "source_short": WEB_SOURCE_SHORT[src],
                "page": it.get("page") or "",
                "title": it.get("title") or "",
                "width": w,
                "height": h,
                "bytes": len(data),
                "kind": kind,
            })

    # If some sources came up short, top up from sources that still have unprobed candidates.
    topup_rounds = 0
    while total_accepted() < limit and probed < probe_budget and topup_rounds < 12:
        batch = []
        for src in sources:
            while positions[src] < len(queues[src]) and len(batch) < 12:
                batch.append((src, queues[src][positions[src]]))
                positions[src] += 1
                if len(batch) >= 4 and len(sources) > 1:
                    break
            if len(batch) >= 12:
                break
        if not batch:
            break
        probed += len(batch)
        topup_rounds += 1
        results = _web_parallel(lambda b: _web_probe_image(b[1]["url"]), batch, workers=10, timeout=60)
        for (src, it), res in zip(batch, results):
            if total_accepted() >= limit:
                break
            if not res:
                rejected[src] += 1
                continue
            data, kind, dims = res
            w, h = dims if dims else (0, 0)
            if len(data) < WEB_MIN_IMPORT_BYTES or (dims and max(w, h) < WEB_MIN_SIDE):
                rejected[src] += 1
                continue
            accepted[src].append({
                "url": it["url"],
                "source": src,
                "source_label": WEB_SOURCE_LABELS[src],
                "source_short": WEB_SOURCE_SHORT[src],
                "page": it.get("page") or "",
                "title": it.get("title") or "",
                "width": w,
                "height": h,
                "bytes": len(data),
                "kind": kind,
            })

    photos = []
    idx = 0
    while len(photos) < limit and any(idx < len(accepted[s]) for s in sources):
        for src in sources:
            if idx < len(accepted[src]) and len(photos) < limit:
                p = dict(accepted[src][idx])
                p["proxy_url"] = "/api/web-photos/proxy?url=" + urllib.parse.quote(p["url"], safe="")
                photos.append(p)
        idx += 1
    for src in sources:
        status[src]["count"] = sum(1 for p in photos if p["source"] == src)
        status[src]["filtered"] = rejected[src]
        status[src]["label"] = WEB_SOURCE_LABELS[src]
        status[src]["short"] = WEB_SOURCE_SHORT[src]
    return {"query": query, "limit": limit, "photos": photos, "count": len(photos), "sources": status}


def web_photos_proxy(url):
    """Fetch an image for in-browser preview. Returns (data, content_type)."""
    if not url or not web_url_is_safe(url):
        raise WebFetchError("URL is not allowed (only public http/https addresses)", blocked=True)
    key = hashlib.sha1(url.encode("utf-8")).hexdigest()
    os.makedirs(WEB_CACHE_DIR, exist_ok=True)
    cpath = os.path.join(WEB_CACHE_DIR, key)
    mpath = cpath + ".type"
    if os.path.isfile(cpath) and time.time() - os.path.getmtime(cpath) < 6 * 3600:
        try:
            data = pathlib.Path(cpath).read_bytes()
            ctype = pathlib.Path(mpath).read_text().strip() if os.path.isfile(mpath) else ""
            return data, ctype or "image/jpeg"
        except Exception:
            pass
    data, _ctype, _ = web_http_get(url, timeout=25, accept="image/avif,image/webp,image/*,*/*;q=0.8")
    kind = _web_image_kind(data)
    if not kind:
        raise WebFetchError("Not an image")
    ctype = {"jpg": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp"}[kind]
    try:
        pathlib.Path(cpath).write_bytes(data)
        pathlib.Path(mpath).write_text(ctype)
    except Exception:
        pass
    return data, ctype


def _ap_import_files_to_album(album_name, paths):
    """Import files into an Apple Photos album (creating it if missing) via osascript.

    Photos copies the files into its library, so the temp files can be removed afterwards.
    """
    script = '''
on run argv
    set albumName to item 1 of argv
    set fileList to {}
    repeat with i from 2 to count of argv
        set end of fileList to (POSIX file (item i of argv) as alias)
    end repeat
    tell application "Photos"
        if not (exists album albumName) then
            make new album named albumName
        end if
        set targetAlbum to album albumName
        set importedItems to import fileList into targetAlbum skip check duplicates false
        return count of importedItems
    end tell
end run
'''
    res = subprocess.run(["osascript", "-", album_name] + list(paths), input=script,
                         capture_output=True, text=True, timeout=600)
    if res.returncode != 0:
        raise RuntimeError((res.stderr or "Apple Photos import failed").strip())
    try:
        return int(res.stdout.strip())
    except ValueError:
        return len(paths)


def web_photos_import(album, urls, dry_run=False):
    album = (album or "").strip()
    if not album:
        raise ValueError("Album name is empty")
    if len(album) > 200 or '"' in album or "\\" in album:
        raise ValueError("Album name contains unsupported characters")
    urls = [u.strip() for u in (urls or []) if isinstance(u, str) and u.strip()]
    if not urls:
        raise ValueError("No photos selected")
    if len(urls) > 100:
        raise ValueError("Too many photos selected (max 100)")
    tmpdir = tempfile.mkdtemp(prefix="story-gallery-web-import-")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", album).strip("-") or "web"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    failed = []
    files = []
    seen = set()
    try:
        def dl(pair):
            i, u = pair
            if not web_url_is_safe(u):
                return i, u, None, "URL is not allowed"
            res = _web_probe_image(u)
            if not res:
                return i, u, None, "Could not download a valid image"
            data, kind, dims = res
            if len(data) < WEB_MIN_IMPORT_BYTES:
                return i, u, None, f"Image too small ({len(data) // 1024} KB)"
            if dims and max(dims) < WEB_MIN_SIDE:
                return i, u, None, f"Image resolution too low ({dims[0]}x{dims[1]})"
            digest = hashlib.sha1(data).hexdigest()
            path = os.path.join(tmpdir, f"{slug}-web-{stamp}-{i + 1:02d}.{kind}")
            pathlib.Path(path).write_bytes(data)
            return i, u, (path, digest), None

        results = _web_parallel(dl, list(enumerate(urls)), workers=8, timeout=240)
        for i, r in enumerate(results):
            if r is None:
                failed.append({"url": urls[i], "error": "Download timed out"})
                continue
            _i, u, ok, err = r
            if not ok:
                failed.append({"url": u, "error": err})
                continue
            path, digest = ok
            if digest in seen:
                failed.append({"url": u, "error": "Duplicate image skipped"})
                try:
                    os.remove(path)
                except OSError:
                    pass
                continue
            seen.add(digest)
            files.append(path)
        files.sort()
        imported = 0
        if files and not dry_run:
            imported = _ap_import_files_to_album(album, files)
            # Drop cached album exports so the Apple Photos tab shows the new photos.
            safe_slug = re.sub(r"[^A-Za-z0-9._-]+", "_", album).strip("_") or "album"
            album_dir = os.path.join(AP_CACHE_DIR, safe_slug)
            if os.path.isdir(album_dir):
                shutil.rmtree(album_dir, ignore_errors=True)
        return {
            "ok": True,
            "album": album,
            "requested": len(urls),
            "downloaded": len(files),
            "imported": imported,
            "dry_run": bool(dry_run),
            "failed": failed,
            "files": [os.path.basename(f) for f in files] if dry_run else [],
        }
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# --- Downloads -> Apple Photos ------------------------------------------------
DOWNLOADS_IMAGE_EXTS = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                        ".webp": "image/webp", ".heic": "image/heic", ".gif": "image/gif"}
DOWNLOADS_PREVIEW_DIR = os.path.join(tempfile.gettempdir(), "story-gallery-downloads-preview")


def downloads_root():
    return os.path.realpath(os.path.expanduser("~/Downloads"))


def _downloads_resolve(rel, want_dir=False):
    """Resolve a relative path strictly inside ~/Downloads. Returns real path or None."""
    root = downloads_root()
    if rel is None:
        rel = ""
    rel = str(rel).replace("\\", "/")
    if "\x00" in rel:
        return None
    if rel.startswith("/") or rel.startswith("~"):
        return None
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." or p.startswith(".") for p in parts):
        return None
    candidate = os.path.realpath(os.path.join(root, *parts)) if parts else root
    if candidate != root and not candidate.startswith(root + os.sep):
        return None
    if want_dir:
        return candidate if os.path.isdir(candidate) else None
    return candidate if os.path.isfile(candidate) else None


def _downloads_is_image(name):
    return os.path.splitext(name)[1].lower() in DOWNLOADS_IMAGE_EXTS


def downloads_list_images(folder="all", sort="newest"):
    root = downloads_root()
    folder = (folder or "all").strip()
    sort = (sort or "newest").strip().lower()
    if sort not in ("newest", "oldest", "name", "size"):
        sort = "newest"
    images = []
    folder_counts = {}
    root_count = 0
    if os.path.isdir(root):
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and not os.path.islink(os.path.join(dirpath, d))]
            for fn in filenames:
                if fn.startswith(".") or not _downloads_is_image(fn):
                    continue
                full = os.path.join(dirpath, fn)
                real = os.path.realpath(full)
                if not (real == root or real.startswith(root + os.sep)) or not os.path.isfile(real):
                    continue
                try:
                    st = os.stat(real)
                except OSError:
                    continue
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                fdir = os.path.dirname(rel)
                images.append({
                    "rel_path": rel,
                    "name": fn,
                    "folder": fdir,
                    "size": st.st_size,
                    "mtime": int(st.st_mtime),
                    "ext": os.path.splitext(fn)[1].lower().lstrip("."),
                    "url": "/api/downloads/file?path=" + urllib.parse.quote(rel, safe=""),
                })
                if fdir:
                    # count the folder and each of its ancestors
                    parts = fdir.split("/")
                    for i in range(1, len(parts) + 1):
                        key = "/".join(parts[:i])
                        folder_counts[key] = folder_counts.get(key, 0) + 1
                else:
                    root_count += 1

    total = len(images)
    if folder in ("", "all"):
        selected = images
    elif folder == "root":
        selected = [im for im in images if not im["folder"]]
    else:
        norm = folder.strip("/")
        if _downloads_resolve(norm, want_dir=True) is None and norm not in folder_counts:
            raise ValueError("Folder is not inside Downloads")
        selected = [im for im in images if im["folder"] == norm or im["folder"].startswith(norm + "/")]

    if sort == "newest":
        selected.sort(key=lambda im: (-im["mtime"], im["name"].lower()))
    elif sort == "oldest":
        selected.sort(key=lambda im: (im["mtime"], im["name"].lower()))
    elif sort == "name":
        selected.sort(key=lambda im: im["name"].lower())
    elif sort == "size":
        selected.sort(key=lambda im: (-im["size"], im["name"].lower()))

    folders = [{"id": "all", "label": "All folders", "count": total},
               {"id": "root", "label": "Downloads (root)", "count": root_count}]
    for key in sorted(folder_counts, key=lambda k: k.lower()):
        folders.append({"id": key, "label": key, "count": folder_counts[key]})
    return {"folder": folder or "all", "sort": sort, "images": selected, "count": len(selected),
            "total": total, "folders": folders, "exists": os.path.isdir(root)}


def downloads_file(rel, preview=False):
    path = _downloads_resolve(rel)
    if not path or not _downloads_is_image(path):
        return None
    ext = os.path.splitext(path)[1].lower()
    if ext == ".heic" and preview:
        # Browsers can't show HEIC; convert a cached JPEG preview with macOS sips.
        try:
            st = os.stat(path)
            key = hashlib.sha1(("%s|%s|%s" % (path, st.st_mtime, st.st_size)).encode("utf-8")).hexdigest()
            os.makedirs(DOWNLOADS_PREVIEW_DIR, exist_ok=True)
            out = os.path.join(DOWNLOADS_PREVIEW_DIR, key + ".jpg")
            if not os.path.isfile(out):
                tmp = out + ".tmp.jpg"
                res = subprocess.run(["/usr/bin/sips", "-s", "format", "jpeg", "-Z", "1200", path, "--out", tmp],
                                     capture_output=True, timeout=60)
                if res.returncode == 0 and os.path.isfile(tmp):
                    os.replace(tmp, out)
            if os.path.isfile(out):
                return out, "image/jpeg"
        except Exception:
            pass
    return path, DOWNLOADS_IMAGE_EXTS[ext]


def _move_to_trash(path):
    trash = os.path.expanduser("~/.Trash")
    os.makedirs(trash, exist_ok=True)
    base = os.path.basename(path)
    stem, ext = os.path.splitext(base)
    dest = os.path.join(trash, base)
    n = 0
    while os.path.exists(dest):
        n += 1
        suffix = time.strftime("%Y%m%d-%H%M%S") + ("" if n == 1 else "-%d" % n)
        dest = os.path.join(trash, "%s %s%s" % (stem, suffix, ext))
    shutil.move(path, dest)
    return dest


def downloads_import(album, paths, move_to_trash=False, dry_run=False):
    album = (album or "").strip()
    if not album:
        raise ValueError("Album name is empty")
    if len(album) > 200 or '"' in album or "\\" in album:
        raise ValueError("Album name contains unsupported characters")
    paths = [p for p in (paths or []) if isinstance(p, str) and p.strip()]
    if not paths:
        raise ValueError("No photos selected")
    if len(paths) > 500:
        raise ValueError("Too many photos selected (max 500)")
    failed = []
    valid = []
    seen = set()
    for rel in paths:
        full = _downloads_resolve(rel)
        if not full or not _downloads_is_image(full):
            failed.append({"path": rel, "error": "Not an image inside Downloads"})
            continue
        if full in seen:
            continue
        seen.add(full)
        valid.append((rel, full))

    imported = 0
    trashed = 0
    trash_failed = []
    if valid and not dry_run:
        imported = _ap_import_files_to_album(album, [f for _, f in valid])
        safe_slug = re.sub(r"[^A-Za-z0-9._-]+", "_", album).strip("_") or "album"
        album_dir = os.path.join(AP_CACHE_DIR, safe_slug)
        if os.path.isdir(album_dir):
            shutil.rmtree(album_dir, ignore_errors=True)
        if move_to_trash and imported:
            for rel, full in valid:
                try:
                    _move_to_trash(full)
                    trashed += 1
                except Exception as e:
                    trash_failed.append({"path": rel, "error": "Could not move to Trash: %s" % e})
    return {
        "ok": True,
        "album": album,
        "requested": len(paths),
        "valid": len(valid),
        "imported": imported,
        "would_import": len(valid) if dry_run else imported,
        "failed": failed,
        "move_to_trash": bool(move_to_trash),
        "trashed": trashed,
        "trash_failed": trash_failed,
        "dry_run": bool(dry_run),
    }


def downloads_trash(paths, dry_run=False):
    """Move selected Downloads images to ~/.Trash without importing them anywhere."""
    if not isinstance(paths, list):
        raise ValueError("paths must be a list")
    paths = [p for p in paths if isinstance(p, str) and p.strip()]
    if not paths:
        raise ValueError("No photos selected")
    if len(paths) > 500:
        raise ValueError("Too many photos selected (max 500)")
    failed = []
    valid = []
    seen = set()
    for rel in paths:
        full = _downloads_resolve(rel)
        if not full or not _downloads_is_image(full):
            failed.append({"path": rel, "error": "Not an image inside Downloads"})
            continue
        if full in seen:
            continue
        seen.add(full)
        valid.append((rel, full))
    if dry_run:
        return {"ok": True, "dry_run": True, "requested": len(paths), "would_trash": len(valid),
                "trashed": 0, "failed": failed}
    trashed_paths = []
    for rel, full in valid:
        try:
            _move_to_trash(full)
            trashed_paths.append(rel)
        except Exception as e:
            failed.append({"path": rel, "error": "Could not move to Trash: %s" % e})
    return {"ok": True, "dry_run": False, "requested": len(paths), "trashed": len(trashed_paths),
            "failed": failed, "trashed_paths": trashed_paths}



# ---------------------------------------------------------------------------
# Inline Edit mode: surgical block-level text edits saved back to the HTML file.
# ---------------------------------------------------------------------------
SG_EDIT_BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "blockquote", "li"}
SG_EDIT_EXCLUDED_CLASSES = {"meta", "story-the-end", "the-end"}
SG_INLINE_ALLOWED_TAGS = {"b", "strong", "i", "em", "u", "br", "span", "a", "sub", "sup", "small", "mark", "s", "del", "ins"}
SG_INLINE_DROP_WITH_CONTENT = {"script", "style", "iframe", "object", "embed", "noscript", "template", "svg", "button"}
SG_INLINE_ALLOWED_ATTRS = {"class", "lang", "dir", "title"}


def _sg_tag_end(raw, start):
    """Offset just after the '>' that closes the tag starting at raw[start] (quote-aware)."""
    i = start
    quote = None
    n = len(raw)
    while i < n:
        c = raw[i]
        if quote:
            if c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c == ">":
            return i + 1
        i += 1
    return n


def _sg_is_edit_candidate(elem):
    if elem.tag not in SG_EDIT_BLOCK_TAGS:
        return False
    if elem.classes & SG_EDIT_EXCLUDED_CLASSES:
        return False
    p = elem.parent
    while p is not None:
        if p.tag in ("figure", "script", "style", "button"):
            return False
        p = p.parent
    return True


def _sg_has_candidate_descendant(elem):
    for ch in elem.children:
        if _sg_is_edit_candidate(ch) or _sg_has_candidate_descendant(ch):
            return True
    return False


def inline_edit_blocks(raw):
    """Editable text blocks of a story HTML file, in document order.

    A block is a p/h1-h4/blockquote/li (not .meta / .story-the-end, not inside a
    <figure>) that contains no other editable block. The reader iframe uses the
    same rule, so indexes line up between browser and disk.
    Each item: {tag, start, inner_start, inner_end, end}.
    """
    root = _parse_story_tree(raw)
    out = []

    def walk(node):
        for ch in node.children:
            if _sg_is_edit_candidate(ch) and not _sg_has_candidate_descendant(ch):
                inner_start = _sg_tag_end(raw, ch.start)
                end = ch.end if ch.end > ch.start else len(raw)
                close = raw.rfind("</", inner_start, end)
                if close != -1 and re.match(r"</\s*" + re.escape(ch.tag) + r"\s*>", raw[close:end], re.I):
                    inner_end = close
                else:
                    inner_end = end
                if inner_end < inner_start:
                    inner_end = inner_start
                out.append({
                    "tag": ch.tag,
                    "start": ch.start,
                    "inner_start": inner_start,
                    "inner_end": inner_end,
                    "end": end,
                })
                continue  # leaf block: nothing editable inside
            walk(ch)

    walk(root)
    return out


class _InlineSanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self.skip_depth = 0
        self.open_tags = []

    def _attrs(self, tag, attrs):
        bits = []
        for k, v in attrs:
            k = (k or "").lower()
            if v is None:
                continue
            if k in SG_INLINE_ALLOWED_ATTRS:
                bits.append(f' {k}="{html_mod.escape(v, quote=True)}"')
            elif k == "href" and tag == "a":
                href = v.strip()
                if re.match(r"^(javascript|data|vbscript):", href, re.I):
                    continue
                bits.append(f' href="{html_mod.escape(href, quote=True)}"')
        return "".join(bits)

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if self.skip_depth:
            if t in SG_INLINE_DROP_WITH_CONTENT:
                self.skip_depth += 1
            return
        if t in SG_INLINE_DROP_WITH_CONTENT:
            self.skip_depth = 1
            return
        if t == "br":
            self.out.append("<br>")
            return
        if t in SG_INLINE_ALLOWED_TAGS:
            self.out.append(f"<{t}{self._attrs(t, attrs)}>")
            self.open_tags.append(t)
        # Other tags (div, p, font, ...) are unwrapped: their text is kept.

    def handle_startendtag(self, tag, attrs):
        t = tag.lower()
        if self.skip_depth:
            return
        if t == "br":
            self.out.append("<br>")
        elif t in SG_INLINE_ALLOWED_TAGS:
            self.out.append(f"<{t}{self._attrs(t, attrs)}></{t}>")

    def handle_endtag(self, tag):
        t = tag.lower()
        if self.skip_depth:
            if t in SG_INLINE_DROP_WITH_CONTENT:
                self.skip_depth -= 1
            return
        if t in SG_INLINE_ALLOWED_TAGS and t != "br" and t in self.open_tags:
            # Close back to the matching open tag.
            while self.open_tags:
                top = self.open_tags.pop()
                self.out.append(f"</{top}>")
                if top == t:
                    break

    def handle_data(self, data):
        if self.skip_depth or not data:
            return
        self.out.append(html_mod.escape(data, quote=False))

    def result(self):
        while self.open_tags:
            self.out.append(f"</{self.open_tags.pop()}>")
        return "".join(self.out)


def sanitize_inline_html(fragment):
    """Keep only safe inline formatting; strip scripts, reader attributes and block markup."""
    frag = str(fragment or "")
    # Reader-injected controls must never be saved.
    frag = re.sub(r'<button\b[^>]*class="[^"]*sg-[^"]*"[^>]*>.*?</button>', "", frag, flags=re.I | re.S)
    s = _InlineSanitizer()
    try:
        s.feed(frag)
        s.close()
    except Exception:
        return html_mod.escape(re.sub(r"<[^>]*>", "", frag), quote=False)
    return s.result()


def apply_inline_edits_to_html_file(html_path, original_count, blocks):
    """Apply block edits surgically. Returns (changed, error).

    blocks: current editable blocks in document order, as
      {"index": <original index>, "changed": bool, "html": inner}  for original blocks
      {"index": None, "tag": "p", "html": inner}                    for newly split blocks
    Original blocks missing from the list were deleted in the editor.
    """
    hp = expand_path(html_path or "")
    if not hp or not os.path.isfile(hp):
        return False, "No HTML file for this story"
    raw = pathlib.Path(hp).read_text(encoding="utf-8", errors="ignore")
    orig = inline_edit_blocks(raw)
    try:
        original_count = int(original_count)
    except Exception:
        return False, "Invalid edit payload"
    if original_count != len(orig):
        return False, "The story changed on disk since Edit mode started. Cancel and try again."
    if not isinstance(blocks, list):
        return False, "Invalid edit payload"

    kept = {}
    inserts_before = {}
    seen = set()
    last_idx = -1
    anchor = 0
    for item in blocks:
        if not isinstance(item, dict):
            return False, "Invalid edit payload"
        idx = item.get("index", None)
        if idx is None:
            tag = str(item.get("tag") or "p").lower()
            if tag not in SG_EDIT_BLOCK_TAGS:
                tag = "p"
            inserts_before.setdefault(anchor, []).append(
                "<" + tag + ">" + sanitize_inline_html(item.get("html")) + "</" + tag + ">\n"
            )
            continue
        try:
            idx = int(idx)
        except Exception:
            return False, "Invalid edit payload"
        if idx < 0 or idx >= len(orig) or idx in seen or idx <= last_idx:
            return False, "Invalid edit payload"
        seen.add(idx)
        last_idx = idx
        anchor = idx + 1
        if item.get("changed"):
            kept[idx] = sanitize_inline_html(item.get("html"))

    deleted = [i for i in range(len(orig)) if i not in seen]
    if not kept and not deleted and not inserts_before:
        return False, None

    rebuilt = []
    src_cursor = 0
    for i, b in enumerate(orig):
        rebuilt.append(raw[src_cursor:b["start"]])
        if i in inserts_before:
            rebuilt.append("".join(inserts_before[i]))
        if i in seen:
            if i in kept and kept[i] != raw[b["inner_start"]:b["inner_end"]]:
                rebuilt.append(raw[b["start"]:b["inner_start"]])
                rebuilt.append(kept[i])
                rebuilt.append(raw[b["inner_end"]:b["end"]])
            else:
                rebuilt.append(raw[b["start"]:b["end"]])
        src_cursor = b["end"]
        if i == len(orig) - 1 and len(orig) in inserts_before:
            rebuilt.append("".join(inserts_before[len(orig)]))
    if not orig and 0 in inserts_before:
        rebuilt.append("".join(inserts_before[0]))
    rebuilt.append(raw[src_cursor:])
    new_raw = "".join(rebuilt)
    if new_raw == raw:
        return False, None
    pathlib.Path(hp).write_text(new_raw, encoding="utf-8")
    return True, None


class GalleryHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json_body(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def serve_file(self, abs_path, cache_control="public, max-age=3600"):
        if not os.path.isfile(abs_path):
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return
        ctype, _ = mimetypes.guess_type(abs_path)
        if not ctype:
            ctype = "application/octet-stream"
        fsize = os.path.getsize(abs_path)
        range_hdr = self.headers.get("Range")

        start = 0
        end = fsize - 1
        status = HTTPStatus.OK

        if range_hdr and range_hdr.startswith("bytes="):
            m = re.match(r"bytes=(\d*)-(\d*)", range_hdr)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), fsize - 1)
                if start <= end < fsize:
                    status = HTTPStatus.PARTIAL_CONTENT

        length = max(0, end - start + 1)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{fsize}")
        self.send_header("Cache-Control", cache_control)
        self.end_headers()

        try:
            with open(abs_path, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            return self.serve_file(os.path.join(STATIC_DIR, "index.html"), "no-cache")

        if path == "/favicon.ico":
            return self.serve_file(os.path.join(STATIC_DIR, "favicon-64.png"), "public, max-age=86400")
        if path == "/favicon.svg":
            return self.serve_file(os.path.join(STATIC_DIR, "favicon.svg"), "public, max-age=86400")
        if path == "/apple-touch-icon.png":
            return self.serve_file(os.path.join(STATIC_DIR, "apple-touch-icon.png"), "public, max-age=86400")

        m_html = re.match(r"^/story-html/([^/]+)$", path)
        if m_html:
            sid = urllib.parse.unquote(m_html.group(1))
            db = load_db()
            for s in db.get("stories", []):
                if s["id"] == sid:
                    lang = requested_html_lang(parsed.query)
                    if lang == "en" and tenglish_html_file(s):
                        rendered = render_editable_html(s, tenglish_html_file(s), lang="en")
                    else:
                        rendered = render_editable_html(s)
                    if rendered is not None:
                        rendered = inject_serif_reader_style(rendered)
                    if rendered is None:
                        return self.send_error(HTTPStatus.NOT_FOUND, "HTML file not found")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(rendered)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(rendered)
                    return
            return self.send_error(HTTPStatus.NOT_FOUND, "Story not found")

        if path.startswith("/static/"):
            rel = path[len("/static/"):].lstrip("/")
            target = os.path.abspath(os.path.join(STATIC_DIR, rel))
            if not target.startswith(os.path.abspath(STATIC_DIR)):
                return self.send_error(HTTPStatus.FORBIDDEN)
            return self.serve_file(target, "no-cache")

        if path.startswith("/local-file/"):
            decoded = urllib.parse.unquote(path[len("/local-file"):])
            abs_p = os.path.abspath(decoded)
            return self.serve_file(abs_p)

        if path == "/api/downloads/images":
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                return self.send_json(downloads_list_images((qs.get("folder") or ["all"])[0], (qs.get("sort") or ["newest"])[0]))
            except ValueError as e:
                return self.send_json({"error": str(e)}, status=400)

        if path == "/api/downloads/file":
            qs = urllib.parse.parse_qs(parsed.query)
            res = downloads_file((qs.get("path") or [""])[0], preview=(qs.get("preview") or ["1"])[0] != "0")
            if not res:
                return self.send_json({"error": "File is not an image inside Downloads"}, status=404 if not (qs.get("path") or [""])[0] else 403)
            fpath, ctype = res
            try:
                with open(fpath, "rb") as f:
                    data = f.read()
            except OSError:
                return self.send_error(HTTPStatus.NOT_FOUND)
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "private, max-age=600")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return

        if path == "/api/web-photos/sources":
            return self.send_json({"sources": [{"id": s[0], "label": s[1], "short": s[2]} for s in WEB_SOURCES]})

        if path == "/api/web-photos/proxy":
            qs = urllib.parse.parse_qs(parsed.query)
            url = (qs.get("url") or [""])[0]
            try:
                data, ctype = web_photos_proxy(url)
            except WebFetchError as e:
                return self.send_json({"error": str(e)}, status=403 if e.blocked else 502)
            except Exception as e:
                return self.send_json({"error": str(e)}, status=502)
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "private, max-age=3600")
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return

        if path == "/api/apple-photos/albums":
            return self.send_json({"albums": list_apple_photos_albums()})

        if path == "/api/apple-photos/album":
            qs = urllib.parse.parse_qs(parsed.query)
            album = (qs.get("name") or [""])[0]
            def _int_param(key, default):
                try:
                    return int((qs.get(key) or [str(default)])[0])
                except (TypeError, ValueError):
                    return default
            # No params at all -> legacy "whole album" behaviour; otherwise paginate (default 24).
            if "limit" not in qs and "offset" not in qs:
                limit = 0
            else:
                limit = _int_param("limit", AP_PAGE_SIZE)
            offset = max(0, _int_param("offset", 0))
            refresh = (qs.get("refresh") or ["0"])[0] in ("1", "true", "yes")
            page = get_apple_photos_album_page(album, offset=offset, limit=limit, force_refresh=refresh)
            return self.send_json(page)

        if path == "/api/stories":
            db = load_db()
            stories = [serialize_story(s) for s in db.get("stories", [])]
            return self.send_json({"stories": stories})

        return self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/web-photos/search":
            try:
                body = self.read_json_body()
            except Exception:
                body = {}
            try:
                res = web_photos_search(body.get("query", ""), body.get("sources"), body.get("limit", WEB_DEFAULT_LIMIT))
                return self.send_json(res)
            except ValueError as e:
                return self.send_json({"error": str(e)}, status=400)
            except Exception as e:
                return self.send_json({"error": f"Web search failed: {e}"}, status=500)

        if path == "/api/web-photos/import":
            try:
                body = self.read_json_body()
            except Exception:
                body = {}
            try:
                res = web_photos_import(body.get("album", ""), body.get("urls") or [], dry_run=bool(body.get("dry_run")))
                return self.send_json(res)
            except ValueError as e:
                return self.send_json({"error": str(e)}, status=400)
            except Exception as e:
                return self.send_json({"error": f"Import failed: {e}"}, status=500)

        if path == "/api/downloads/import":
            try:
                body = self.read_json_body()
            except Exception:
                body = {}
            try:
                res = downloads_import(body.get("album", ""), body.get("paths") or [],
                                       move_to_trash=body.get("move_to_trash") is True,
                                       dry_run=bool(body.get("dry_run")))
                return self.send_json(res)
            except ValueError as e:
                return self.send_json({"error": str(e)}, status=400)
            except Exception as e:
                return self.send_json({"error": f"Import failed: {e}"}, status=500)

        if path == "/api/downloads/trash":
            try:
                body = self.read_json_body()
            except Exception:
                body = {}
            try:
                if not isinstance(body, dict):
                    raise ValueError("Invalid request")
                res = downloads_trash(body.get("paths"), dry_run=body.get("dry_run") is True)
                return self.send_json(res)
            except ValueError as e:
                return self.send_json({"error": str(e)}, status=400)
            except Exception as e:
                return self.send_json({"error": f"Move to Trash failed: {e}"}, status=500)

        if path == "/api/sync-library":
            added = sync_story.scan_library()
            db = load_db()
            stories = [serialize_story(s) for s in db.get("stories", [])]
            return self.send_json({"added": added, "added_count": len(added), "stories": stories})

        if path == "/api/upload":
            qs = urllib.parse.parse_qs(parsed.query)
            kind = qs.get("kind", ["story"])[0]
            raw_name = urllib.parse.unquote(self.headers.get("X-Filename", "file.bin"))
            safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(raw_name)) or "file"
            dest_dir = UPLOAD_COVERS if kind == "cover" else (UPLOAD_GALLERY if kind == "gallery" else UPLOAD_STORIES)
            os.makedirs(dest_dir, exist_ok=True)
            unique = f"{int(time.time())}_{uuid.uuid4().hex[:6]}_{safe_name}"
            dest_path = os.path.join(dest_dir, unique)
            length = int(self.headers.get("Content-Length", "0"))
            with open(dest_path, "wb") as f:
                remaining = length
                while remaining > 0:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        break
                    f.write(chunk)
                    remaining -= len(chunk)
            return self.send_json({"path": dest_path, "url": file_to_url(dest_path), "filename": safe_name})

        if path == "/api/pick-file":
            body = self.read_json_body()
            kind = body.get("kind", "story")
            multi = bool(body.get("multiple", False))
            if kind in ("cover", "gallery"):
                prompt = "Choose photos" if multi else "Choose a cover photo"
                types = '{"public.image"}'
            elif kind == "pdf":
                prompt = "Choose a PDF story file"
                types = '{"com.adobe.pdf"}'
            elif kind == "html":
                prompt = "Choose an HTML story file"
                types = '{"public.html"}'
            else:
                prompt = "Choose a PDF or HTML story file"
                types = '{"com.adobe.pdf", "public.html"}'

            if multi:
                script = (
                    f'set chosen to choose file with prompt "{prompt}" of type {types} with multiple selections allowed\n'
                    'set out to ""\n'
                    'repeat with f in chosen\n'
                    '  set out to out & (POSIX path of f) & linefeed\n'
                    'end repeat\n'
                    'return out'
                )
            else:
                script = f'POSIX path of (choose file with prompt "{prompt}" of type {types})'

            try:
                res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=120)
                if res.returncode != 0:
                    return self.send_json({"canceled": True, "path": "", "paths": []})
                if multi:
                    paths = [p.strip() for p in res.stdout.splitlines() if p.strip()]
                    return self.send_json({"canceled": False, "items": [{"path": p, "url": file_to_url(p)} for p in paths]})
                picked = res.stdout.strip()
                return self.send_json({"canceled": False, "path": picked, "url": file_to_url(picked)})
            except Exception as e:
                return self.send_json({"canceled": True, "error": str(e)}, status=500)

        if path == "/api/reveal":
            body = self.read_json_body()
            target = expand_path(body.get("path", ""))
            if target and os.path.exists(target):
                subprocess.Popen(["open", "-R", target])
                return self.send_json({"ok": True})
            return self.send_json({"ok": False, "error": "File not found"}, status=404)

        if path == "/api/stories":
            body = self.read_json_body()
            title = (body.get("title") or "").strip()
            if not title:
                return self.send_json({"error": "Title is required"}, status=400)
            pdf_p = expand_path(body.get("pdf_path", ""))
            html_p = expand_path(body.get("html_path", ""))
            cover_p = expand_path(body.get("cover_path", ""))
            gpaths = [expand_path(p) for p in (body.get("gallery_paths") or []) if p]
            if not pdf_p and not html_p:
                return self.send_json({"error": "Please link or upload at least one PDF or HTML story file."}, status=400)
            tags = body.get("tags", [])
            if isinstance(tags, str):
                tags = [t.strip() for t in tags.split(",") if t.strip()]
            item = {
                "id": uuid.uuid4().hex[:10],
                "title": title,
                "actress": (body.get("actress") or "").strip(),
                "album": (body.get("album") or "My Stories").strip(),
                "tags": tags,
                "cover_path": cover_p,
                "gallery_paths": gpaths,
                "pdf_path": pdf_p,
                "html_path": html_p,
                "notes": (body.get("notes") or "").strip(),
                "favorite": bool(body.get("favorite", False)),
                "status": body.get("status") or "unread",
                "created_at": int(time.time()),
                "last_opened": 0,
                "open_count": 0,
            }
            if "actresses" in body and body["actresses"] is not None:
                values = body["actresses"]
                if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
                    return self.send_json({"error": "Actresses must be a list of names"}, status=400)
                item["actresses"] = list(dict.fromkeys(v.strip() for v in values if v.strip()))
            else:
                item["actresses"] = [item["actress"]] if item["actress"] else []
            db = load_db()
            db["stories"].insert(0, item)
            save_db(db)
            return self.send_json({"story": serialize_story(item)}, status=201)

        m_img = re.match(r"^/api/stories/([^/]+)/html-images/(add|remove|undo|redistribute)$", path)
        if m_img:
            sid, action = urllib.parse.unquote(m_img.group(1)), m_img.group(2)
            body = self.read_json_body()
            edit_lang = requested_html_lang(parsed.query)
            db = load_db()
            for s in db.get("stories", []):
                if s["id"] == sid:
                    edit_hp = editable_html_path(s, edit_lang)
                    if action == "redistribute":
                        hp_exp = expand_path(edit_hp or "")
                        if not hp_exp or not os.path.isfile(hp_exp):
                            return self.send_json({"error": "No HTML file for this story"}, status=400)
                        undo_id = uuid.uuid4().hex[:12]
                        prev_html = pathlib.Path(hp_exp).read_text(encoding="utf-8", errors="ignore")
                        PHOTO_UNDO_STACK[undo_id] = {
                            "story_id": sid,
                            "html_path": hp_exp,
                            "html_raw": prev_html,
                            "gallery_paths": list(s.get("gallery_paths") or []),
                            "cover_path": s.get("cover_path", ""),
                            "target": "",
                        }
                        PHOTO_UNDO_ORDER.append(undo_id)
                        while len(PHOTO_UNDO_ORDER) > 60:
                            old_uid = PHOTO_UNDO_ORDER.pop(0)
                            PHOTO_UNDO_STACK.pop(old_uid, None)
                        count = redistribute_images_in_html_file(hp_exp)
                        return self.send_json({"story": serialize_story(s), "count": count, "undo_id": undo_id})

                    if action == "undo":
                        uid = (body.get("undo_id") or "").strip()
                        fallback_path = (body.get("path") or "").strip()
                        snap = PHOTO_UNDO_STACK.pop(uid, None) if uid else None
                        if snap and snap.get("story_id") == sid:
                            hp = snap.get("html_path") or ""
                            if hp and snap.get("html_raw") is not None:
                                pathlib.Path(hp).write_text(snap["html_raw"], encoding="utf-8")
                            s["gallery_paths"] = list(snap.get("gallery_paths") or [])
                            s["cover_path"] = snap.get("cover_path", s.get("cover_path", ""))
                            s["updated_at"] = int(time.time())
                            save_db(db)
                            return self.send_json({"story": serialize_story(s), "restored": True})
                        if fallback_path:
                            if edit_hp:
                                add_images_to_html_file(edit_hp, [fallback_path])
                            g = list(s.get("gallery_paths") or [])
                            if fallback_path not in g:
                                g.append(fallback_path)
                            s["gallery_paths"] = g
                            s["updated_at"] = int(time.time())
                            save_db(db)
                            return self.send_json({"story": serialize_story(s), "restored": True})
                        return self.send_json({"error": "Nothing to undo"}, status=404)

                    if action == "remove":
                        target = (body.get("path") or "").strip()
                        undo_id = uuid.uuid4().hex[:12]
                        hp_exp = expand_path(edit_hp or "")
                        prev_html = None
                        if hp_exp and os.path.isfile(hp_exp):
                            prev_html = pathlib.Path(hp_exp).read_text(encoding="utf-8", errors="ignore")
                        PHOTO_UNDO_STACK[undo_id] = {
                            "story_id": sid,
                            "html_path": hp_exp,
                            "html_raw": prev_html,
                            "gallery_paths": list(s.get("gallery_paths") or []),
                            "cover_path": s.get("cover_path", ""),
                            "target": target,
                        }
                        PHOTO_UNDO_ORDER.append(undo_id)
                        while len(PHOTO_UNDO_ORDER) > 60:
                            old_uid = PHOTO_UNDO_ORDER.pop(0)
                            PHOTO_UNDO_STACK.pop(old_uid, None)
                        removed_html = False
                        if edit_hp:
                            removed_html = remove_image_from_html_file(edit_hp, target)
                        target_norm = normalize_img_key(target)
                        target_base = os.path.basename(target_norm) if target_norm and not target_norm.startswith(("http://", "https://")) else ""
                        new_gallery = []
                        for gp in (s.get("gallery_paths") or []):
                            gn = normalize_img_key(gp)
                            same = (gn == target_norm) or (target_base and not gn.startswith(("http://", "https://")) and os.path.basename(gn) == target_base)
                            if not same:
                                new_gallery.append(gp)
                        s["gallery_paths"] = new_gallery
                        cov_norm = normalize_img_key(s.get("cover_path") or "")
                        if cov_norm == target_norm or (target_base and not cov_norm.startswith(("http://", "https://")) and os.path.basename(cov_norm) == target_base):
                            s["cover_path"] = new_gallery[0] if new_gallery else ""
                        save_db(db)
                        return self.send_json({"story": serialize_story(s), "removed_from_html": removed_html, "undo_id": undo_id})
                    else:
                        raw_paths = body.get("paths") or []
                        saved_paths = [copy_photo_to_story_library(p, s) for p in raw_paths if p]
                        added_html = 0
                        if edit_hp and saved_paths:
                            added_html = add_images_to_html_file(edit_hp, saved_paths)
                        existing = list(s.get("gallery_paths") or [])
                        for sp in saved_paths:
                            if sp not in existing:
                                existing.append(sp)
                        s["gallery_paths"] = existing
                        if not s.get("cover_path") and existing:
                            s["cover_path"] = existing[0]
                        save_db(db)
                        return self.send_json({"story": serialize_story(s), "added_to_html": added_html})
            return self.send_json({"error": "Not found"}, 404)

        m_blk = re.match(r"^/api/stories/([^/]+)/html-blocks/remove$", path)
        if m_blk:
            sid = urllib.parse.unquote(m_blk.group(1))
            body = self.read_json_body()
            edit_lang = requested_html_lang(parsed.query)
            db = load_db()
            for s in db.get("stories", []):
                if s["id"] == sid:
                    removed = False
                    edit_hp = editable_html_path(s, edit_lang)
                    undo_id = push_text_undo(sid, edit_hp, "section") if edit_hp else ""
                    if edit_hp:
                        removed = remove_block_from_html_file(
                            edit_hp,
                            block_id=str(body.get("block_id") or ""),
                            block_index=int(body.get("block_index", -1)),
                        )
                    if not removed:
                        drop_text_undo(undo_id)
                        undo_id = ""
                    return self.send_json({"story": serialize_story(s), "removed": bool(removed), "undo_id": undo_id})
            return self.send_json({"error": "Not found"}, status=404)

        m_txt = re.match(r"^/api/stories/([^/]+)/html-text/remove$", path)
        if m_txt:
            sid = urllib.parse.unquote(m_txt.group(1))
            body = self.read_json_body()
            edit_lang = requested_html_lang(parsed.query)
            selected = str(body.get("text") or "")
            db = load_db()
            for s in db.get("stories", []):
                if s["id"] == sid:
                    removed = False
                    undo_id = ""
                    edit_hp = editable_html_path(s, edit_lang)
                    if edit_hp and selected.strip():
                        undo_id = push_text_undo(sid, edit_hp, "text")
                        removed = remove_text_from_html_file(edit_hp, selected)
                    if not removed:
                        drop_text_undo(undo_id)
                        undo_id = ""
                    return self.send_json({"story": serialize_story(s), "removed": bool(removed), "undo_id": undo_id})

        m_txt_undo = re.match(r"^/api/stories/([^/]+)/html-text/undo$", path)
        if m_txt_undo:
            sid = urllib.parse.unquote(m_txt_undo.group(1))
            body = self.read_json_body()
            uid = str(body.get("undo_id") or "").strip()
            db = load_db()
            for s in db.get("stories", []):
                if s["id"] == sid:
                    snap = TEXT_UNDO_STACK.get(uid) if uid else None
                    if not snap:
                        # No id (or snapshot already used): fall back to the most recent
                        # text/section removal snapshot for this story.
                        for cand in reversed(TEXT_UNDO_ORDER):
                            if TEXT_UNDO_STACK.get(cand, {}).get("story_id") == sid:
                                snap = TEXT_UNDO_STACK[cand]
                                uid = cand
                                break
                    if not snap or snap.get("story_id") != sid:
                        return self.send_json({"error": "Nothing to undo"}, status=404)
                    drop_text_undo(uid)
                    hp = snap.get("html_path") or ""
                    if hp and snap.get("html_raw") is not None:
                        pathlib.Path(hp).write_text(snap["html_raw"], encoding="utf-8")
                    s["updated_at"] = int(time.time())
                    save_db(db)
                    return self.send_json({"story": serialize_story(s), "restored": True, "kind": snap.get("kind", "text")})
            return self.send_json({"error": "Not found"}, status=404)
            return self.send_json({"error": "Not found"}, status=404)

        m_inline = re.match(r"^/api/(?:stories|story)/([^/]+)/inline-edit$", path)
        if m_inline:
            sid = urllib.parse.unquote(m_inline.group(1))
            body = self.read_json_body()
            edit_lang = requested_html_lang(parsed.query)
            db = load_db()
            for s in db.get("stories", []):
                if s["id"] == sid:
                    edit_hp = editable_html_path(s, edit_lang)
                    if edit_lang == "en" and not tenglish_html_file(s):
                        return self.send_json({"error": "This story has no English version"}, status=400)
                    if not edit_hp:
                        return self.send_json({"error": "No HTML file for this story"}, status=400)
                    undo_id = push_text_undo(sid, edit_hp, "inline-edit")
                    try:
                        changed, err = apply_inline_edits_to_html_file(
                            edit_hp, body.get("original_count"), body.get("blocks")
                        )
                    except Exception:
                        changed, err = False, "Could not save edits"
                    if err or not changed:
                        drop_text_undo(undo_id)
                        undo_id = ""
                    if err:
                        return self.send_json({"error": err, "changed": False}, status=409)
                    if changed:
                        s["updated_at"] = int(time.time())
                        save_db(db)
                    return self.send_json({"story": serialize_story(s), "changed": bool(changed), "undo_id": undo_id})
            return self.send_json({"error": "Not found"}, status=404)

        m = re.match(r"^/api/stories/([^/]+)/opened$", path)
        if m:
            sid = m.group(1)
            db = load_db()
            for s in db["stories"]:
                if s["id"] == sid:
                    s["last_opened"] = int(time.time())
                    s["open_count"] = int(s.get("open_count", 0)) + 1
                    if s.get("status") == "unread":
                        s["status"] = "reading"
                    save_db(db)
                    return self.send_json({"story": serialize_story(s)})
            return self.send_json({"error": "Not found"}, status=404)

        return self.send_error(HTTPStatus.NOT_FOUND)

    def do_PUT(self):
        parsed = urllib.parse.urlparse(self.path)
        m = re.match(r"^/api/stories/([^/]+)$", parsed.path)
        if not m:
            return self.send_error(HTTPStatus.NOT_FOUND)
        sid = m.group(1)
        body = self.read_json_body()
        if body.get("actresses") is not None:
            values = body["actresses"]
            if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
                return self.send_json({"error": "Actresses must be a list of names"}, status=400)
        db = load_db()
        for s in db["stories"]:
            if s["id"] == sid:
                previous_actress = str(s.get("actress") or "").strip()
                for k in ("title", "actress", "album", "notes", "status"):
                    if k in body and body[k] is not None:
                        s[k] = str(body[k]).strip()
                current_actress = str(s.get("actress") or "").strip()
                if body.get("actresses") is not None:
                    s["actresses"] = list(dict.fromkeys(v.strip() for v in body["actresses"] if v.strip()))
                elif previous_actress != current_actress:
                    current_list = s.get("actresses") or []
                    if len(current_list) <= 1:
                        s["actresses"] = [current_actress] if current_actress else []
                if "backlog" in body:
                    s["backlog"] = bool(body["backlog"])
                if "favorite" in body:
                    s["favorite"] = bool(body["favorite"])
                if "tags" in body:
                    tags = body["tags"]
                    if isinstance(tags, str):
                        tags = [t.strip() for t in tags.split(",") if t.strip()]
                    s["tags"] = tags
                if "gallery_paths" in body:
                    s["gallery_paths"] = [expand_path(p) for p in (body.get("gallery_paths") or []) if p]
                for pk in ("cover_path", "pdf_path", "html_path"):
                    if pk in body:
                        s[pk] = expand_path(body[pk]) if body[pk] else ""
                save_db(db)
                return self.send_json({"story": serialize_story(s)})
        return self.send_json({"error": "Not found"}, status=404)

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        m = re.match(r"^/api/stories/([^/]+)$", parsed.path)
        if not m:
            return self.send_error(HTTPStatus.NOT_FOUND)
        sid = m.group(1)
        db = load_db()
        before = len(db["stories"])
        db["stories"] = [s for s in db["stories"] if s["id"] != sid]
        if len(db["stories"]) == before:
            return self.send_json({"error": "Not found"}, status=404)
        save_db(db)
        return self.send_json({"deleted": sid})


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(UPLOAD_COVERS, exist_ok=True)
    os.makedirs(UPLOAD_STORIES, exist_ok=True)
    os.makedirs(UPLOAD_GALLERY, exist_ok=True)
    load_db()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), GalleryHandler)
    print(f"Story Gallery running at http://127.0.0.1:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
