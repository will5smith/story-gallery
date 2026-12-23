#!/usr/bin/env python3
"""Automated checks for sprinkling added photos and size-aware figure markup."""
import os
import pathlib
import re
import struct
import tempfile
import unittest
import zlib

import server


def write_png(path, width, height):
    def chunk(tag, data):
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")
    pathlib.Path(path).write_bytes(raw)


def write_gif(path, width, height):
    header = b"GIF89a" + struct.pack("<HH", width, height) + b"\x00\x00\x00;"
    pathlib.Path(path).write_bytes(header)


def write_jpeg(path, width, height):
    # SOI + SOF0 with the requested size. Enough for header parsing.
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    pathlib.Path(path).write_bytes(b"\xff\xd8" + sof + b"\xff\xd9")


def write_webp_vp8x(path, width, height):
    payload = b"\x00\x00\x00\x00" + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    chunk = b"VP8X" + struct.pack("<I", len(payload)) + payload
    riff_size = 4 + len(chunk)
    data = b"RIFF" + struct.pack("<I", riff_size) + b"WEBP" + chunk
    pathlib.Path(path).write_bytes(data)


def figure_positions(html):
    return [m.start() for m in re.finditer(r'<figure class="story-added-photo', html)]


PARAGRAPH_STORY = """<!DOCTYPE html>
<html>
<head><title>River Story</title></head>
<body>
  <h1>The River Road</h1>
  <p class="byline">A short tale</p>
  <p>Paragraph one opens the journey beside the water.</p>
  <p>Paragraph two follows the bend in the road.</p>
  <p>Paragraph three rests under the banyan tree.</p>
  <p>Paragraph four crosses the old stone bridge.</p>
  <p>Paragraph five reaches the market square.</p>
  <p>Paragraph six turns toward the hills.</p>
  <p>Paragraph seven finds a quiet courtyard.</p>
  <p>Paragraph eight closes the walking day.</p>
  <p>THE-END</p>
  <p class="meta">Source: local archive</p>
</body>
</html>
"""

BLOCK_STORY = """<!DOCTYPE html>
<html>
<head><title>Forum Story</title></head>
<body>
  <header><h1>Night Train</h1></header>
  <div class="post"><p>First post sets the scene at the station.</p></div>
  <div class="turn"><p>Second turn answers from the next compartment.</p></div>
  <div class="post"><p>Third post remembers the rain on the glass.</p></div>
  <div class="turn"><p>Fourth turn steps down onto the platform.</p></div>
  <div class="post"><p>Fifth post walks into the sleeping town.</p></div>
  <p>THE-END</p>
  <div class="meta">Source: collected notes</div>
</body>
</html>
"""

POST_CONTENT_STORY = """<!DOCTYPE html>
<html>
<head><title>Forum Story</title></head>
<body>
  <header><h1>Night Train</h1></header>
  <div class="post">
    <div class="post-header">Mina</div>
    <div class="post-content">
      <p>First paragraph inside the opening post.</p>
      <p>Second paragraph inside the opening post.</p>
      <p>Third paragraph inside the opening post.</p>
    </div>
  </div>
  <div class="turn">
    <div class="turn-header">Arun</div>
    <div class="post-content">
      <p>First paragraph inside the reply turn.</p>
      <p>Second paragraph inside the reply turn.</p>
      <p>Third paragraph inside the reply turn.</p>
    </div>
  </div>
  <p>THE-END</p>
  <div class="meta">Source: collected notes</div>
</body>
</html>
"""

SHORT_STORY = """<!DOCTYPE html>
<html>
<body>
  <h1>Tiny Tale</h1>
  <p>Only one paragraph lives in this story.</p>
  <footer>THE-END</footer>
</body>
</html>
"""

EXISTING_IMAGE_STORY = """<!DOCTYPE html>
<html>
<body>
  <h1>Already Illustrated</h1>
  <p>Opening paragraph before the original picture.</p>
  <figure><img src="original.jpg" alt="original" /></figure>
  <p>Middle paragraph after the original picture.</p>
  <p>Closing paragraph before the ending marker.</p>
  <p>THE-END</p>
  <p>Source: somewhere</p>
</body>
</html>
"""


