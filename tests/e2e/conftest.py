"""Isolated Story Gallery server + fixture library for Playwright E2E tests.

Every test session launches its own ``server.py`` on a free port (never 8765)
with a temporary data dir, uploads dir, story library dir and HOME, all created
under a temp directory and deleted on teardown. The real
``data/stories.json``, ``uploads/`` and ``~/StoryLibrary`` are never read or
written by the tests.
"""
import hashlib
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import zlib

import pytest

APP_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SERVER_PY = os.path.join(APP_DIR, "server.py")
LIVE_PORT = 8765
PREFERRED_PORT = 18765

# Real paths that must stay untouched (only hashed read-only for the guard).
REAL_PATHS = [
    os.path.join(APP_DIR, "data"),
    os.path.join(APP_DIR, "uploads"),
    os.path.expanduser("~/StoryLibrary"),
]


def _png_bytes(width, height, rgb):
    """Minimal solid-colour PNG encoder (stdlib only)."""
    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def _tree_fingerprint(path):
    """Hash of names, sizes, mtimes and contents under a path (read-only)."""
    h = hashlib.sha256()
    if not os.path.exists(path):
        return "missing"
    entries = []
    if os.path.isfile(path):
        entries.append(path)
    else:
        for root, dirs, files in os.walk(path):
            dirs.sort()
            for name in sorted(files):
                entries.append(os.path.join(root, name))
    for p in entries:
        try:
            st = os.lstat(p)
            h.update(f"{p}|{st.st_size}|{st.st_mtime_ns}\n".encode())
            if os.path.isfile(p) and not os.path.islink(p) and st.st_size < 50_000_000:
                with open(p, "rb") as f:
                    h.update(hashlib.sha256(f.read()).digest())
        except OSError as e:
            h.update(f"{p}|err|{e}\n".encode())
    return h.hexdigest()


def _free_port(preferred):
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("no free port")


# Fixture stories -----------------------------------------------------------------

ACTIVE_STORIES = [
    # id, title, actress, language, status
    ("fx-ananya", "Ananya — Moonlit Terrace", "Ananya", "Telugu", "unread"),
    ("fx-kavya", "Kavya — Riverside Letters", "Kavya", "English", "reading"),
    ("fx-meera", "Meera — Garden of Stars", "Meera", "Hindi", "finished"),
    ("fx-priya", "Priya — Lantern Festival", "Priya", "Telugu", "unread"),
    ("fx-zoya", "Zoya — Desert Caravan", "Zoya", "English", "unread"),
]
BACKLOG_STORY = ("fx-backlog", "Old Archive Volume", "Tara", "English", "unread")

PARAGRAPHS = 12
PHOTO_COUNT = 4
COLORS = [(220, 60, 60), (60, 160, 80), (60, 90, 220), (230, 190, 40), (160, 60, 200), (40, 190, 200)]


