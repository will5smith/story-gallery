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


def render_editable_html(story):
    html_path = expand_path(story.get("html_path", ""))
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
</style>
<script id="sg-inline-script">
(function() {{
  const STORY_ID = {sid_json};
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
          const res = await fetch("/api/stories/" + encodeURIComponent(STORY_ID) + "/html-images/remove", {{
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
          const res = await fetch("/api/stories/" + encodeURIComponent(STORY_ID) + "/html-blocks/remove", {{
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
    bar.textContent = "✕ Remove Selected Text";
    document.body.appendChild(bar);
    let savedText = "";
    let savedRange = null;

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
        const left = Math.min(window.innerWidth - 200, Math.max(10, rect.left + rect.width / 2 - 90));
        bar.style.top = top + "px";
        bar.style.left = left + "px";
      }}, 15);
    }});

    document.addEventListener("mousedown", (e) => {{
      if (e.target !== bar && !bar.contains(e.target)) hideBar();
    }});

    bar.addEventListener("click", async (e) => {{
      e.preventDefault();
      e.stopPropagation();
      if (!savedText) return;
      const toRemove = savedText;
      bar.textContent = "Removing…";
      bar.disabled = true;
      try {{
        const res = await fetch("/api/stories/" + encodeURIComponent(STORY_ID) + "/html-text/remove", {{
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
      bar.textContent = "✕ Remove Selected Text";
      bar.disabled = false;
      savedText = "";
      savedRange = null;
      hideBar();
    }});
  }}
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
            db = load_db()
            db["stories"].insert(0, item)
            save_db(db)
            return self.send_json({"story": serialize_story(item)}, status=201)

        m_img = re.match(r"^/api/stories/([^/]+)/html-images/(add|remove|undo|redistribute)$", path)
        if m_img:
            sid, action = urllib.parse.unquote(m_img.group(1)), m_img.group(2)
            body = self.read_json_body()
            db = load_db()
            for s in db.get("stories", []):
                if s["id"] == sid:
                    if action == "redistribute":
                        hp_exp = expand_path(s.get("html_path") or "")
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
                            if s.get("html_path"):
                                add_images_to_html_file(s["html_path"], [fallback_path])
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
                        hp_exp = expand_path(s.get("html_path") or "")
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
                        if s.get("html_path"):
                            removed_html = remove_image_from_html_file(s["html_path"], target)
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
                        if s.get("html_path") and saved_paths:
                            added_html = add_images_to_html_file(s["html_path"], saved_paths)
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
            db = load_db()
            for s in db.get("stories", []):
                if s["id"] == sid:
                    removed = False
                    undo_id = push_text_undo(sid, s.get("html_path"), "section") if s.get("html_path") else ""
                    if s.get("html_path"):
                        removed = remove_block_from_html_file(
                            s["html_path"],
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
            selected = str(body.get("text") or "")
            db = load_db()
            for s in db.get("stories", []):
                if s["id"] == sid:
                    removed = False
                    undo_id = ""
                    if s.get("html_path") and selected.strip():
                        undo_id = push_text_undo(sid, s.get("html_path"), "text")
                        removed = remove_text_from_html_file(s["html_path"], selected)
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
        db = load_db()
        for s in db["stories"]:
            if s["id"] == sid:
                for k in ("title", "actress", "album", "notes", "status"):
                    if k in body and body[k] is not None:
                        s[k] = str(body[k]).strip()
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