class ImageDimensionTests(unittest.TestCase):
    def test_png_gif_jpeg_webp_headers(self):
        with tempfile.TemporaryDirectory() as tmp:
            png = os.path.join(tmp, "a.png")
            gif = os.path.join(tmp, "b.gif")
            jpg = os.path.join(tmp, "c.jpg")
            webp = os.path.join(tmp, "d.webp")
            write_png(png, 640, 360)
            write_gif(gif, 120, 200)
            write_jpeg(jpg, 800, 500)
            write_webp_vp8x(webp, 300, 900)
            self.assertEqual(server.read_image_dimensions(png), (640, 360))
            self.assertEqual(server.read_image_dimensions(gif), (120, 200))
            self.assertEqual(server.read_image_dimensions(jpg), (800, 500))
            self.assertEqual(server.read_image_dimensions(webp), (300, 900))


class PhotoLayoutTests(unittest.TestCase):
    def test_portrait_landscape_small_styles(self):
        landscape = server.photo_figure_html("land.png", 1200, 700)
        portrait = server.photo_figure_html("port.png", 700, 1200)
        square = server.photo_figure_html("sq.png", 900, 880)
        small = server.photo_figure_html("tiny.png", 180, 120)

        self.assertIn("sg-photo-landscape", landscape)
        self.assertIn("max-width:100%", landscape)
        self.assertIn("object-fit:contain", landscape)
        self.assertIn("max-width:100%", landscape)

        self.assertIn("sg-photo-portrait", portrait)
        self.assertIn("max-width:min(420px, 100%)", portrait)
        self.assertIn("max-height:min(78vh, 860px)", portrait)
        self.assertNotIn("width:100%", portrait)

        self.assertIn("sg-photo-square", square)
        self.assertIn("max-width:min(560px, 100%)", square)

        self.assertIn("sg-photo-small", small)
        self.assertIn("max-width:min(100%, 180px)", small)
        self.assertIn("max-height:120px", small)


