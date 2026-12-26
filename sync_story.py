#!/usr/bin/env python3
"""
Helper to register a compiled Telugu PDF/HTML story into ~/story-gallery/data/stories.json
and scan ~/StoryLibrary/ for any new unindexed stories.
"""
import argparse
import glob
import json
import os
import re
import time
import uuid

HOME = os.path.expanduser("~")
STORY_LIBRARY = os.path.join(HOME, "StoryLibrary")
DB_PATH = os.path.join(HOME, "story-gallery", "data", "stories.json")


def load_db():
    if not os.path.exists(DB_PATH):
        return {"stories": []}
    with open(DB_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_db(data):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    tmp = DB_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, DB_PATH)


def extract_gallery_from_src(src_path, limit=24):
    if not src_path or not os.path.exists(src_path):
        return []
    txt = open(src_path, errors="ignore").read()
    imgs, seen = [], set()
    for p in re.findall(r"!\[\]\(([^)]+)\)", txt):
        if p not in seen and os.path.exists(p):
            seen.add(p)
            imgs.append(p)
            if len(imgs) >= limit:
                break
    return imgs


def scan_library():
    """Scan ~/StoryLibrary/Actresses/*, Collections/*, and Inbox/ for unindexed PDF/HTML files."""
    db = load_db()
    existing_paths = set()
    for s in db["stories"]:
        if s.get("pdf_path"):
            existing_paths.add(os.path.abspath(s["pdf_path"]))
        if s.get("html_path"):
            existing_paths.add(os.path.abspath(s["html_path"]))
        # Alternate-language HTML (e.g. the Tenglish version behind the English | Telugu
        # toggle) belongs to an existing story and must not be imported as a new one.
        if s.get("tenglish_html_path"):
            existing_paths.add(os.path.abspath(os.path.expanduser(s["tenglish_html_path"])))

    added = []
    now = int(time.time())

    # 1. Scan Actresses/<Name>/pdf/*.pdf and html/*.html
    actress_root = os.path.join(STORY_LIBRARY, "Actresses")
    if os.path.isdir(actress_root):
        for folder in sorted(os.listdir(actress_root)):
            fdir = os.path.join(actress_root, folder)
            if not os.path.isdir(fdir):
                continue
            actress_name = folder.replace("_", " ")
            # Find default cover from covers/ or gallery/
            covers = sorted(glob.glob(os.path.join(fdir, "covers", "*")))
            gals = sorted(glob.glob(os.path.join(fdir, "gallery", "*")))
            default_cover = covers[0] if covers else (gals[0] if gals else "")

            for sub, key, album_default in [("pdf", "pdf_path", "Library PDFs"), ("html", "html_path", "Library HTML")]:
                sdir = os.path.join(fdir, sub)
                if not os.path.isdir(sdir):
                    continue
                for fpath in sorted(glob.glob(os.path.join(sdir, f"*.{sub}"))):
                    ap = os.path.abspath(fpath)
                    if ap in existing_paths:
                        continue
                    base = os.path.splitext(os.path.basename(ap))[0].replace("_", " ")
                    item = {
                        "id": uuid.uuid4().hex[:10],
                        "title": base,
                        "actress": actress_name,
                        "album": "Telugu PDFs" if "telugu" in base.lower() else album_default,
                        "tags": [sub.upper(), actress_name],
                        "cover_path": default_cover,
                        "gallery_paths": gals[:24],
                        "pdf_path": ap if key == "pdf_path" else "",
                        "html_path": ap if key == "html_path" else "",
                        "notes": f"Auto-imported from ~/StoryLibrary/Actresses/{folder}/{sub}/",
                        "favorite": False,
                        "status": "unread",
                        "created_at": now,
                        "last_opened": 0,
                        "open_count": 0,
                    }
                    db["stories"].insert(0, item)
                    existing_paths.add(ap)
                    added.append(item["title"])

    # 2. Scan Collections/* and Inbox/
    extra_dirs = []
    col_root = os.path.join(STORY_LIBRARY, "Collections")
    if os.path.isdir(col_root):
        for sub in sorted(os.listdir(col_root)):
            p = os.path.join(col_root, sub)
            if os.path.isdir(p):
                extra_dirs.append((p, sub.replace("_", " ")))
    inbox = os.path.join(STORY_LIBRARY, "Inbox")
    if os.path.isdir(inbox):
        extra_dirs.append((inbox, "Inbox"))

    for dpath, album in extra_dirs:
        for ext, key in [("*.pdf", "pdf_path"), ("*.html", "html_path"), ("*.htm", "html_path")]:
            for fpath in sorted(glob.glob(os.path.join(dpath, ext))):
                ap = os.path.abspath(fpath)
                if ap in existing_paths:
                    continue
                base = os.path.splitext(os.path.basename(ap))[0].replace("_", " ")
                item = {
                    "id": uuid.uuid4().hex[:10],
                    "title": base,
                    "actress": "",
                    "album": album,
                    "tags": ["PDF" if key == "pdf_path" else "HTML", album],
                    "cover_path": "",
                    "gallery_paths": [],
                    "pdf_path": ap if key == "pdf_path" else "",
                    "html_path": ap if key == "html_path" else "",
                    "notes": f"Auto-imported from {album}",
                    "favorite": False,
                    "status": "unread",
                    "created_at": now,
                    "last_opened": 0,
                    "open_count": 0,
                }
                db["stories"].insert(0, item)
                existing_paths.add(ap)
                added.append(item["title"])

    if added:
        save_db(db)
    return added


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--scan", action="store_true", help="Scan ~/StoryLibrary for new stories")
    p.add_argument("--title")
    p.add_argument("--actress", default="")
    p.add_argument("--album", default="Telugu PDFs")
    p.add_argument("--pdf", default="")
    p.add_argument("--html", default="")
    p.add_argument("--cover", default="")
    p.add_argument("--src", default="", help="Optional *_src.txt to extract cover & gallery images")
    p.add_argument("--notes", default="")
    args = p.parse_args()

    if args.scan:
        added = scan_library()
        print(json.dumps({"added_count": len(added), "added": added}, ensure_ascii=False))
        return

    if not args.title or (not args.pdf and not args.html):
        print("Provide --scan or --title with --pdf/--html")
        return

    gallery = extract_gallery_from_src(args.src, 24) if args.src else []
    cover = os.path.abspath(os.path.expanduser(args.cover)) if args.cover else (gallery[0] if gallery else "")
    pdf_p = os.path.abspath(os.path.expanduser(args.pdf)) if args.pdf else ""
    html_p = os.path.abspath(os.path.expanduser(args.html)) if args.html else ""

    db = load_db()
    item = {
        "id": uuid.uuid4().hex[:10],
        "title": args.title,
        "actress": args.actress,
        "album": args.album,
        "tags": ["Telugu", "PDF"] if pdf_p else ["HTML"],
        "cover_path": cover,
        "gallery_paths": gallery,
        "pdf_path": pdf_p,
        "html_path": html_p,
        "notes": args.notes,
        "favorite": False,
        "status": "unread",
        "created_at": int(time.time()),
        "last_opened": 0,
        "open_count": 0,
    }
    db["stories"].insert(0, item)
    save_db(db)
    print(f"Registered '{args.title}' with {len(gallery)} gallery photos.")


if __name__ == "__main__":
    main()