def _story_html(title, actress, img_names, crowded):
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="UTF-8" />',
        f"<title>{title}</title>",
        "<style>body{font-family:serif;max-width:760px;margin:auto;padding:20px} img{max-width:100%}</style>",
        "</head><body><article>",
        f'<header class="story-header"><h1>{actress}</h1><h2>{title}</h2></header>',
    ]
    if crowded:
        # All photos crowded into the very first paragraph (the skew the
        # Redistribute feature is meant to fix).
        for n in img_names:
            parts.append(f'<figure class="story-gallery-photo"><img src="images/{n}" alt="{n}" /></figure>')
    for i in range(1, PARAGRAPHS + 1):
        parts.append(f"<p>Paragraph {i} of {title}. " + ("Story text goes here. " * 6) + "</p>")
        if not crowded and img_names and i % 3 == 0 and (i // 3) <= len(img_names):
            n = img_names[i // 3 - 1]
            parts.append(f'<figure class="story-gallery-photo"><img src="images/{n}" alt="{n}" /></figure>')
    parts += [
        '<div class="the-end">THE END</div>',
        '<div class="meta">Source: fixture</div>',
        "</article></body></html>",
    ]
    return "\n".join(parts) + "\n"


def build_fixture_library(root):
    """Create fixture images + HTML stories + stories.json under ``root``."""
    lib = os.path.join(root, "library")
    data_dir = os.path.join(root, "data")
    os.makedirs(data_dir, exist_ok=True)
    stories = []
    now = 1_700_000_000
    all_defs = [(d, False) for d in ACTIVE_STORIES] + [(BACKLOG_STORY, True)]
    for idx, ((sid, title, actress, language, status), backlog) in enumerate(all_defs):
        sdir = os.path.join(lib, "Actresses", actress)
        img_dir = os.path.join(sdir, "html", "images")
        os.makedirs(img_dir, exist_ok=True)
        os.makedirs(os.path.join(sdir, "covers"), exist_ok=True)
        n_photos = PHOTO_COUNT if sid != "fx-backlog" else 1
        names = []
        for k in range(n_photos):
            name = f"{sid}-photo-{k + 1}.png"
            with open(os.path.join(img_dir, name), "wb") as f:
                f.write(_png_bytes(120 + 10 * k, 160, COLORS[(idx + k) % len(COLORS)]))
            names.append(name)
        cover = os.path.join(sdir, "covers", f"{sid}-cover.png")
        with open(cover, "wb") as f:
            f.write(_png_bytes(200, 300, COLORS[idx % len(COLORS)]))
        html_path = os.path.join(sdir, "html", f"{sid}.html")
        # fx-ananya is the crowded story used by the redistribution tests.
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(_story_html(title, actress, names, crowded=(sid in ("fx-ananya", "fx-kavya"))))
        story = {
            "id": sid,
            "title": title,
            "actress": actress,
            "album": "Fixture Album",
            "cover_path": cover,
            "gallery_paths": [os.path.join(img_dir, n) for n in names],
            "pdf_path": "",
            "html_path": html_path,
            "tags": ["fixture", language.lower()],
            "status": status,
            "notes": "",
            "favorite": sid == "fx-meera",
            "language": language,
            "created_at": now + idx,
            "updated_at": now + idx,
            "last_opened": 0,
        }
        if backlog:
            story["backlog"] = True
        stories.append(story)
    with open(os.path.join(data_dir, "stories.json"), "w", encoding="utf-8") as f:
        json.dump({"stories": stories}, f, ensure_ascii=False, indent=2)
    return data_dir, lib


class GalleryServer:
    def __init__(self):
        self.root = tempfile.mkdtemp(prefix="sg-e2e-")
        self.port = _free_port(PREFERRED_PORT)
        assert self.port != LIVE_PORT
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.proc = None
        self.reset_fixtures()

    @property
    def data_file(self):
        return os.path.join(self.root, "data", "stories.json")

    def reset_fixtures(self):
        for sub in ("data", "library", "uploads"):
            shutil.rmtree(os.path.join(self.root, sub), ignore_errors=True)
        build_fixture_library(self.root)

    def story_html_path(self, sid):
        with open(self.data_file, encoding="utf-8") as f:
            db = json.load(f)
        for s in db["stories"]:
            if s["id"] == sid:
                return s["html_path"]
        raise KeyError(sid)

    def read_story_html(self, sid):
        with open(self.story_html_path(sid), encoding="utf-8") as f:
            return f.read()

    def start(self):
        env = dict(os.environ)
        env.update({
            "HOME": os.path.join(self.root, "home"),
            "STORY_GALLERY_PORT": str(self.port),
            "STORY_GALLERY_DATA_DIR": os.path.join(self.root, "data"),
            "STORY_GALLERY_UPLOADS_DIR": os.path.join(self.root, "uploads"),
            "STORY_GALLERY_LIBRARY_DIR": os.path.join(self.root, "library"),
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        os.makedirs(env["HOME"], exist_ok=True)
        self.log = open(os.path.join(self.root, "server.log"), "w")
        self.proc = subprocess.Popen(
            [sys.executable, SERVER_PY], cwd=APP_DIR, env=env,
            stdout=self.log, stderr=subprocess.STDOUT,
        )
        deadline = time.time() + 20
        while time.time() < deadline:
            if self.proc.poll() is not None:
                break
            try:
                with urllib.request.urlopen(self.base_url + "/api/stories", timeout=1) as r:
                    if r.status == 200:
                        return
            except Exception:
                time.sleep(0.1)
        self.log.flush()
        with open(os.path.join(self.root, "server.log")) as f:
            log = f.read()
        raise RuntimeError(f"test server failed to start on {self.port}:\n{log}")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        try:
            self.log.close()
        except Exception:
            pass

    def cleanup(self):
        self.stop()
        shutil.rmtree(self.root, ignore_errors=True)


@pytest.fixture(scope="session", autouse=True)
def real_data_guard():
    before = {p: _tree_fingerprint(p) for p in REAL_PATHS}
    yield
    after = {p: _tree_fingerprint(p) for p in REAL_PATHS}
    # Hard check: no fixture data may ever leak into the real library/data.
    leaked = []
    real_db = os.path.join(APP_DIR, "data", "stories.json")
    if os.path.isfile(real_db):
        with open(real_db, encoding="utf-8") as f:
            if "fx-" in f.read() or "sg-e2e-" in f.read():
                leaked.append(real_db)
    lib = os.path.expanduser("~/StoryLibrary")
    for name in [d[2] for d in ACTIVE_STORIES] + [BACKLOG_STORY[2]]:
        if os.path.exists(os.path.join(lib, "Actresses", name)):
            leaked.append(os.path.join(lib, "Actresses", name))
    assert not leaked, f"E2E fixture data leaked into real data: {leaked}"
    # Soft check: the live app/user may legitimately write these while tests run,
    # so only report differences (tests themselves use a temp dir + temp HOME).
    changed = [p for p in REAL_PATHS if before[p] != after[p]]
    if changed:
        print(f"\n[guard] Note: these real paths changed during the run (live app usage "
              f"or other activity; no fixture data found): {changed}")


@pytest.fixture(scope="session")
def gallery_server():
    srv = GalleryServer()
    srv.start()
    try:
        yield srv
    finally:
        srv.cleanup()


@pytest.fixture(scope="session")
def base_url(gallery_server):
    return gallery_server.base_url


@pytest.fixture(autouse=True)
def fresh_fixtures(gallery_server):
    """Restore pristine fixture files/DB before every test."""
    gallery_server.reset_fixtures()
    yield


@pytest.fixture(autouse=True)
def page_error_tracker(page):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.errors = errors
    yield