class SprinklePhotosTests(unittest.TestCase):
    def _add(self, html, photos):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        story = os.path.join(tmp.name, "story.html")
        pathlib.Path(story).write_text(html, encoding="utf-8")
        paths = []
        for name, size in photos:
            p = os.path.join(tmp.name, name)
            write_png(p, size[0], size[1])
            paths.append(p)
        added = server.add_images_to_html_file(story, paths)
        updated = pathlib.Path(story).read_text(encoding="utf-8")
        return added, updated

    def test_single_photo_lands_inside_paragraph_story(self):
        added, html = self._add(PARAGRAPH_STORY, [("one.png", (1200, 700))])
        self.assertEqual(added, 1)
        pos = figure_positions(html)
        self.assertEqual(len(pos), 1)
        title_at = html.find("<h1>")
        end_at = html.find("THE-END")
        meta_at = html.find('class="meta"')
        source_at = html.find("Source:")
        first_p = html.find("Paragraph one")
        last_p = html.find("Paragraph eight")
        self.assertGreater(pos[0], title_at)
        self.assertGreater(pos[0], first_p)
        self.assertLess(pos[0], last_p)
        self.assertLess(pos[0], end_at)
        self.assertLess(pos[0], meta_at)
        self.assertLess(pos[0], source_at)
        self.assertNotIn("story-gallery-insert", html)
        self.assertIn("sg-photo-landscape", html)
        self.assertIn('id="sg-added-photo-style"', html)

    def test_multiple_photos_spread_across_paragraphs(self):
        added, html = self._add(
            PARAGRAPH_STORY,
            [("a.png", (1200, 700)), ("b.png", (700, 1200)), ("c.png", (900, 900))],
        )
        self.assertEqual(added, 3)
        positions = figure_positions(html)
        self.assertEqual(len(positions), 3)
        self.assertEqual(positions, sorted(positions))
        # Photos should not clump in one trailing block.
        self.assertGreater(positions[1] - positions[0], 20)
        self.assertGreater(positions[2] - positions[1], 20)
        end_at = html.find("THE-END")
        for pos in positions:
            self.assertGreater(pos, html.find("<h1>"))
            self.assertLess(pos, end_at)
            self.assertLess(pos, html.find("Source:"))
        self.assertIn("Paragraph one", html[: positions[0] + 1] + html[positions[0] :])
        self.assertLess(html.find("Paragraph one"), positions[0])
        self.assertGreater(html.find("Paragraph eight"), positions[0])
        self.assertIn("sg-photo-portrait", html)
        self.assertIn("sg-photo-square", html)

    def test_photos_spread_across_post_and_turn_blocks(self):
        added, html = self._add(
            BLOCK_STORY,
            [("a.png", (1100, 640)), ("b.png", (640, 1100))],
        )
        self.assertEqual(added, 2)
        positions = figure_positions(html)
        self.assertEqual(len(positions), 2)
        self.assertLess(positions[0], positions[1])
        self.assertGreater(positions[0], html.find("Night Train"))
        self.assertLess(positions[1], html.find("THE-END"))
        self.assertLess(positions[1], html.find('class="meta"'))
        # Photos belong inside post/turn cards, not in the gaps between cards.
        self.assertNotRegex(html, r'</div>\s*<figure class="story-added-photo')
        self.assertGreater(positions[0], html.find("First post"))
        self.assertLess(positions[0], html.find("Fifth post"))
        self.assertGreater(positions[1], html.find("Second turn"))

    def test_photos_insert_inside_post_content(self):
        added, html = self._add(
            POST_CONTENT_STORY,
            [("a.png", (1100, 640)), ("b.png", (640, 1100)), ("c.png", (900, 900))],
        )
        self.assertEqual(added, 3)
        positions = figure_positions(html)
        self.assertEqual(len(positions), 3)
        self.assertNotRegex(html, r'</div>\s*<figure class="story-added-photo')
        first_content = html.find('class="post-content"')
        second_content = html.find('class="post-content"', first_content + 1)
        first_close = html.find("</div>", html.find("Third paragraph inside the opening post."))
        second_close = html.find("</div>", html.find("Third paragraph inside the reply turn."))
        inside_first = [p for p in positions if first_content < p < first_close]
        inside_second = [p for p in positions if second_content < p < second_close]
        self.assertTrue(inside_first)
        self.assertTrue(inside_second)
        self.assertEqual(len(inside_first) + len(inside_second), 3)
        self.assertIn("sg-photo-landscape", html)
        self.assertIn("sg-photo-portrait", html)

    def test_short_story_keeps_photo_before_end(self):
        added, html = self._add(SHORT_STORY, [("one.png", (800, 500))])
        self.assertEqual(added, 1)
        pos = figure_positions(html)[0]
        self.assertGreater(pos, html.find("Only one paragraph"))
        self.assertLess(pos, html.find("THE-END"))

    def test_existing_images_are_preserved(self):
        added, html = self._add(EXISTING_IMAGE_STORY, [("new.png", (1000, 600))])
        self.assertEqual(added, 1)
        self.assertIn('src="original.jpg"', html)
        pos = figure_positions(html)[0]
        self.assertLess(pos, html.find("THE-END"))
        self.assertLess(pos, html.find("Source:"))
        self.assertGreater(pos, html.find("<h1>"))

    def test_small_image_is_not_upscaled(self):
        added, html = self._add(PARAGRAPH_STORY, [("tiny.png", (160, 90))])
        self.assertEqual(added, 1)
        self.assertIn("sg-photo-small", html)
        self.assertIn("max-width:min(100%, 160px)", html)


class SerializeGalleryTests(unittest.TestCase):
    def test_serialize_story_merges_html_images(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        story_dir = tmp.name
        html_path = os.path.join(story_dir, "story.html")
        gallery_img = os.path.join(story_dir, "gallery.png")
        html_img = os.path.join(story_dir, "inline.png")
        write_png(gallery_img, 80, 40)
        write_png(html_img, 40, 80)
        pathlib.Path(html_path).write_text(
            '<html><body><h1>Pics</h1><p>Hello</p><img src="inline.png" /><img src="gallery.png" /></body></html>',
            encoding="utf-8",
        )
        story = {
            "id": "story1",
            "title": "Pics",
            "html_path": html_path,
            "gallery_paths": [gallery_img],
            "cover_path": gallery_img,
        }
        out = server.serialize_story(story)
        paths = out["gallery_paths"]
        self.assertEqual(len(paths), 2)
        self.assertTrue(any(p.endswith("gallery.png") for p in paths))
        self.assertTrue(any(p.endswith("inline.png") for p in paths))
        self.assertEqual(len(out["gallery"]), 2)


class RedistributeAndUndoTests(unittest.TestCase):
    def test_redistribute_images_spreads_clustered_photos(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        story = os.path.join(tmp.name, "story.html")
        photos = []
        for name, size in [("a.png", (1200, 700)), ("b.png", (700, 1200)), ("c.png", (160, 90))]:
            path = os.path.join(tmp.name, name)
            write_png(path, size[0], size[1])
            photos.append(path)
        pathlib.Path(story).write_text(
            """<!DOCTYPE html>
<html><body>
  <h1>Clustered</h1>
  <p>Paragraph one.</p>
  <p>Paragraph two.</p>
  <p>Paragraph three.</p>
  <p>Paragraph four.</p>
  <p>Paragraph five.</p>
  <p>Paragraph six.</p>
  <figure><img src="a.png" /></figure>
  <figure><img src="b.png" /></figure>
  <figure><img src="c.png" /></figure>
  <p>THE-END</p>
  <p class="meta">Source: archive</p>
</body></html>
""",
            encoding="utf-8",
        )
        count = server.redistribute_images_in_html_file(story)
        html = pathlib.Path(story).read_text(encoding="utf-8")
        self.assertEqual(count, 3)
        positions = figure_positions(html)
        self.assertEqual(len(positions), 3)
        self.assertGreater(positions[1] - positions[0], 20)
        self.assertGreater(positions[2] - positions[1], 20)
        self.assertLess(positions[-1], html.find("THE-END"))
        self.assertIn("sg-photo-landscape", html)
        self.assertIn("sg-photo-portrait", html)
        self.assertIn("sg-photo-small", html)

    def test_photo_undo_stack_restores_html_snapshot(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        story = os.path.join(tmp.name, "story.html")
        photo = os.path.join(tmp.name, "keep.png")
        write_png(photo, 800, 500)
        original = """<!DOCTYPE html>
<html><body>
  <h1>Undo Tale</h1>
  <p>Keep this paragraph.</p>
  <figure class="story-added-photo"><img src="keep.png" /></figure>
  <p>THE-END</p>
</body></html>
"""
        pathlib.Path(story).write_text(original, encoding="utf-8")
        undo_id = "undo-test-1"
        server.PHOTO_UNDO_STACK[undo_id] = {
            "story_id": "story-undo",
            "html_path": story,
            "html_raw": original,
            "gallery_paths": [photo],
            "cover_path": photo,
            "target": photo,
        }
        server.PHOTO_UNDO_ORDER.append(undo_id)
        removed = server.remove_image_from_html_file(story, photo)
        self.assertTrue(removed)
        self.assertNotIn("keep.png", pathlib.Path(story).read_text(encoding="utf-8"))
        snap = server.PHOTO_UNDO_STACK.pop(undo_id)
        pathlib.Path(snap["html_path"]).write_text(snap["html_raw"], encoding="utf-8")
        restored = pathlib.Path(story).read_text(encoding="utf-8")
        self.assertIn("keep.png", restored)
        self.assertEqual(restored, original)


if __name__ == "__main__":
    unittest.main()
