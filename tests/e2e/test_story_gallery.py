"""Playwright end-to-end tests for the Story Gallery front end.

Run with:  ./run-e2e-tests.sh
"""
import os
import re
import pytest

from playwright.sync_api import expect

ACTIVE_ACTRESSES = ["Ananya", "Kavya", "Meera", "Priya", "Zoya"]
CARDS = "#photoGrid .photo-card"


def open_home(page, base_url):
    page.goto(base_url + "/")
    expect(page.locator(CARDS)).to_have_count(len(ACTIVE_ACTRESSES))


def card_ids(page):
    return page.locator(CARDS).evaluate_all("els => els.map(e => e.dataset.id)")


def card_actresses(page):
    return page.locator(f"{CARDS} .hover-sub").all_text_contents()


def card_story_names(page):
    return page.locator(f"{CARDS} .card-hover-story-name").all_text_contents()


def open_story(page, sid):
    page.locator(f'.photo-card[data-id="{sid}"]').click()
    expect(page.locator("#readerOverlay")).to_be_visible()
    expect(page.locator("#readerFrame")).to_have_attribute("src", re.compile(rf"/story-html/{sid}"))


def frame_img_count(page):
    frame = page.frame_locator("#readerFrame")
    expect(frame.locator("body")).to_be_attached()
    return frame.locator("img").count()


def photo_positions(html):
    """For each <img>, how many story paragraphs precede it."""
    positions = []
    for m in re.finditer(r"<img\b", html, re.I):
        positions.append(len(re.findall(r"<p\b", html[: m.start()], re.I)))
    return positions


# 1. Homepage load, randomize/shuffle, actress sorting -----------------------------

def test_homepage_defaults_to_actress_asc_and_renders_cards(page, base_url):
    open_home(page, base_url)
    expect(page.locator("#sortSelect")).to_have_value("actress-asc")
    expect(page.locator("#viewTitle")).to_have_text("All Stories")
    expect(page.locator("#viewCount")).to_have_text("5 stories")
    assert card_actresses(page) == ACTIVE_ACTRESSES
    assert page.errors == []


def test_homepage_order_is_consistent_across_loads(page, base_url):
    orders = set()
    for _ in range(4):
        open_home(page, base_url)
        orders.add(tuple(card_ids(page)))
    assert len(orders) == 1, "homepage order should stay sorted by actress across reloads"


def test_shuffle_button_keeps_random_mode(page, base_url):
    open_home(page, base_url)
    page.select_option("#sortSelect", "actress-asc")
    expect(page.locator("#sortSelect")).to_have_value("actress-asc")

    page.click("#shuffleBtn")
    expect(page.locator("#sortSelect")).to_have_value("random")
    expect(page.locator(CARDS)).to_have_count(len(ACTIVE_ACTRESSES))

    orders = {tuple(card_ids(page))}
    for _ in range(15):
        page.click("#shuffleBtn")
        expect(page.locator(CARDS)).to_have_count(len(ACTIVE_ACTRESSES))
        orders.add(tuple(card_ids(page)))
    expect(page.locator("#sortSelect")).to_have_value("random")
    assert len(orders) > 1, "Shuffle never changed the card order"
    assert sorted(card_actresses(page)) == ACTIVE_ACTRESSES
    assert page.errors == []


def test_sort_by_actress_ascending_and_descending(page, base_url):
    open_home(page, base_url)

    page.select_option("#sortSelect", "actress-asc")
    expect(page.locator(CARDS).first.locator(".hover-sub")).to_have_text("Ananya")
    asc = card_actresses(page)
    assert asc == sorted(ACTIVE_ACTRESSES), asc

    page.select_option("#sortSelect", "actress-desc")
    expect(page.locator(CARDS).first.locator(".hover-sub")).to_have_text("Zoya")
    desc = card_actresses(page)
    assert desc == sorted(ACTIVE_ACTRESSES, reverse=True), desc

    # Choosing Randomize again from the dropdown returns to random mode.
    page.select_option("#sortSelect", "random")
    expect(page.locator("#sortSelect")).to_have_value("random")
    expect(page.locator(CARDS)).to_have_count(len(ACTIVE_ACTRESSES))
    assert page.errors == []


# 2. Homepage card hover layout ---------------------------------------------------

def test_card_hover_shows_actress_language_and_story_name_below(page, base_url):
    open_home(page, base_url)
    page.select_option("#sortSelect", "actress-asc")
    card = page.locator(f"{CARDS}[data-id='fx-ananya']")

    layer = card.locator(".card-hover-layer")
    story_name = card.locator(".card-hover-story-name")
    # At rest: hover details hidden.
    expect(layer).to_have_css("opacity", "0")
    expect(story_name).to_have_css("opacity", "0")

    card.hover()
    expect(layer).to_have_css("opacity", "1")
    expect(story_name).to_have_css("opacity", "1")

    actress = card.locator(".card-hover-layer .hover-sub")
    pill = card.locator(".card-hover-layer .hover-pill")
    expect(actress).to_be_visible()
    expect(actress).to_have_text("Ananya")
    expect(pill).to_be_visible()
    expect(pill).to_have_text("Telugu")
    expect(story_name).to_be_visible()
    expect(story_name).to_have_text("Moonlit Terrace")

    # Story name sits below the card.
    card_box = card.locator(".photo-media").bounding_box()
    name_box = story_name.bounding_box()
    assert name_box["y"] >= card_box["y"] + card_box["height"] - 1

    # Photo count badge sits at the top-left of the card on hover.
    count_badge = card.locator(".card-photo-count")
    expect(count_badge).to_be_visible()
    expect(count_badge).to_have_text("4 photos")
    badge_box = count_badge.bounding_box()
    assert badge_box["x"] < card_box["x"] + card_box["width"] * 0.5
    assert badge_box["y"] < card_box["y"] + card_box["height"] * 0.3
    assert page.errors == []


# 3. Search & filtering -----------------------------------------------------------

def test_search_filters_by_title_and_actress(page, base_url):
    open_home(page, base_url)

    page.fill("#searchInput", "lantern")
    expect(page.locator(CARDS)).to_have_count(1)
    assert card_ids(page) == ["fx-priya"]

    page.fill("#searchInput", "zoya")
    expect(page.locator(CARDS)).to_have_count(1)
    assert card_ids(page) == ["fx-zoya"]

    page.fill("#searchInput", "no-such-story")
    expect(page.locator(CARDS)).to_have_count(0)
    expect(page.locator("#emptyState")).to_be_visible()

    page.fill("#searchInput", "")
    expect(page.locator(CARDS)).to_have_count(len(ACTIVE_ACTRESSES))
    assert page.errors == []


def test_backlog_hidden_on_main_grid_and_shown_in_backlog(page, base_url):
    open_home(page, base_url)
    assert "fx-backlog" not in card_ids(page)
    expect(page.locator("#count-all")).to_have_text("5")
    expect(page.locator("#count-backlog")).to_have_text("1")

    page.locator('.nav-item[data-filter-type="backlog"]').click()
    expect(page.locator("#viewTitle")).to_have_text("To Build Later")
    expect(page.locator(CARDS)).to_have_count(1)
    assert card_ids(page) == ["fx-backlog"]

    page.locator('.nav-item[data-filter-value="all"]').click()
    expect(page.locator(CARDS)).to_have_count(len(ACTIVE_ACTRESSES))
    assert "fx-backlog" not in card_ids(page)
    assert page.errors == []


# 4. Reader view, Photo Strip, privacy lock ---------------------------------------

# 4. Reader view, right-hand Photos Panel, privacy lock ----------------------------

def open_photos_panel(page):
    page.click("#readerPhotosPanelBtn")
    expect(page.locator("#photosPanel")).to_be_visible()


def test_reader_defaults_to_html_with_photos_panel_closed_and_no_bottom_strip(page, base_url, gallery_server):
    open_home(page, base_url)
    open_story(page, "fx-kavya")

    expect(page.locator("#segHtml")).to_have_class(re.compile(r"\bactive\b"))
    expect(page.locator("#readerFrame")).to_be_visible()
    expect(page.locator("#readerNoFileView")).to_be_hidden()

    # Old bottom Photo Strip and old Apple Photos modal button are gone.
    expect(page.locator("#photoStripBar")).to_have_count(0)
    expect(page.locator("#stripToggleBtn")).to_have_count(0)
    expect(page.locator("#readerApplePhotosBtn")).to_have_count(0)
    expect(page.locator("#applePhotosOverlay")).to_have_count(0)

    # Photos Panel is closed by default; the story uses the full reader width.
    expect(page.locator("#readerPhotosPanelBtn")).to_be_visible()
    expect(page.locator("#photosPanel")).to_be_hidden()
    body_box = page.locator("#readerBody").bounding_box()
    frame_box = page.locator("#readerFrame").bounding_box()
    assert frame_box["width"] >= body_box["width"] - 2, (frame_box, body_box)
    assert frame_box["height"] >= body_box["height"] - 2, (frame_box, body_box)

    html_imgs = len(re.findall(r"<img\b", gallery_server.read_story_html("fx-kavya"), re.I))
    assert html_imgs == 4
    assert frame_img_count(page) == html_imgs

    # Redistribute + privacy lock stay in the toolbar.
    expect(page.locator("#readerRedistributeBtn")).to_be_visible()
    expect(page.locator("#readerLockBtn")).to_be_visible()

    # Opening the panel shows both tabs with Story Photos on the left and active by default.
    open_photos_panel(page)
    tab_labels = page.locator("#photosPanelTabs .seg-btn").all_text_contents()
    assert tab_labels == ["Story Photos (4)", "Apple Photos"], tab_labels
    story_tab_box = page.locator("#panelTabStory").bounding_box()
    apple_tab_box = page.locator("#panelTabApple").bounding_box()
    assert story_tab_box["x"] < apple_tab_box["x"], (story_tab_box, apple_tab_box)
    expect(page.locator("#panelTabStory")).to_have_class(re.compile(r"\bactive\b"))
    expect(page.locator("#panelTabApple")).not_to_have_class(re.compile(r"\bactive\b"))
    expect(page.locator("#panelStoryPane")).to_be_visible()
    expect(page.locator("#panelApplePane")).to_be_hidden()
    expect(page.locator("#panelStoryGrid .story-panel-card")).to_have_count(html_imgs)
    frame_box = page.locator("#readerFrame").bounding_box()
    panel_box = page.locator("#photosPanel").bounding_box()
    assert panel_box["x"] >= frame_box["x"] + frame_box["width"] - 2, (frame_box, panel_box)
    assert panel_box["width"] >= 300, panel_box
    assert frame_box["width"] < body_box["width"] - 200, (frame_box, body_box)

    page.click("#panelTabApple")
    expect(page.locator("#panelApplePane")).to_be_visible()
    expect(page.locator("#panelStoryPane")).to_be_hidden()

    page.click("#photosPanelClose")
    expect(page.locator("#photosPanel")).to_be_hidden()
    frame_box = page.locator("#readerFrame").bounding_box()
    assert frame_box["width"] >= body_box["width"] - 2

    # Re-opening the panel via the toolbar button returns to the default Story Photos tab.
    open_photos_panel(page)
    expect(page.locator("#panelStoryPane")).to_be_visible()
    page.click("#panelTabApple")
    expect(page.locator("#panelApplePane")).to_be_visible()
    page.click("#readerPhotosPanelBtn")  # toggle closed
    expect(page.locator("#photosPanel")).to_be_hidden()
    open_photos_panel(page)  # toggle open -> default Story Photos
    expect(page.locator("#panelStoryPane")).to_be_visible()
    expect(page.locator("#panelApplePane")).to_be_hidden()

    # Re-opening a story always starts with the panel closed on the Story Photos tab.
    page.click("#readerClose")
    open_story(page, "fx-kavya")
    expect(page.locator("#photosPanel")).to_be_hidden()
    open_photos_panel(page)
    expect(page.locator("#panelStoryPane")).to_be_visible()
    expect(page.locator("#panelApplePane")).to_be_hidden()
    assert page.errors == []


def test_reader_format_toggle_has_only_html_and_pdf(page, base_url):
    open_home(page, base_url)
    open_story(page, "fx-kavya")
    labels = page.locator("#formatSwitch .seg-btn").all_text_contents()
    assert labels == ["PDF", "HTML", "English", "Telugu"], labels
    expect(page.locator("#segPhotos")).to_have_count(0)
    expect(page.locator("#formatSwitch")).not_to_contain_text("Photos")
    # Fixture stories are HTML-only (no PDF, no Tenglish version), so the lone
    # "HTML" indicator is no longer shown at all.
    expect(page.locator("#formatSwitch")).to_be_hidden()
    expect(page.locator("#segHtml")).to_be_hidden()
    expect(page.locator("#segPdf")).to_be_hidden()
    # The Photos Panel toolbar button is still there.
    expect(page.locator("#readerPhotosPanelBtn")).to_be_visible()
    assert page.errors == []


def test_quick_privacy_lock_and_unlock(page, base_url):
    open_home(page, base_url)
    open_story(page, "fx-meera")

    page.click("#readerLockBtn")
    expect(page.locator("body")).to_have_class(re.compile(r"\bprivacy-locked\b"))
    expect(page.locator("#privacyOverlay")).to_be_visible()

    page.click("#quickUnlockBtn")
    expect(page.locator("#privacyOverlay")).to_be_hidden()
    expect(page.locator("body")).not_to_have_class(re.compile(r"\bprivacy-locked\b"))

    # Keyboard shortcut L locks and unlocks too.
    page.keyboard.press("l")
    expect(page.locator("#privacyOverlay")).to_be_visible()
    page.keyboard.press("l")
    expect(page.locator("#privacyOverlay")).to_be_hidden()
    assert page.errors == []


# 5. Photo redistribution + Undo --------------------------------------------------

def test_redistribute_spreads_photos_and_undo_restores(page, base_url, gallery_server):
    original = gallery_server.read_story_html("fx-ananya")
    before = photo_positions(original)
    assert before == [0, 0, 0, 0], before  # crowded at the top

    open_home(page, base_url)
    open_story(page, "fx-ananya")

    with page.expect_response(re.compile(r"/api/stories/fx-ananya/html-images/redistribute$")) as resp:
        page.click("#readerRedistributeBtn")
    response = resp.value
    assert response.request.method == "POST"
    assert response.ok
    assert response.json()["count"] == 4

    toast = page.locator("#toast")
    expect(toast).to_be_visible()
    expect(toast).to_contain_text("Redistributed 4 photos")
    expect(toast.locator(".toast-action-btn")).to_have_text("Undo")

    redistributed = gallery_server.read_story_html("fx-ananya")
    after = photo_positions(redistributed)
    assert len(after) == 4
    assert len(set(after)) == 4, f"photos not spread into distinct spots: {after}"
    assert after == sorted(after)
    gaps = [b - a for a, b in zip(after, after[1:])]
    assert min(gaps) >= 2, f"photos still clustered: {after}"
    assert after[-1] >= 9, f"later part of the story still photo-less: {after}"
    # Same photos, none lost or duplicated.
    assert sorted(re.findall(r'src="([^"]+)"', redistributed)) == sorted(re.findall(r'src="([^"]+)"', original))

    # Reader iframe reloads with the redistributed HTML.
    expect(page.frame_locator("#readerFrame").locator("img")).to_have_count(4)

    toast.locator(".toast-action-btn").click()
    expect(toast).to_contain_text("Photo restored!")
    assert gallery_server.read_story_html("fx-ananya") == original
    assert page.errors == []


# 6. Photo removal + Undo ---------------------------------------------------------

def open_story_photos_tab(page):
    open_photos_panel(page)
    page.click("#panelTabStory")
    expect(page.locator("#panelStoryPane")).to_be_visible()


def test_remove_photo_from_story_photos_panel_and_undo(page, base_url, gallery_server):
    from urllib.parse import unquote

    original = gallery_server.read_story_html("fx-kavya")
    open_home(page, base_url)
    open_story(page, "fx-kavya")
    open_story_photos_tab(page)

    cards = page.locator("#panelStoryGrid .story-panel-card")
    expect(cards).to_have_count(4)
    expect(page.locator("#panelStoryUndoBtn")).to_be_hidden()

    # Clicking a card opens the lightbox (with prev/next + Remove Photo).
    cards.nth(1).click()
    expect(page.locator("#lightboxOverlay")).to_be_visible()
    expect(page.locator("#lightboxRemovePhoto")).to_be_visible()
    removed_src = page.locator("#lightboxImg").get_attribute("src")
    removed_name = removed_src.rsplit("/", 1)[-1]

    with page.expect_response(re.compile(r"/api/stories/fx-kavya/html-images/remove$")):
        page.click("#lightboxRemovePhoto")

    expect(cards).to_have_count(3)
    expect(page.locator("#panelTabStory")).to_have_text("Story Photos (3)")
    toast = page.locator("#toast")
    expect(toast).to_be_visible()
    expect(toast).to_contain_text("Photo removed")
    expect(toast.locator(".toast-action-btn")).to_have_text("Undo")
    expect(page.locator("#panelStoryUndoBtn")).to_be_visible()
    expect(page.locator("#panelStoryUndoBtn")).to_have_text("↩ Undo (1)")

    after_remove = gallery_server.read_story_html("fx-kavya")
    assert unquote(removed_name) not in after_remove
    assert len(re.findall(r"<img\b", after_remove, re.I)) == 3

    page.click("#lightboxClose")
    page.click("#panelStoryUndoBtn")
    expect(cards).to_have_count(4)
    expect(page.locator("#panelTabStory")).to_have_text("Story Photos (4)")
    expect(page.locator("#panelStoryUndoBtn")).to_be_hidden()
    assert gallery_server.read_story_html("fx-kavya") == original
    assert page.errors == []


def test_remove_photo_with_panel_hover_remove_and_toast_undo_restores(page, base_url, gallery_server):
    original = gallery_server.read_story_html("fx-kavya")
    open_home(page, base_url)
    open_story(page, "fx-kavya")
    open_story_photos_tab(page)

    cards = page.locator("#panelStoryGrid .story-panel-card")
    expect(cards).to_have_count(4)

    # Hover ✕ Remove on a card removes it directly from the panel.
    cards.nth(0).hover()
    with page.expect_response(re.compile(r"/api/stories/fx-kavya/html-images/remove$")):
        cards.nth(0).locator(".panel-remove-btn").click()
    expect(cards).to_have_count(3)
    expect(page.locator("#lightboxOverlay")).to_be_hidden()
    expect(page.locator("#panelStoryUndoBtn")).to_have_text("↩ Undo (1)")
    assert len(re.findall(r"<img\b", gallery_server.read_story_html("fx-kavya"), re.I)) == 3
    expect(page.frame_locator("#readerFrame").locator("img")).to_have_count(3)

    undo = page.locator("#toast .toast-action-btn")
    expect(undo).to_have_text("Undo")
    undo.click()
    expect(cards).to_have_count(4)
    expect(page.locator("#panelStoryUndoBtn")).to_be_hidden()
    assert gallery_server.read_story_html("fx-kavya") == original
    assert page.errors == []


def test_redistribute_undo_from_story_photos_panel(page, base_url, gallery_server):
    original = gallery_server.read_story_html("fx-ananya")
    open_home(page, base_url)
    open_story(page, "fx-ananya")
    open_story_photos_tab(page)
    page.click("#readerRedistributeBtn")
    expect(page.locator("#panelStoryUndoBtn")).to_have_text("↩ Undo (1)")
    assert gallery_server.read_story_html("fx-ananya") != original
    page.click("#panelStoryUndoBtn")
    expect(page.locator("#panelStoryUndoBtn")).to_be_hidden()
    assert gallery_server.read_story_html("fx-ananya") == original
    assert page.errors == []


def test_sort_by_photo_count(page, base_url):
    open_home(page, base_url)
    page.select_option("#sortSelect", "photos-desc")
    counts_desc = [
        int(re.search(r"\d+", txt).group())
        for txt in page.locator(f"{CARDS} .card-photo-count").all_text_contents()
    ]
    assert len(counts_desc) == 5
    assert counts_desc == sorted(counts_desc, reverse=True)

    page.select_option("#sortSelect", "photos-asc")
    counts_asc = [
        int(re.search(r"\d+", txt).group())
        for txt in page.locator(f"{CARDS} .card-photo-count").all_text_contents()
    ]
    assert counts_asc == sorted(counts_asc)


def test_hover_strips_actress_prefix_with_punctuation_and_hyphen(page, base_url):
    res = page.request.put(
        f"{base_url}/api/stories/fx-ananya",
        data={
            "title": "Ileana D'Cruz - After Five Years of Playing the Perfect Housewife",
            "actress": "Ileana D Cruz",
        },
    )
    assert res.ok, res.text()

    open_home(page, base_url)
    card = page.locator(f"{CARDS}[data-id='fx-ananya']")
    card.hover()
    expect(card.locator(".card-hover-layer .hover-sub")).to_have_text("Ileana D Cruz")
    expect(card.locator(".card-hover-story-name")).to_have_text(
        "After Five Years of Playing the Perfect Housewife"
    )


def test_multi_actress_card_shows_multiple_and_strips_prefix(page, base_url):
    res = page.request.put(
        f"{base_url}/api/stories/fx-kavya",
        data={
            "title": "Shriya, Sneha, Meena & Pooja — Hunter's Unforgettable College Adventures",
            "actress": "",
        },
    )
    assert res.ok, res.text()

    open_home(page, base_url)
    card = page.locator(f"{CARDS}[data-id='fx-kavya']")
    card.hover()
    expect(card.locator(".card-hover-layer .hover-sub")).to_have_text("Multiple")
    expect(card.locator(".card-hover-story-name")).to_have_text(
        "Hunter's Unforgettable College Adventures"
    )


# Apple Photos tab in the right-hand Photos Panel ------------------------------------

AP_PIXEL = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=="


def mock_apple_photos(page, albums, total, album_calls, source_path=None):
    import json as _json
    from urllib.parse import parse_qs, urlparse

    def albums_route(route):
        route.fulfill(status=200, content_type="application/json", body=_json.dumps({"albums": albums}))

    def album_route(route):
        qs = parse_qs(urlparse(route.request.url).query)
        offset = int((qs.get("offset") or ["0"])[0])
        limit = int((qs.get("limit") or ["24"])[0])
        refresh = (qs.get("refresh") or ["0"])[0] == "1"
        album_calls.append({"name": (qs.get("name") or [""])[0], "offset": offset, "limit": limit, "refresh": refresh})
        end = min(total, offset + limit) if limit > 0 else total
        photos = [
            {
                "path": source_path or f"/tmp/mock-ap/mock_{i + 1:04d}.jpg",
                "url": AP_PIXEL,
                "name": f"{i + 1:04d}_mock_{i + 1:04d}.jpg",
            }
            for i in range(offset, end)
        ]
        if source_path:
            # Real image files with distinct names (copied next to the source fixture image).
            import os, shutil
            for k, ph in enumerate(photos):
                dst = os.path.join(os.path.dirname(source_path), f"mock_ap_{offset + k + 1:04d}.png")
                if not os.path.exists(dst):
                    shutil.copyfile(source_path, dst)
                ph["path"] = dst
                ph["name"] = os.path.basename(dst)
        route.fulfill(
            status=200,
            content_type="application/json",
            body=_json.dumps({
                "album": (qs.get("name") or [""])[0],
                "photos": photos,
                "items": photos,
                "offset": offset,
                "limit": limit,
                "total": total,
                "next_offset": end,
                "has_more": end < total,
            }),
        )

    page.route("**/api/apple-photos/albums*", albums_route)
    page.route("**/api/apple-photos/album?*", album_route)


def test_apple_photos_tab_auto_matches_album_paginates_and_adds_to_story(page, base_url, gallery_server):
    import json as _json
    import os

    # Use a real fixture image (from another story) so "+ Add to Story" copies a valid photo.
    with open(gallery_server.data_file, encoding="utf-8") as f:
        db = _json.load(f)
    zoya = next(st for st in db["stories"] if st["id"] == "fx-zoya")
    source = zoya["gallery_paths"][0]
    assert os.path.isfile(source)

    album_calls = []
    mock_apple_photos(page, ["Mock Album", "Ananya Portraits", "Another Album"], 60, album_calls, source_path=source)

    open_home(page, base_url)
    open_story(page, "fx-ananya")
    open_photos_panel(page)
    page.click("#panelTabApple")
    expect(page.locator("#panelApplePane")).to_be_visible()

    # Auto-matched to the album containing the actress name (partial match).
    expect(page.locator("#panelApAlbumSelect")).to_have_value("Ananya Portraits")
    cards = page.locator("#panelApGrid .ap-panel-card")
    expect(cards).to_have_count(24)
    assert album_calls[0]["name"] == "Ananya Portraits", album_calls
    assert album_calls[0]["offset"] == 0 and album_calls[0]["limit"] == 24, album_calls
    expect(page.locator("#panelApPageStatus")).to_contain_text("Showing 24 of 60 photos")
    expect(page.locator("#panelApLoadMoreBtn")).to_have_text("Load More (24 more)")
    expect(page.locator("#panelApLoadAllBtn")).to_be_visible()

    # Cards are 2-column portrait cards.
    cols = page.locator("#panelApGrid").evaluate("el => getComputedStyle(el).gridTemplateColumns.split(' ').length")
    assert cols == 2, cols

    # Clicking a photo opens the lightbox (zoom only, no story-only actions).
    cards.nth(2).locator("img").click()
    expect(page.locator("#lightboxOverlay")).to_be_visible()
    expect(page.locator("#lightboxCounter")).to_have_text("3 / 24")
    expect(page.locator("#lightboxRemovePhoto")).to_be_hidden()
    page.keyboard.press("Escape")
    expect(page.locator("#lightboxOverlay")).to_be_hidden()
    expect(page.locator("#photosPanel")).to_be_visible()

    # Load More appends page 2.
    page.click("#panelApLoadMoreBtn")
    expect(cards).to_have_count(48)
    assert album_calls[-1]["offset"] == 24, album_calls
    expect(page.locator("#panelApPageStatus")).to_contain_text("Showing 48 of 60 photos")
    page.click("#panelApLoadMoreBtn")
    expect(cards).to_have_count(60)
    assert album_calls[-1]["offset"] == 48, album_calls
    expect(page.locator("#panelApLoadMoreBtn")).to_have_count(0)
    paths = cards.evaluate_all("els => els.map(e => e.dataset.path)")
    assert len(paths) == len(set(paths)) == 60

    # Reload restarts at offset 0 with refresh=1.
    page.click("#panelApReloadBtn")
    expect(cards).to_have_count(24)
    assert album_calls[-1]["offset"] == 0 and album_calls[-1]["refresh"] is True, album_calls

    # "+ Add to Story" adds the photo to the story HTML and marks it Added ✓.
    before = len(re.findall(r"<img\b", gallery_server.read_story_html("fx-ananya"), re.I))
    assert before == 4
    cards.nth(0).hover()
    with page.expect_response(re.compile(r"/api/stories/fx-ananya/html-images/add$")) as resp:
        cards.nth(0).locator(".panel-add-btn").click()
    assert resp.value.ok
    expect(page.locator("#toast")).to_contain_text("Added 1 photo")
    expect(cards.nth(0).locator(".ap-added-badge")).to_have_text("Added ✓")
    expect(page.locator("#panelTabStory")).to_have_text("Story Photos (5)")
    assert len(re.findall(r"<img\b", gallery_server.read_story_html("fx-ananya"), re.I)) == 5
    expect(page.frame_locator("#readerFrame").locator("img")).to_have_count(5)

    # Hide added filters the added photo out of the grid.
    page.check("#panelApHideAdded")
    expect(cards).to_have_count(23)
    page.uncheck("#panelApHideAdded")
    expect(cards).to_have_count(24)

    # Switching albums loads that album from page 1.
    page.select_option("#panelApAlbumSelect", "Mock Album")
    expect(cards).to_have_count(24)
    assert album_calls[-1]["name"] == "Mock Album" and album_calls[-1]["offset"] == 0, album_calls
    assert page.errors == []


def test_apple_photos_tab_multiple_actress_story_leaves_album_unselected(page, base_url):
    res = page.request.put(
        f"{base_url}/api/stories/fx-kavya",
        data={"title": "Shriya, Sneha, Meena & Pooja — Hunter's Unforgettable College Adventures", "actress": ""},
    )
    assert res.ok
    album_calls = []
    mock_apple_photos(page, ["Sneha", "Meena", "Other"], 10, album_calls)
    open_home(page, base_url)
    open_story(page, "fx-kavya")
    open_photos_panel(page)
    page.click("#panelTabApple")
    expect(page.locator("#panelApAlbumSelect")).to_have_value("")
    expect(page.locator("#panelApScroll")).to_contain_text("Choose an Apple Photos album")
    assert album_calls == []
    page.select_option("#panelApAlbumSelect", "Meena")
    expect(page.locator("#panelApGrid .ap-panel-card")).to_have_count(10)
    assert album_calls[-1]["name"] == "Meena"
    assert page.errors == []


def test_escape_closes_photos_panel_first_then_reader(page, base_url):
    album_calls = []
    mock_apple_photos(page, ["Test Album"], 0, album_calls)

    open_home(page, base_url)
    open_story(page, "fx-ananya")
    open_photos_panel(page)

    page.keyboard.press("Escape")
    expect(page.locator("#photosPanel")).to_be_hidden()
    expect(page.locator("#readerOverlay")).to_be_visible()
    expect(page.locator("#readerFrame")).to_have_attribute("src", re.compile(r"/story-html/fx-ananya"))

    page.keyboard.press("Escape")
    expect(page.locator("#readerOverlay")).to_be_hidden()
    assert page.errors == []


def test_escape_closes_lightbox_before_photos_panel(page, base_url):
    open_home(page, base_url)
    open_story(page, "fx-meera")
    open_story_photos_tab(page)
    page.locator("#panelStoryGrid .story-panel-card").nth(0).click()
    expect(page.locator("#lightboxOverlay")).to_be_visible()
    expect(page.locator("#lightboxRemovePhoto")).to_be_visible()

    page.keyboard.press("Escape")
    expect(page.locator("#lightboxOverlay")).to_be_hidden()
    expect(page.locator("#photosPanel")).to_be_visible()
    expect(page.locator("#readerOverlay")).to_be_visible()

    page.keyboard.press("Escape")
    expect(page.locator("#photosPanel")).to_be_hidden()
    expect(page.locator("#readerOverlay")).to_be_visible()
    assert page.errors == []


# Story URL persistence across refresh + toolbar cleanup ----------------------------

def test_refresh_on_story_page_keeps_story_open(page, base_url):
    open_home(page, base_url)
    open_story(page, "fx-meera")
    assert "story=fx-meera" in page.url, page.url

    page.reload()
    expect(page.locator("#readerOverlay")).to_be_visible()
    expect(page.locator("#readerFrame")).to_have_attribute("src", re.compile(r"/story-html/fx-meera"))
    expect(page.locator("#readerTitle")).to_contain_text("Garden of Stars")
    assert "story=fx-meera" in page.url, page.url

    # The reader format is remembered across refresh too.
    assert "fmt=html" in page.url, page.url
    page.reload()
    expect(page.locator("#readerOverlay")).to_be_visible()
    expect(page.locator("#segHtml")).to_have_class(re.compile(r"\bactive\b"))
    expect(page.locator("#readerFrame")).to_have_attribute("src", re.compile(r"/story-html/fx-meera"))

    # Next/prev inside the reader updates the URL without adding history entries.
    page.click("#readerNext")
    expect(page.locator("#readerOverlay")).to_be_visible()
    page.wait_for_function("() => location.hash.includes('story=') && !location.hash.includes('story=fx-meera')")
    current = re.search(r"story=([^&]+)", page.url).group(1)
    page.reload()
    expect(page.locator("#readerFrame")).to_have_attribute("src", re.compile(rf"/story-html/{re.escape(current)}"))
    assert page.errors == []


def test_closing_story_clears_url_and_refresh_stays_on_home(page, base_url):
    open_home(page, base_url)
    open_story(page, "fx-priya")
    assert "story=fx-priya" in page.url

    page.click("#readerClose")
    expect(page.locator("#readerOverlay")).to_be_hidden()
    assert "story=" not in page.url, page.url

    page.reload()
    expect(page.locator(CARDS)).to_have_count(len(ACTIVE_ACTRESSES))
    expect(page.locator("#readerOverlay")).to_be_hidden()

    # Escape closes the reader and clears the URL as well.
    open_story(page, "fx-zoya")
    assert "story=fx-zoya" in page.url
    page.keyboard.press("Escape")
    expect(page.locator("#readerOverlay")).to_be_hidden()
    assert "story=" not in page.url, page.url
    page.reload()
    expect(page.locator("#readerOverlay")).to_be_hidden()
    expect(page.locator(CARDS)).to_have_count(len(ACTIVE_ACTRESSES))
    assert page.errors == []


def test_browser_back_and_forward_toggle_story_reader(page, base_url):
    open_home(page, base_url)
    open_story(page, "fx-kavya")
    expect(page.locator("#readerOverlay")).to_be_visible()

    page.go_back()
    expect(page.locator("#readerOverlay")).to_be_hidden()
    expect(page.locator(CARDS)).to_have_count(len(ACTIVE_ACTRESSES))
    assert "story=" not in page.url, page.url

    page.go_forward()
    expect(page.locator("#readerOverlay")).to_be_visible()
    expect(page.locator("#readerFrame")).to_have_attribute("src", re.compile(r"/story-html/fx-kavya"))
    assert page.errors == []


def test_invalid_story_in_url_falls_back_to_home(page, base_url):
    page.goto(base_url + "/#story=does-not-exist")
    expect(page.locator(CARDS)).to_have_count(len(ACTIVE_ACTRESSES))
    expect(page.locator("#readerOverlay")).to_be_hidden()
    page.wait_for_function("() => !location.hash.includes('story=')")
    assert "story=" not in page.url, page.url
    assert page.errors == []


def test_add_photo_toolbar_button_removed_but_panel_add_from_mac_works(page, base_url):
    open_home(page, base_url)
    open_story(page, "fx-kavya")
    expect(page.locator("#readerAddPhotoBtn")).to_have_count(0)
    expect(page.locator(".reader-bar-right")).not_to_contain_text("Add Photo")
    expect(page.locator("#readerAddPhotosInput")).to_have_count(1)

    open_story_photos_tab(page)
    add_btn = page.locator("#panelAddFromMacBtn")
    expect(add_btn).to_be_visible()
    expect(add_btn).to_have_text("+ Add from Mac")
    with page.expect_file_chooser() as fc:
        add_btn.click()
    assert fc.value.is_multiple()
    assert page.errors == []


# Photos Panel photo sizer ----------------------------------------------------------

def set_panel_size(page, value):
    page.locator(f'#photosPanelSizeGroup .size-pill-btn[data-size="{value}"]').click()


def expect_active_size(page, value):
    btns = page.locator("#photosPanelSizeGroup .size-pill-btn")
    expect(btns).to_have_count(4)
    for v in ("1", "2", "3", "4"):
        b = page.locator(f'#photosPanelSizeGroup .size-pill-btn[data-size="{v}"]')
        if v == str(value):
            expect(b).to_have_class(re.compile(r"\bactive\b"))
            expect(b).to_have_attribute("aria-pressed", "true")
        else:
            expect(b).not_to_have_class(re.compile(r"\bactive\b"))
            expect(b).to_have_attribute("aria-pressed", "false")


def grid_cols(page, selector):
    return page.locator(selector).evaluate(
        "el => getComputedStyle(el).gridTemplateColumns.split(' ').filter(Boolean).length"
    )


def first_card_width(page, selector):
    return page.locator(f"{selector} .panel-photo-card").first.bounding_box()["width"]


def test_photos_panel_sizer_changes_columns_and_persists(page, base_url):
    album_calls = []
    mock_apple_photos(page, ["Kavya"], 8, album_calls)

    open_home(page, base_url)
    open_story(page, "fx-kavya")
    open_story_photos_tab(page)

    # Old range slider row is gone; segmented pill lives in the panel header.
    expect(page.locator("#photosPanelSizeSlider")).to_have_count(0)
    expect(page.locator("#photosPanelSizer")).to_have_count(0)
    group = page.locator(".photos-panel-head #photosPanelSizeGroup")
    expect(group).to_be_visible()
    expect(group).to_have_attribute("aria-label", "Photo size")
    assert page.locator("#photosPanelSizeGroup .size-pill-btn").all_text_contents() == ["S", "M", "L", "XL"]
    # Pill sits between the tabs and the close button, on one line.
    pill_box = group.bounding_box()
    close_box = page.locator("#photosPanelClose").bounding_box()
    tabs_box = page.locator("#photosPanelTabs").bounding_box()
    assert tabs_box["x"] + tabs_box["width"] <= pill_box["x"] + 1, (tabs_box, pill_box)
    assert pill_box["x"] + pill_box["width"] <= close_box["x"] + 1, (pill_box, close_box)
    assert abs((pill_box["y"] + pill_box["height"] / 2) - (close_box["y"] + close_box["height"] / 2)) < 6

    # L is active by default -> 2 columns.
    expect_active_size(page, 3)
    story_grid = "#panelStoryGrid"
    expect(page.locator(f"{story_grid} .story-panel-card")).to_have_count(4)
    assert grid_cols(page, story_grid) == 2
    default_w = first_card_width(page, story_grid)

    # XL -> 1 column.
    set_panel_size(page, 4)
    expect_active_size(page, 4)
    page.wait_for_function(
        "() => getComputedStyle(document.querySelector('#panelStoryGrid')).gridTemplateColumns.split(' ').length === 1"
    )
    large_w = first_card_width(page, story_grid)
    assert large_w > default_w * 1.6, (default_w, large_w)

    # Apple Photos tab uses the same size.
    page.click("#panelTabApple")
    ap_grid = "#panelApGrid"
    expect(page.locator(f"{ap_grid} .ap-panel-card")).to_have_count(8)
    assert grid_cols(page, ap_grid) == 1

    # S -> 4 columns on both tabs.
    set_panel_size(page, 1)
    expect_active_size(page, 1)
    page.wait_for_function(
        "() => getComputedStyle(document.querySelector('#panelApGrid')).gridTemplateColumns.split(' ').length === 4"
    )
    compact_ap_w = first_card_width(page, ap_grid)
    assert compact_ap_w < default_w * 0.7, (compact_ap_w, default_w)
    page.click("#panelTabStory")
    assert grid_cols(page, story_grid) == 4
    assert first_card_width(page, story_grid) < default_w * 0.7

    # M -> 3 columns.
    set_panel_size(page, 2)
    expect_active_size(page, 2)
    page.wait_for_function(
        "() => getComputedStyle(document.querySelector('#panelStoryGrid')).gridTemplateColumns.split(' ').length === 3"
    )

    # L returns to 2 columns.
    set_panel_size(page, 3)
    expect_active_size(page, 3)
    page.wait_for_function(
        "() => getComputedStyle(document.querySelector('#panelStoryGrid')).gridTemplateColumns.split(' ').length === 2"
    )

    # Choice persists across reload (story stays open thanks to the URL hash).
    set_panel_size(page, 4)
    page.reload()
    expect(page.locator("#readerOverlay")).to_be_visible()
    expect_active_size(page, 4)
    open_story_photos_tab(page)
    assert grid_cols(page, story_grid) == 1
    assert page.errors == []


# Homepage S / M / L / XL card size pill + Portrait lock -------------------------------

def home_card_width(page):
    return page.locator(CARDS).first.bounding_box()["width"]


def home_card_ratio(page):
    box = page.locator(f"{CARDS} .photo-media").first.bounding_box()
    return box["width"] / box["height"]


def expect_home_size(page, value):
    btns = page.locator("#homeCardSizeGroup .size-pill-btn")
    expect(btns).to_have_count(4)
    for v in ("1", "2", "3", "4"):
        b = page.locator(f'#homeCardSizeGroup .size-pill-btn[data-size="{v}"]')
        if v == str(value):
            expect(b).to_have_class(re.compile(r"\bactive\b"))
            expect(b).to_have_attribute("aria-pressed", "true")
        else:
            expect(b).to_have_attribute("aria-pressed", "false")


def test_homepage_size_pill_and_portrait_lock(page, base_url):
    # Old square/fit + slider preferences saved previously must not change Portrait.
    page.add_init_script(
        "try { localStorage.setItem('sg-aspect', 'square'); localStorage.setItem('sg_aspect', 'fit'); } catch (e) {}"
    )
    open_home(page, base_url)

    expect(page.locator("#zoomSlider")).to_have_count(0)
    expect(page.locator(".zoom-control")).to_have_count(0)
    expect(page.locator("#aspectToggle")).to_have_count(0)
    group = page.locator(".toolbar-center #homeCardSizeGroup")
    expect(group).to_be_visible()
    expect(group).to_have_attribute("aria-label", "Card size")
    assert page.locator("#homeCardSizeGroup .size-pill-btn").all_text_contents() == ["S", "M", "L", "XL"]

    # Always Portrait (3:4), even with old square/fit values in localStorage.
    assert abs(home_card_ratio(page) - 0.75) < 0.02, home_card_ratio(page)
    assert page.evaluate("() => localStorage.getItem('sg-aspect')") is None

    # L is the default and matches the previous 250px default.
    expect_home_size(page, 3)
    widths = {}
    widths["L"] = home_card_width(page)

    page.click('#homeCardSizeGroup .size-pill-btn[data-size="1"]')
    expect_home_size(page, 1)
    widths["S"] = home_card_width(page)

    page.click('#homeCardSizeGroup .size-pill-btn[data-size="2"]')
    expect_home_size(page, 2)
    widths["M"] = home_card_width(page)

    page.click('#homeCardSizeGroup .size-pill-btn[data-size="4"]')
    expect_home_size(page, 4)
    widths["XL"] = home_card_width(page)
    assert widths["S"] < widths["M"] < widths["L"] < widths["XL"], widths
    assert abs(home_card_ratio(page) - 0.75) < 0.02, home_card_ratio(page)

    # XL persists across reload.
    page.reload()
    expect(page.locator(CARDS)).to_have_count(len(ACTIVE_ACTRESSES))
    expect_home_size(page, 4)
    assert abs(home_card_width(page) - widths["XL"]) < 2
    assert page.evaluate("() => localStorage.getItem('sg_home_card_size')") == "4"
    assert page.errors == []


def test_homepage_legacy_zoom_slider_value_maps_to_closest_pill_stop(page, base_url):
    page.add_init_script("try { if (!localStorage.getItem('sg_home_card_size')) localStorage.setItem('sg-zoom', '350'); } catch (e) {}")
    open_home(page, base_url)
    expect_home_size(page, 4)  # 350px is closest to XL (330px)
    assert page.errors == []


# Serif layout for all HTML stories + HTML/PDF-only format toggle ---------------------

def _story_html_response(page, base_url, sid):
    resp = page.request.get(f"{base_url}/story-html/{sid}")
    assert resp.ok, (sid, resp.status)
    return resp.text()


def test_every_html_story_gets_serif_reader_style(page, base_url, gallery_server):
    import json
    with open(gallery_server.data_file, encoding="utf-8") as f:
        ids = [x["id"] for x in json.load(f)["stories"] if x.get("html_path")]
    assert len(ids) >= 5, ids
    for sid in ids:
        html = _story_html_response(page, base_url, sid)
        assert html.count('id="sg-serif-reader-style"') == 1, sid
        assert "#faf9f6" in html, sid

    open_home(page, base_url)
    # A story that was never part of the earlier two-story preview.
    open_story(page, "fx-zoya")
    frame = page.frame_locator("#readerFrame")
    expect(frame.locator("style#sg-serif-reader-style")).to_have_count(1)
    bg = frame.locator("body").evaluate("el => getComputedStyle(el).backgroundColor")
    assert bg == "rgb(250, 249, 246)", bg  # #faf9f6 warm paper
    # Fixture stories have no .post cards, so check the served stylesheet flattens them
    # and that a plain block inside the story renders without a card background/border.
    served = _story_html_response(page, base_url, "fx-zoya")
    css = served[served.index('id="sg-serif-reader-style"'):]
    rule = re.search(r"\.post\s*\{([^}]*)\}", css).group(1)
    for decl in ("background: transparent !important", "border: none !important", "box-shadow: none !important"):
        assert decl in rule, rule
    post = frame.locator("article").first
    expect(post).to_be_attached()
    styles = post.evaluate("el => { const c = getComputedStyle(el); return [c.backgroundColor, c.borderTopWidth, c.boxShadow]; }")
    assert styles[0] in ("rgba(0, 0, 0, 0)", "transparent"), styles
    assert styles[1] == "0px", styles
    assert styles[2] == "none", styles
    # Serving the layout is non-destructive: the HTML file on disk is untouched.
    assert "sg-serif-reader-style" not in gallery_server.read_story_html("fx-zoya")
    assert page.errors == []


def test_legacy_photos_format_url_falls_back_to_html(page, base_url):
    page.goto(base_url + "/#story=fx-meera&fmt=photos")
    expect(page.locator("#readerOverlay")).to_be_visible()
    expect(page.locator("#readerFrame")).to_have_attribute("src", re.compile(r"/story-html/fx-meera"))
    expect(page.locator("#segHtml")).to_have_class(re.compile(r"\bactive\b"))
    page.wait_for_function("() => !location.hash.includes('fmt=photos')")
    assert "story=fx-meera" in page.url and "fmt=html" in page.url, page.url
    expect(page.locator("#readerNoFileView")).to_be_hidden()
    page.reload()
    expect(page.locator("#readerFrame")).to_have_attribute("src", re.compile(r"/story-html/fx-meera"))
    assert "fmt=photos" not in page.url, page.url
    assert page.errors == []


def _set_fixture_story(gallery_server, sid, **fields):
    import json
    with open(gallery_server.data_file, encoding="utf-8") as f:
        db = json.load(f)
    for x in db["stories"]:
        if x["id"] == sid:
            x.update(fields)
    with open(gallery_server.data_file, "w", encoding="utf-8") as f:
        json.dump(db, f)


def test_legacy_photos_format_url_falls_back_to_pdf_when_no_html(page, base_url, gallery_server):
    import os
    pdf = os.path.join(gallery_server.root, "library", "fx-zoya.pdf")
    with open(pdf, "wb") as f:
        f.write(bytes.fromhex("255044462d312e340a312030206f626a3c3c2f547970652f436174616c6f672f50616765732032203020523e3e656e646f626a0a322030206f626a3c3c2f547970652f50616765732f4b6964735b33203020525d2f436f756e7420315d3e3e656e646f626a0a332030206f626a3c3c2f547970652f506167652f506172656e742032203020522f4d65646961426f785b30203020323030203230305d3e3e656e646f626a0a747261696c65723c3c2f526f6f742031203020523e3e0a2525454f460a"))
    _set_fixture_story(gallery_server, "fx-zoya", html_path="", pdf_path=pdf)
    page.goto(base_url + "/#story=fx-zoya&fmt=photos")
    expect(page.locator("#readerOverlay")).to_be_visible()
    expect(page.locator("#segPdf")).to_be_visible()
    expect(page.locator("#segPdf")).to_have_class(re.compile(r"\bactive\b"))
    expect(page.locator("#segHtml")).to_be_hidden()
    expect(page.locator("#segPhotos")).to_have_count(0)
    page.wait_for_function("() => !location.hash.includes('fmt=photos')")
    assert "fmt=pdf" in page.url, page.url
    assert page.errors == []


def test_story_without_html_or_pdf_shows_placeholder_and_opens_photos_panel(page, base_url, gallery_server):
    _set_fixture_story(gallery_server, "fx-zoya", html_path="", pdf_path="")
    open_home(page, base_url)
    page.locator('.photo-card[data-id="fx-zoya"]').click()
    expect(page.locator("#readerOverlay")).to_be_visible()
    expect(page.locator("#readerNoFileView")).to_be_visible()
    expect(page.locator("#readerNoFileView")).to_contain_text("No story file yet")
    expect(page.locator("#readerFrame")).to_be_hidden()
    expect(page.locator("#formatSwitch")).to_be_hidden()
    expect(page.locator("#photosPanel")).to_be_visible()
    expect(page.locator("#panelStoryPane")).to_be_visible()
    expect(page.locator("#panelTabStory")).to_have_text("Story Photos (4)")
    assert "story=fx-zoya" in page.url and "fmt=" not in page.url, page.url
    # Closing and re-opening the panel from the placeholder works.
    page.click("#photosPanelClose")
    expect(page.locator("#photosPanel")).to_be_hidden()
    page.click("#readerNoFilePanelBtn")
    expect(page.locator("#photosPanel")).to_be_visible()
    assert page.errors == []


def test_english_story_paragraphs_justified_and_telugu_left_aligned(page, base_url, gallery_server):
    import json
    with open(gallery_server.data_file, encoding="utf-8") as f:
        stories = json.load(f)["stories"]
    by_id = {x["id"]: x for x in stories}
    # Make one fixture story Telugu (lang="te" + .post-content wrapper like real stories).
    te_path = gallery_server.story_html_path("fx-priya")
    with open(te_path, encoding="utf-8") as f:
        te_html = f.read()
    te_html = te_html.replace('<html lang="en">', '<html lang="te">').replace("<article>", '<article><div class="post"><div class="post-content">').replace("</article>", "</div></div></article>")
    with open(te_path, "w", encoding="utf-8") as f:
        f.write(te_html)
    en_path = gallery_server.story_html_path("fx-zoya")
    with open(en_path, encoding="utf-8") as f:
        en_html = f.read()
    en_html = en_html.replace("<article>", '<article><div class="post"><div class="post-content">').replace("</article>", "</div></div></article>")
    with open(en_path, "w", encoding="utf-8") as f:
        f.write(en_html)

    def para_style(sid):
        page.goto(f"{base_url}/story-html/{sid}")
        return page.locator(".post-content p").nth(2).evaluate(
            "el => { const c = getComputedStyle(el); return [c.textAlign, c.hyphens || c.webkitHyphens]; }")

    en = para_style("fx-zoya")
    assert en[0] == "justify", en
    assert en[1] == "auto", en
    te = para_style("fx-priya")
    assert te[0] in ("left", "start"), te

    # Centered header elements of an English story stay centered.
    page.goto(f"{base_url}/story-html/fx-zoya")
    assert page.locator("h1").first.evaluate("el => getComputedStyle(el).textAlign") == "center"
    assert page.errors == []


# Browser Back/Forward on a story page (iframe must not add history entries) -----------

def wait_story_frame_loaded(page, sid=None):
    frame = page.frame_locator("#readerFrame")
    expect(frame.locator("p").first).to_be_visible()
    if sid:
        page.wait_for_function(
            "sid => { try { return document.getElementById('readerFrame').contentWindow.location.pathname === '/story-html/' + sid; } catch (e) { return false; } }",
            arg=sid,
        )
    page.wait_for_timeout(300)  # let any iframe history entry settle


def assert_back_lands_on_home(page):
    page.go_back(wait_until="commit")
    expect(page.locator("#readerOverlay")).to_be_hidden()
    expect(page.locator(CARDS)).to_have_count(len(ACTIVE_ACTRESSES))
    expect(page.locator(CARDS).first).to_be_visible()
    assert "story=" not in page.url, page.url


def test_browser_back_after_story_iframe_loaded_returns_to_home(page, base_url):
    open_home(page, base_url)
    open_story(page, "fx-kavya")
    wait_story_frame_loaded(page, "fx-kavya")
    assert_back_lands_on_home(page)
    assert page.errors == []


def test_browser_back_after_next_story_returns_to_home_in_one_step(page, base_url):
    open_home(page, base_url)
    open_story(page, "fx-kavya")
    wait_story_frame_loaded(page, "fx-kavya")
    hist_before = page.evaluate("history.length")
    page.click("#readerNext")
    page.wait_for_function("() => location.hash.includes('story=') && !location.hash.includes('story=fx-kavya')")
    current = re.search(r"story=([^&]+)", page.url).group(1)
    wait_story_frame_loaded(page, current)
    page.click("#readerNext")
    page.wait_for_function("prev => location.hash.includes('story=') && !location.hash.includes('story=' + prev)", arg=current)
    current = re.search(r"story=([^&]+)", page.url).group(1)
    wait_story_frame_loaded(page, current)
    assert page.evaluate("history.length") == hist_before, "Next/Prev added browser history entries"
    assert_back_lands_on_home(page)
    assert page.errors == []


def test_browser_back_after_iframe_reload_from_photo_edit_returns_to_home(page, base_url):
    open_home(page, base_url)
    open_story(page, "fx-ananya")
    wait_story_frame_loaded(page, "fx-ananya")
    hist_before = page.evaluate("history.length")
    page.click("#readerRedistributeBtn")
    expect(page.locator("#toast")).to_contain_text("Redistributed")
    page.wait_for_function("() => document.getElementById('readerFrame').contentWindow.location.search.includes('t=')")
    wait_story_frame_loaded(page, "fx-ananya")
    assert page.evaluate("history.length") == hist_before, "Reloading the story iframe added a history entry"
    assert_back_lands_on_home(page)
    assert page.errors == []


def test_browser_forward_after_back_reopens_story_with_content(page, base_url):
    open_home(page, base_url)
    open_story(page, "fx-kavya")
    wait_story_frame_loaded(page, "fx-kavya")
    page.click("#readerNext")
    page.wait_for_function("() => location.hash.includes('story=') && !location.hash.includes('story=fx-kavya')")
    current = re.search(r"story=([^&]+)", page.url).group(1)
    wait_story_frame_loaded(page, current)
    assert_back_lands_on_home(page)

    page.go_forward(wait_until="commit")
    expect(page.locator("#readerOverlay")).to_be_visible()
    page.wait_for_function("sid => location.hash.includes('story=' + sid)", arg=current)
    wait_story_frame_loaded(page, current)
    text_len = page.evaluate("() => document.getElementById('readerFrame').contentDocument.body.innerText.trim().length")
    assert text_len > 100, f"story iframe is blank after Forward (text length {text_len})"

    # Back again still returns to the homepage in a single step.
    assert_back_lands_on_home(page)
    assert page.errors == []


# Homepage card size pill alignment ---------------------------------------------------

def test_homepage_size_pill_sits_with_right_toolbar_controls(page, base_url):
    for width in (1440, 1280):
        page.set_viewport_size({"width": width, "height": 900})
        open_home(page, base_url)
        pill = page.locator("#homeCardSizeGroup").bounding_box()
        left = page.locator(".toolbar-left").bounding_box()
        search = page.locator(".toolbar-right .search-wrap").bounding_box()
        add_btn = page.locator("#addStoryBtn").bounding_box()
        gap_to_right = search["x"] - (pill["x"] + pill["width"])
        gap_to_left = pill["x"] - (left["x"] + left["width"])
        # The pill stays with the right-hand controls, not floating in the middle
        # between the title and the search box. At 1280 the section switch needs
        # the extra row, so the pill may sit above the search box.
        if width >= 1440:
            assert 0 <= gap_to_right <= 20, (width, gap_to_right)
            assert gap_to_left > gap_to_right, (width, gap_to_left, gap_to_right)
        else:
            assert pill["x"] + pill["width"] <= width + 1, (width, pill)
            assert search["x"] >= 0 and search["x"] + search["width"] <= width + 1, (width, search)
        assert add_btn["x"] + add_btn["width"] <= width + 1, (width, add_btn)
    assert page.errors == []


# Photos Panel: Set as Cover from Story Photos --------------------------------------

def _story_api(page, base_url, sid):
    res = page.request.get(base_url + "/api/stories")
    data = res.json()
    stories = data["stories"] if isinstance(data, dict) else data
    return next(s for s in stories if s["id"] == sid)


def test_set_cover_from_story_photos_panel(page, base_url, gallery_server):
    sid = "fx-kavya"
    open_home(page, base_url)
    open_story(page, sid)
    open_story_photos_tab(page)
    cards = page.locator("#panelStoryGrid .story-panel-card")
    expect(cards).to_have_count(4)

    # Fixture covers live in a separate covers/ file, so make photo #1 the cover first.
    first_src = cards.nth(0).locator("img").get_attribute("src")
    cards.nth(0).hover()
    with page.expect_response(re.compile(rf"/api/stories/{sid}$")):
        cards.nth(0).locator(".panel-setcover-btn").click()
    expect(page.locator("#toast")).to_contain_text("Cover photo updated")
    expect(cards.nth(0).locator(".panel-cover-badge")).to_have_text("★ Cover")
    expect(page.locator("#panelStoryGrid .panel-cover-badge")).to_have_count(1)
    expect(cards.nth(0).locator(".panel-setcover-btn")).to_have_count(0)
    assert _story_api(page, base_url, sid)["cover_url"] == first_src

    # Lightbox opened from Story Photos offers Set as Cover (disabled on the current cover).
    cards.nth(0).locator("img").click()
    expect(page.locator("#lightboxOverlay")).to_be_visible()
    expect(page.locator("#lightboxSetCover")).to_be_visible()
    expect(page.locator("#lightboxSetCover")).to_be_disabled()
    page.keyboard.press("Escape")
    expect(page.locator("#lightboxOverlay")).to_be_hidden()

    # Set photo #3 as the cover from the panel hover button.
    third_src = cards.nth(2).locator("img").get_attribute("src")
    cards.nth(2).hover()
    with page.expect_response(re.compile(rf"/api/stories/{sid}$")) as resp:
        cards.nth(2).locator(".panel-setcover-btn").click()
    assert resp.value.request.method == "PUT"
    expect(page.locator("#toast")).to_contain_text("Cover photo updated")
    expect(cards.nth(2).locator(".panel-cover-badge")).to_have_text("★ Cover")
    expect(cards.nth(0).locator(".panel-cover-badge")).to_have_count(0)
    expect(page.locator("#panelStoryGrid .panel-cover-badge")).to_have_count(1)
    expect(cards.nth(0).locator(".panel-setcover-btn")).to_have_count(1)
    story = _story_api(page, base_url, sid)
    assert story["cover_url"] == third_src, (story["cover_url"], third_src)

    # Lightbox Set as Cover on another story photo works too.
    cards.nth(1).locator("img").click()
    expect(page.locator("#lightboxSetCover")).to_be_visible()
    expect(page.locator("#lightboxSetCover")).to_be_enabled()
    with page.expect_response(re.compile(rf"/api/stories/{sid}$")):
        page.locator("#lightboxSetCover").click()
    expect(page.locator("#lightboxSetCover")).to_be_disabled()
    page.keyboard.press("Escape")
    expect(cards.nth(1).locator(".panel-cover-badge")).to_have_count(1)
    second_src = cards.nth(1).locator("img").get_attribute("src")

    # Back to photo #3 via the panel, then verify homepage card + persistence.
    cards.nth(2).hover()
    with page.expect_response(re.compile(rf"/api/stories/{sid}$")):
        cards.nth(2).locator(".panel-setcover-btn").click()
    expect(cards.nth(2).locator(".panel-cover-badge")).to_have_count(1)
    assert second_src != third_src

    page.click("#readerClose")
    expect(page.locator("#readerOverlay")).to_be_hidden()
    home_img = page.locator(f'.photo-card[data-id="{sid}"] .photo-media img')
    expect(home_img).to_have_attribute("src", third_src)

    page.reload()
    expect(page.locator(CARDS)).to_have_count(len(ACTIVE_ACTRESSES))
    expect(page.locator(f'.photo-card[data-id="{sid}"] .photo-media img')).to_have_attribute("src", third_src)
    open_story(page, sid)
    open_story_photos_tab(page)
    expect(page.locator("#panelStoryGrid .story-panel-card").nth(2).locator(".panel-cover-badge")).to_have_text("★ Cover")
    expect(page.locator("#panelStoryGrid .panel-cover-badge")).to_have_count(1)
    assert page.errors == []


def test_set_cover_buttons_fit_at_every_panel_size(page, base_url):
    open_home(page, base_url)
    open_story(page, "fx-meera")
    open_story_photos_tab(page)
    cards = page.locator("#panelStoryGrid .story-panel-card")
    expect(cards.first).to_be_visible()
    for size in ("S", "M", "L", "XL"):
        page.locator(f'#photosPanelSizeGroup .size-pill-btn:text-is("{size}")').click()
        page.wait_for_timeout(250)
        card = cards.nth(0)
        card.hover()
        btn = card.locator(".panel-setcover-btn")
        expect(btn).to_be_visible()
        cb = card.bounding_box()
        sb = btn.bounding_box()
        rb = card.locator(".panel-remove-btn").bounding_box()
        assert sb["x"] >= cb["x"] - 1, (size, sb, cb)
        assert sb["x"] + sb["width"] <= rb["x"] + 0.5, (size, sb, rb)
        assert rb["x"] + rb["width"] <= cb["x"] + cb["width"] + 1, (size, rb, cb)
        # Full label is visible (not ellipsised).
        assert btn.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), size
    assert page.errors == []


# Text removal + Undo ----------------------------------------------------------------

SELECT_TEXT_JS = """(phrase) => {
  const doc = document.getElementById('readerFrame').contentDocument;
  const walker = doc.createTreeWalker(doc.body, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    const i = node.nodeValue.indexOf(phrase);
    if (i >= 0) {
      const range = doc.createRange();
      range.setStart(node, i);
      range.setEnd(node, i + phrase.length);
      const sel = doc.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
      doc.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
      return true;
    }
  }
  return false;
}"""


def select_story_text_and_remove(page, sid, phrase):
    assert page.evaluate(SELECT_TEXT_JS, phrase), f"could not select {phrase!r}"
    bar = page.frame_locator("#readerFrame").locator(".sg-sel-bar")
    expect(bar).to_be_visible()
    with page.expect_response(re.compile(rf"/api/stories/{sid}/html-text/remove$")) as resp:
        bar.click()
    assert resp.value.json().get("removed") is True


def test_remove_selected_text_and_toast_undo_restores(page, base_url, gallery_server):
    sid = "fx-meera"
    phrase = "Paragraph 3 of Meera"
    original = gallery_server.read_story_html(sid)
    assert phrase in original
    open_home(page, base_url)
    open_story(page, sid)
    wait_story_frame_loaded(page, sid)
    expect(page.locator("#readerTextUndoBtn")).to_be_hidden()
    hist_before = page.evaluate("history.length")

    select_story_text_and_remove(page, sid, phrase)
    frame = page.frame_locator("#readerFrame")
    expect(frame.locator("body")).not_to_contain_text(phrase)
    assert phrase not in gallery_server.read_story_html(sid)

    toast = page.locator("#toast")
    expect(toast).to_be_visible()
    expect(toast).to_contain_text("Selected text removed from story.")
    expect(toast.locator(".toast-action-btn")).to_have_text("Undo")
    expect(page.locator("#readerTextUndoBtn")).to_be_visible()

    with page.expect_response(re.compile(rf"/api/stories/{sid}/html-text/undo$")):
        toast.locator(".toast-action-btn").click()
    expect(page.locator("#toast")).to_contain_text("Text restored!")
    wait_story_frame_loaded(page, sid)
    expect(page.frame_locator("#readerFrame").locator("body")).to_contain_text(phrase)
    assert gallery_server.read_story_html(sid) == original
    expect(page.locator("#readerTextUndoBtn")).to_be_hidden()

    # Restored text is saved to disk, so it survives a reload of the story page.
    page.reload()
    expect(page.locator("#readerOverlay")).to_be_visible()
    wait_story_frame_loaded(page, sid)
    expect(page.frame_locator("#readerFrame").locator("body")).to_contain_text(phrase)

    # Undo reload must not add iframe history entries (Back still goes home).
    assert page.evaluate("history.length") == hist_before
    assert_back_lands_on_home(page)
    assert page.errors == []


def test_remove_text_twice_and_toolbar_undo_text_restores_in_order(page, base_url, gallery_server):
    sid = "fx-zoya"
    p2, p5 = "Paragraph 2 of Zoya", "Paragraph 5 of Zoya"
    original = gallery_server.read_story_html(sid)
    open_home(page, base_url)
    open_story(page, sid)
    wait_story_frame_loaded(page, sid)

    select_story_text_and_remove(page, sid, p2)
    expect(page.locator("#readerTextUndoBtn")).to_have_text("↩ Undo Text")
    select_story_text_and_remove(page, sid, p5)
    expect(page.locator("#readerTextUndoBtn")).to_have_text("↩ Undo Text (2)")
    html = gallery_server.read_story_html(sid)
    assert p2 not in html and p5 not in html

    # Toolbar button keeps working after the toast has gone.
    page.click("#readerTextUndoBtn")
    expect(page.locator("#toast")).to_contain_text("Text restored!")
    wait_story_frame_loaded(page, sid)
    expect(page.frame_locator("#readerFrame").locator("body")).to_contain_text(p5)
    html = gallery_server.read_story_html(sid)
    assert p5 in html and p2 not in html
    expect(page.locator("#readerTextUndoBtn")).to_have_text("↩ Undo Text")

    page.click("#readerTextUndoBtn")
    wait_story_frame_loaded(page, sid)
    expect(page.frame_locator("#readerFrame").locator("body")).to_contain_text(p2)
    assert gallery_server.read_story_html(sid) == original
    expect(page.locator("#readerTextUndoBtn")).to_be_hidden()
    assert page.errors == []


def select_story_text(page, phrase):
    assert page.evaluate(SELECT_TEXT_JS, phrase), f"could not select {phrase!r}"
    bar = page.frame_locator("#readerFrame").locator(".sg-sel-bar")
    expect(bar).to_be_visible()
    return bar


def focus_inside_reader(page):
    page.evaluate("document.getElementById('readerFrame').contentWindow.focus()")


def focus_parent_window(page):
    # Focus a non-editable reader toolbar control in the parent page.
    page.evaluate("document.getElementById('readerFav').focus()")
    assert page.evaluate("document.activeElement && document.activeElement.id") == "readerFav"


@pytest.mark.parametrize("sid,key,where", [
    ("fx-meera", "Backspace", "iframe"),
    ("fx-kavya", "Delete", "iframe"),
    ("fx-zoya", "Backspace", "parent"),
])
def test_keyboard_shortcut_removes_highlighted_text_and_undo_restores(page, base_url, gallery_server, sid, key, where):
    phrase = "Paragraph 3 of " + sid.split("-")[1].capitalize()
    original = gallery_server.read_story_html(sid)
    assert phrase in original
    open_home(page, base_url)
    open_story(page, sid)
    wait_story_frame_loaded(page, sid)
    hist_before = page.evaluate("history.length")

    bar = select_story_text(page, phrase)
    # The floating button advertises the shortcut.
    expect(bar.locator(".sg-sel-key")).to_have_text("⌫")
    assert "Backspace" in (bar.get_attribute("title") or "")

    if where == "iframe":
        focus_inside_reader(page)
    else:
        focus_parent_window(page)
        # Selection inside the iframe survives moving focus to the parent.
        assert page.evaluate("document.getElementById('readerFrame').contentWindow.getSelection().toString().trim()") == phrase

    with page.expect_response(re.compile(rf"/api/stories/{sid}/html-text/remove$")) as resp:
        page.keyboard.press(key)
    assert resp.value.json().get("removed") is True
    expect(page.frame_locator("#readerFrame").locator("body")).not_to_contain_text(phrase)
    assert phrase not in gallery_server.read_story_html(sid)
    # Still on the story (Backspace did not navigate back).
    expect(page.locator("#readerOverlay")).to_be_visible()

    toast = page.locator("#toast")
    expect(toast).to_contain_text("Selected text removed from story.")
    expect(toast.locator(".toast-action-btn")).to_have_text("Undo")
    expect(page.locator("#readerTextUndoBtn")).to_be_visible()

    with page.expect_response(re.compile(rf"/api/stories/{sid}/html-text/undo$")):
        page.click("#readerTextUndoBtn")
    expect(page.locator("#toast")).to_contain_text("Text restored!")
    wait_story_frame_loaded(page, sid)
    expect(page.frame_locator("#readerFrame").locator("body")).to_contain_text(phrase)
    assert gallery_server.read_story_html(sid) == original
    expect(page.locator("#readerTextUndoBtn")).to_be_hidden()
    assert page.evaluate("history.length") == hist_before
    assert page.errors == []


def test_backspace_without_selection_deletes_nothing(page, base_url, gallery_server):
    sid = "fx-ananya"
    original = gallery_server.read_story_html(sid)
    open_home(page, base_url)
    open_story(page, sid)
    wait_story_frame_loaded(page, sid)
    removals = []
    page.on("request", lambda req: removals.append(req.url) if "html-text/remove" in req.url else None)

    focus_inside_reader(page)
    page.keyboard.press("Backspace")
    page.keyboard.press("Delete")
    focus_parent_window(page)
    page.keyboard.press("Backspace")
    page.keyboard.press("Delete")
    page.wait_for_timeout(500)

    assert removals == []
    expect(page.locator("#readerOverlay")).to_be_visible()
    expect(page.frame_locator("#readerFrame").locator("body")).to_contain_text("Paragraph 3 of Ananya")
    assert gallery_server.read_story_html(sid) == original
    expect(page.locator("#readerTextUndoBtn")).to_be_hidden()
    assert page.errors == []


def test_backspace_in_search_box_does_not_touch_reader_selection(page, base_url, gallery_server):
    sid = "fx-priya"
    phrase = "Paragraph 2 of Priya"
    original = gallery_server.read_story_html(sid)
    open_home(page, base_url)
    open_story(page, sid)
    wait_story_frame_loaded(page, sid)
    select_story_text(page, phrase)
    # Typing/editing in a parent input must keep normal Backspace behaviour.
    page.evaluate("""() => {
      const inp = document.createElement('input');
      inp.id = 'sgTestInput';
      inp.value = 'abc';
      document.body.appendChild(inp);
      inp.focus();
      inp.setSelectionRange(3, 3);
    }""")
    page.keyboard.press("Backspace")
    page.wait_for_timeout(400)
    assert page.evaluate("document.getElementById('sgTestInput').value") == "ab"
    assert gallery_server.read_story_html(sid) == original
    page.evaluate("document.getElementById('sgTestInput').remove()")
    assert page.errors == []

def test_remove_section_and_undo_restores(page, base_url, gallery_server):
    sid = "fx-priya"
    original = gallery_server.read_story_html(sid)
    open_home(page, base_url)
    open_story(page, sid)
    wait_story_frame_loaded(page, sid)
    frame = page.frame_locator("#readerFrame")
    article = frame.locator("article").first
    article.hover()
    with page.expect_response(re.compile(rf"/api/stories/{sid}/html-blocks/remove$")) as resp:
        article.locator(".sg-block-del").first.click()
    assert resp.value.json().get("undo_id")
    expect(frame.locator("article")).to_have_count(0)
    expect(page.locator("#toast")).to_contain_text("Section removed from story.")
    expect(page.locator("#toast .toast-action-btn")).to_have_text("Undo")

    page.locator("#toast .toast-action-btn").click()
    expect(page.locator("#toast")).to_contain_text("Section restored!")
    wait_story_frame_loaded(page, sid)
    expect(page.frame_locator("#readerFrame").locator("article")).to_have_count(1)
    assert gallery_server.read_story_html(sid) == original
    assert page.errors == []

import time


def test_web_photos_endpoints_validation_and_ssrf_guard(base_url):
    import json as _json
    import urllib.error
    import urllib.request
    from urllib.parse import quote

    def get(path):
        try:
            with urllib.request.urlopen(base_url + path, timeout=10) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def post(path, payload):
        req = urllib.request.Request(base_url + path, data=_json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, _json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, _json.loads(e.read())

    status, body = get("/api/web-photos/sources")
    assert status == 200
    assert [s["id"] for s in _json.loads(body)["sources"]] == [
        "bollywoodhungama", "ragalahari", "idlebrain", "gethucinema"]

    for bad in ["file:///etc/passwd", "http://127.0.0.1:8765/api/stories", "http://localhost/",
                "http://192.168.0.1/a.jpg", "http://10.0.0.1/a.jpg", "http://169.254.169.254/latest",
                "ftp://example.com/a.jpg", ""]:
        status, _ = get("/api/web-photos/proxy?url=" + quote(bad, safe=""))
        assert status in (403, 502), (bad, status)

    status, data = post("/api/web-photos/search", {"query": "  "})
    assert status == 400 and "error" in data
    status, data = post("/api/web-photos/import", {"album": "", "urls": ["https://example.com/a.jpg"], "dry_run": True})
    assert status == 400
    status, data = post("/api/web-photos/import", {"album": "Kavya", "urls": [], "dry_run": True})
    assert status == 400
    # Unsafe URLs are skipped with a clear reason; dry_run never touches Apple Photos.
    status, data = post("/api/web-photos/import", {
        "album": "Kavya", "dry_run": True,
        "urls": ["http://127.0.0.1/a.jpg", "file:///etc/hosts"],
    })
    assert status == 200
    assert data["imported"] == 0 and data["downloaded"] == 0
    assert [f["error"] for f in data["failed"]] == ["URL is not allowed", "URL is not allowed"]


# --- Find Web tab ------------------------------------------------------------

WEB_PIXEL_PNG = None


def _web_png():
    import base64
    return base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhAOn"
        "qgAAAABJRU5ErkJggg=="
    )


def mock_find_web(page, photos, sources, search_calls, import_calls, import_response=None, albums_after=None):
    import json as _json

    def search_route(route):
        body = route.request.post_data_json or {}
        search_calls.append(body)
        route.fulfill(status=200, content_type="application/json",
                      body=_json.dumps({"query": body.get("query"), "photos": photos, "count": len(photos),
                                        "sources": sources}))

    def proxy_route(route):
        route.fulfill(status=200, content_type="image/png", body=_web_png())

    def import_route(route):
        body = route.request.post_data_json or {}
        import_calls.append(body)
        resp = import_response or {"ok": True, "album": body.get("album"), "requested": len(body.get("urls") or []),
                                   "downloaded": len(body.get("urls") or []), "imported": len(body.get("urls") or []),
                                   "failed": [], "dry_run": False}
        route.fulfill(status=200, content_type="application/json", body=_json.dumps(resp))

    page.route("**/api/web-photos/search", search_route)
    page.route("**/api/web-photos/proxy**", proxy_route)
    page.route("**/api/web-photos/import", import_route)


def _web_fixture_photos():
    srcs = [("bollywoodhungama", "Bollywood Hungama", "BH"), ("ragalahari", "Ragalahari", "RL"),
            ("idlebrain", "Idlebrain", "IB"), ("gethucinema", "Gethu Cinema", "GC")]
    photos = []
    for i in range(8):
        sid, label, short = srcs[i % 4]
        url = f"https://example.com/{sid}/photo-{i + 1}.jpg"
        photos.append({"url": url, "source": sid, "source_label": label, "source_short": short,
                       "page": "", "title": f"Photo {i + 1}", "width": 800, "height": 1200, "bytes": 200000,
                       "kind": "jpg", "proxy_url": "/api/web-photos/proxy?url=" + url})
    return photos


WEB_FIXTURE_SOURCES = {
    "bollywoodhungama": {"status": "ok", "count": 2, "found": 20, "message": "Celebrity page: Kavya", "label": "Bollywood Hungama"},
    "ragalahari": {"status": "ok", "count": 2, "found": 10, "message": "Profile: Kavya", "label": "Ragalahari"},
    "idlebrain": {"status": "empty", "count": 0, "found": 0, "message": "No Idlebrain gallery pages mention Kavya", "label": "Idlebrain"},
    "gethucinema": {"status": "blocked", "count": 0, "found": 0, "message": "HTTP 403", "label": "Gethu Cinema"},
}


# --- Homepage sections: Stories | Actresses | Photos ---------------------------

def _home_widths(page, selector):
    return page.locator(selector).first.bounding_box()["width"]


def test_story_panel_has_only_two_tabs_and_homepage_has_three_sections(page, base_url):
    open_home(page, base_url)
    labels = [t.strip() for t in page.locator("#sectionSwitch .seg-btn").all_text_contents()]
    assert labels == ["Stories", "Actresses", "Photos"], labels
    expect(page.locator("#sectionStoriesBtn")).to_have_class(re.compile(r"\bactive\b"))
    expect(page.locator("#galleryWrap")).to_be_visible()
    expect(page.locator(CARDS)).to_have_count(len(ACTIVE_ACTRESSES))
    page.set_viewport_size({"width": 1280, "height": 800})
    add_btn = page.locator("#addStoryBtn")
    expect(add_btn).to_be_visible()
    add_box = add_btn.bounding_box()
    assert add_box and add_box["x"] + add_box["width"] <= 1280 + 1, add_box

    open_story(page, "fx-kavya")
    page.locator("#readerPhotosPanelBtn").click()
    expect(page.locator("#photosPanel")).to_be_visible()
    tabs = page.locator("#photosPanelTabs .seg-btn")
    assert [t.strip().split(" (")[0] for t in tabs.all_text_contents()] == ["Story Photos", "Apple Photos"]
    expect(page.locator("#panelTabWeb")).to_have_count(0)
    expect(page.locator("#panelWebPane")).to_have_count(0)
    expect(page.locator("#readerOverlay #panelWebFetchBtn")).to_have_count(0)
    assert not page.errors, page.errors


def test_homepage_section_switch_stays_reachable_on_mobile(page, base_url):
    page.set_viewport_size({"width": 390, "height": 844})
    open_home(page, base_url)
    switch = page.locator("#sectionSwitch")
    expect(switch).to_be_visible()
    box = switch.bounding_box()
    assert box and box["width"] > 80 and box["height"] > 16, box
    page.locator("#sectionActressesBtn").click()
    expect(page.locator("#actressesWrap")).to_be_visible()
    expect(page).to_have_url(re.compile(r"#section=actresses$"))
    page.locator("#sectionPhotosBtn").click()
    expect(page.locator("#photosWrap")).to_be_visible()
    expect(page).to_have_url(re.compile(r"#section=photos"))
    page.locator("#sectionStoriesBtn").click()
    expect(page.locator("#galleryWrap")).to_be_visible()
    add_btn = page.locator("#addStoryBtn")
    expect(add_btn).to_be_visible()
    add_box = add_btn.bounding_box()
    assert add_box and add_box["x"] + add_box["width"] <= 390 + 1, add_box


def test_actresses_section_groups_filters_and_jumps_to_find_web(page, base_url):
    album_calls = []
    mock_apple_photos(page, ["Kavya", "Ananya"], 3, album_calls)
    open_home(page, base_url)
    story_name_style = "el => { const s = getComputedStyle(el); return [s.fontFamily, s.fontSize, s.fontWeight, s.color, s.textAlign]; }"
    expected_font = page.locator("#photoGrid .card-hover-story-name").first.evaluate(story_name_style)
    page.locator("#sectionActressesBtn").click()
    expect(page.locator("#actressesWrap")).to_be_visible()
    expect(page.locator("#galleryWrap")).to_be_hidden()
    cards = page.locator("#actressGrid .actress-card")
    expect(cards).to_have_count(len(ACTIVE_ACTRESSES))
    names = cards.evaluate_all("els => els.map(e => e.dataset.actress)")
    assert names == sorted(ACTIVE_ACTRESSES), names
    assert "Tara" not in names  # backlog stories are not grouped
    expect(page.locator("#actressGrid .actress-card", has_text="Kavya")).to_contain_text("1 story")

    # Actress cards mirror story cards: photo only at rest, details only on hover.
    kavya = page.locator('#actressGrid .actress-card[data-actress="Kavya"]')
    page.mouse.move(0, 0)
    expect(kavya.locator(".actress-card-info")).to_have_count(0)
    expect(kavya.locator(".actress-card-badge")).to_have_count(0)
    assert kavya.locator(":scope > *").count() == 2  # photo frame plus the name below
    assert not kavya.get_attribute("title")
    layer = kavya.locator(".card-hover-layer")
    below_name = kavya.locator(".card-hover-story-name")
    assert float(layer.evaluate("el => getComputedStyle(el).opacity")) == 0
    expect(below_name).to_have_css("opacity", "0")
    kavya.hover()
    expect(layer).to_have_css("opacity", "1")
    expect(below_name).to_have_css("opacity", "1")
    name = kavya.locator(".actress-hover-name")
    story_count = kavya.locator(".actress-story-count")
    photo_count = kavya.locator(".actress-photo-count")
    expect(name).to_be_visible()
    expect(name).to_have_text("Kavya")
    expect(below_name).to_be_visible()
    expect(below_name).to_have_text("Kavya")
    expect(story_count).to_be_visible()
    expect(story_count).to_have_text("1 story")
    expect(photo_count).to_be_visible()
    expect(photo_count).to_have_text(re.compile(r"^\d+ photos?$"))
    frame = kavya.locator(".photo-media").bounding_box()
    nb, sb, pb = name.bounding_box(), story_count.bounding_box(), photo_count.bounding_box()
    below_box = below_name.bounding_box()
    mid_x = frame["x"] + frame["width"] / 2
    mid_y = frame["y"] + frame["height"] / 2
    # Name bottom-left, story count bottom-right, photo count top-left.
    assert nb["x"] < mid_x and nb["y"] > mid_y, (nb, frame)
    assert sb["x"] >= mid_x and sb["y"] > mid_y, (sb, frame)
    assert pb["x"] < mid_x and pb["y"] < mid_y, (pb, frame)
    assert nb["x"] + nb["width"] <= sb["x"] + 1
    # Actress name below the card uses the same font as story names.
    assert below_box["y"] >= frame["y"] + frame["height"] - 1
    assert below_name.evaluate(story_name_style) == expected_font
    # Same badge look as the story cards' photo count pill.
    badge_style = "el => { const s = getComputedStyle(el); return [s.borderRadius, s.color, s.fontSize, s.fontWeight]; }"
    story_badge = page.locator("#photoGrid .card-photo-count").first
    assert photo_count.evaluate(badge_style) == story_badge.evaluate(badge_style)
    page.mouse.move(0, 0)
    expect(layer).to_have_css("opacity", "0")
    expect(page).to_have_url(re.compile(r"#section=actresses$"))

    # Sorting options for actresses.
    opts = page.locator("#sortSelect option").all_text_contents()
    assert opts == ["Actress A–Z", "Actress Z–A", "Most Stories", "Most Photos", "Randomize"], opts
    page.locator("#sortSelect").select_option("za")
    assert cards.evaluate_all("els => els.map(e => e.dataset.actress)") == sorted(ACTIVE_ACTRESSES, reverse=True)

    # Actress cards follow the homepage S / M / L / XL pill.
    page.locator('#homeCardSizeGroup .size-pill-btn[data-size="1"]').click()
    small = _home_widths(page, "#actressGrid .actress-card")
    page.locator('#homeCardSizeGroup .size-pill-btn[data-size="4"]').click()
    big = _home_widths(page, "#actressGrid .actress-card")
    assert big > small * 1.5, (small, big)
    page.locator('#homeCardSizeGroup .size-pill-btn[data-size="3"]').click()

    # Open one actress -> only her stories.
    page.locator("#sortSelect").select_option("az")
    page.locator('#actressGrid .actress-card[data-actress="Kavya"]').click()
    expect(page.locator("#actressDetailBar")).to_be_visible()
    expect(page.locator("#actressGrid")).to_be_hidden()
    expect(page.locator("#actressStoryGrid .photo-card")).to_have_count(1)
    assert page.locator("#actressStoryGrid .photo-card").first.get_attribute("data-id") == "fx-kavya"
    expect(page.locator("#actressDetailTitle")).to_have_text("Kavya")

    # Browser Back returns to all actresses.
    page.go_back()
    expect(page.locator("#actressGrid .actress-card")).to_have_count(len(ACTIVE_ACTRESSES))
    expect(page.locator("#actressDetailBar")).to_be_hidden()
    page.go_forward()
    expect(page.locator("#actressDetailTitle")).to_have_text("Kavya")

    # Opening a story from the filtered view and going back keeps the actress view.
    page.locator("#actressStoryGrid .photo-card").first.click()
    expect(page.locator("#readerOverlay")).to_be_visible()
    page.go_back()
    expect(page.locator("#readerOverlay")).to_be_hidden()
    expect(page.locator("#actressDetailTitle")).to_have_text("Kavya")

    # Find Web Photos jumps to Photos -> Find Web pre-filled with her name.
    page.locator("#actressFindWebBtn").click()
    expect(page.locator("#photosWrap")).to_be_visible()
    expect(page.locator("#photosFindWebPane")).to_be_visible()
    expect(page.locator("#sectionPhotosBtn")).to_have_class(re.compile(r"\bactive\b"))
    expect(page.locator("#panelWebQuery")).to_have_value("Kavya")
    expect(page.locator("#panelWebAlbum")).to_have_value("Kavya")
    expect(page.locator("#photosWebActressPick")).to_have_value("Kavya")
    expect(page).to_have_url(re.compile(r"#section=photos"))

    # Back returns to Kavya's stories.
    page.go_back()
    expect(page.locator("#actressDetailTitle")).to_have_text("Kavya")
    page.locator("#actressBackBtn").click()
    expect(page.locator("#actressGrid .actress-card")).to_have_count(len(ACTIVE_ACTRESSES))

    # Stories section restores the story sort options.
    page.locator("#sectionStoriesBtn").click()
    expect(page.locator("#galleryWrap")).to_be_visible()
    expect(page.locator(CARDS)).to_have_count(len(ACTIVE_ACTRESSES))
    assert "Randomize" in page.locator("#sortSelect option").all_text_contents()
    assert not page.errors, page.errors


def open_photos_find_web(page):
    page.locator("#sectionPhotosBtn").click()
    expect(page.locator("#photosWrap")).to_be_visible()
    page.locator("#photosTabWeb").click()
    expect(page.locator("#photosFindWebPane")).to_be_visible()


def test_photos_find_web_search_select_and_grid_size(page, base_url):
    search_calls, import_calls, album_calls = [], [], []
    mock_apple_photos(page, ["Kavya", "Kavya Album"], 4, album_calls)
    mock_find_web(page, _web_fixture_photos(), WEB_FIXTURE_SOURCES, search_calls, import_calls)

    open_home(page, base_url)
    open_photos_find_web(page)
    expect(page.locator("#panelWebQuery")).to_have_value("")
    checks = page.locator("#panelWebSources input[data-web-source]")
    expect(checks).to_have_count(4)
    assert all(checks.evaluate_all("els => els.map(e => e.checked)"))
    pick_opts = page.locator("#photosWebActressPick option").all_text_contents()
    assert "Kavya" in pick_opts and "Ananya" in pick_opts, pick_opts
    page.locator("#photosWebActressPick").select_option("Kavya")
    expect(page.locator("#panelWebQuery")).to_have_value("Kavya")
    expect(page.locator("#panelWebAlbum")).to_have_value("Kavya")
    expect(page.locator("#panelWebAlbum")).to_have_attribute("list", "photosAlbumDatalist")

    page.locator('#panelWebSources input[data-web-source="gethucinema"]').uncheck()
    page.locator("#panelWebFetchBtn").click()
    expect(page.locator("#panelWebGrid .web-panel-card")).to_have_count(8)
    assert search_calls[0]["query"] == "Kavya"
    assert search_calls[0]["sources"] == ["bollywoodhungama", "ragalahari", "idlebrain"]
    badge_text = page.locator("#panelWebBadges .web-src-badge").all_text_contents()
    assert "Bollywood Hungama: 2" in badge_text
    assert "Idlebrain: 0" in badge_text
    assert any(t.startswith("Gethu Cinema: blocked") for t in badge_text)
    assert page.locator("#panelWebGrid .web-src-tag").all_text_contents()[:4] == ["BH", "RL", "IB", "GC"]
    assert page.locator("#panelWebGrid .web-panel-card img").first.get_attribute("src").startswith("/api/web-photos/proxy?url=")

    cards = page.locator("#panelWebGrid .web-panel-card")
    cards.nth(0).click()
    cards.nth(3).click()
    expect(page.locator("#panelWebSelectedCount")).to_have_text("2 selected")
    page.locator("#panelWebSelectAllBtn").click()
    expect(page.locator("#panelWebSelectedCount")).to_have_text("8 selected")
    page.locator("#panelWebClearBtn").click()
    expect(page.locator("#panelWebImportBtn")).to_be_disabled()

    # Grid follows the homepage S / M / L / XL pill.
    cols = {}
    for size in ("1", "2", "3", "4"):
        page.locator(f'#homeCardSizeGroup .size-pill-btn[data-size="{size}"]').click()
        cols[size] = grid_cols(page, "#panelWebGrid")
    assert cols["1"] > cols["2"] > cols["4"], cols
    page.locator('#homeCardSizeGroup .size-pill-btn[data-size="3"]').click()

    cards.nth(1).hover()
    cards.nth(1).locator(".web-preview-btn").click()
    expect(page.locator("#lightboxOverlay")).to_be_visible()
    expect(page.locator("#lightboxSetCover")).to_be_hidden()
    page.locator("#lightboxClose").click()
    assert not page.errors, page.errors


def test_photos_find_web_import_selected_goes_to_apple_photos_album_not_story(page, base_url, gallery_server):
    import json as _json
    search_calls, import_calls, album_calls = [], [], []
    mock_apple_photos(page, ["Kavya"], 4, album_calls)
    mock_find_web(page, _web_fixture_photos(), WEB_FIXTURE_SOURCES, search_calls, import_calls)
    with open(gallery_server.data_file, encoding="utf-8") as f:
        before = _json.load(f)

    open_home(page, base_url)
    open_photos_find_web(page)
    page.locator("#panelWebQuery").fill("Kavya")
    page.locator("#panelWebFetchBtn").click()
    expect(page.locator("#panelWebGrid .web-panel-card")).to_have_count(8)
    cards = page.locator("#panelWebGrid .web-panel-card")
    cards.nth(0).click()
    cards.nth(2).click()
    page.locator("#panelWebAlbum").fill("Kavya Web")
    page.locator("#panelWebImportBtn").click()
    expect(page.locator("#panelWebResult")).to_contain_text("Imported 2 photos into Apple Photos album “Kavya Web”")
    assert len(import_calls) == 1
    assert import_calls[0]["album"] == "Kavya Web"
    assert import_calls[0]["urls"] == ["https://example.com/bollywoodhungama/photo-1.jpg",
                                       "https://example.com/idlebrain/photo-3.jpg"]
    expect(page.locator("#panelWebSelectedCount")).to_have_text("0 selected")

    with open(gallery_server.data_file, encoding="utf-8") as f:
        after = _json.load(f)
    def photos(db):
        return [{k: s.get(k) for k in ("id", "gallery_paths", "cover_path", "html_path", "pdf_path")} for s in db["stories"]]
    assert photos(before) == photos(after)
    assert not any("example.com" in _json.dumps(s.get("gallery_paths", [])) for s in after["stories"])
    assert not page.errors, page.errors


def test_photos_find_web_reports_failed_search(page, base_url):
    album_calls = []
    mock_apple_photos(page, ["Kavya"], 4, album_calls)
    page.route("**/api/web-photos/search", lambda route: route.fulfill(
        status=200, content_type="application/json",
        body='{"query":"Kavya","photos":[],"count":0,"sources":{"ragalahari":{"status":"empty","count":0,"message":"No match"}}}'))
    open_home(page, base_url)
    open_photos_find_web(page)
    page.locator("#panelWebQuery").fill("Kavya")
    page.locator("#panelWebFetchBtn").click()
    expect(page.locator("#panelWebScroll .ap-status")).to_contain_text("No usable photos found")
    expect(page.locator("#panelWebBadges .web-src-badge")).to_have_text(["Ragalahari: 0"])
    expect(page.locator("#panelWebFetchBtn")).to_be_enabled()

    page.route("**/api/web-photos/import", lambda route: route.fulfill(
        status=500, content_type="application/json", body='{"error":"Photos is not responding"}'))
    assert not page.errors, page.errors


def _dl_fixture():
    items = []
    spec = [("a1.jpg", "", 3000, 500000), ("b2.png", "", 2000, 900000), ("c3.webp", "", 1000, 100000),
            ("pinterest-images/p1.jpg", "pinterest-images", 4000, 700000),
            ("pinterest-images/kajal/p2.jpg", "pinterest-images/kajal", 500, 800000)]
    for rel, folder, mtime, size in spec:
        items.append({"rel_path": rel, "name": rel.split("/")[-1], "folder": folder, "size": size, "mtime": mtime,
                      "ext": rel.rsplit(".", 1)[-1], "url": "/api/downloads/file?path=" + rel})
    folders = [{"id": "all", "label": "All folders", "count": 5}, {"id": "root", "label": "Downloads (root)", "count": 3},
               {"id": "pinterest-images", "label": "pinterest-images", "count": 2},
               {"id": "pinterest-images/kajal", "label": "pinterest-images/kajal", "count": 1}]
    return items, folders


def mock_downloads(page, list_calls, import_calls, import_response=None):
    import json as _json
    from urllib.parse import parse_qs, urlparse
    items, folders = _dl_fixture()

    def images_route(route):
        qs = parse_qs(urlparse(route.request.url).query)
        folder = (qs.get("folder") or ["all"])[0]
        sort = (qs.get("sort") or ["newest"])[0]
        list_calls.append({"folder": folder, "sort": sort})
        sel = list(items)
        if folder == "root":
            sel = [i for i in sel if not i["folder"]]
        elif folder not in ("all", ""):
            sel = [i for i in sel if i["folder"] == folder or i["folder"].startswith(folder + "/")]
        if sort == "newest":
            sel.sort(key=lambda i: -i["mtime"])
        elif sort == "oldest":
            sel.sort(key=lambda i: i["mtime"])
        elif sort == "name":
            sel.sort(key=lambda i: i["name"])
        elif sort == "size":
            sel.sort(key=lambda i: -i["size"])
        route.fulfill(status=200, content_type="application/json",
                      body=_json.dumps({"folder": folder, "sort": sort, "images": sel, "count": len(sel),
                                        "total": len(items), "folders": folders, "exists": True}))

    def import_route(route):
        body = route.request.post_data_json or {}
        import_calls.append(body)
        paths = body.get("paths") or []
        resp = import_response or {"ok": True, "album": body.get("album"), "requested": len(paths), "valid": len(paths),
                                   "imported": len(paths), "failed": [], "move_to_trash": bool(body.get("move_to_trash")),
                                   "trashed": len(paths) if body.get("move_to_trash") else 0, "dry_run": False}
        route.fulfill(status=200, content_type="application/json", body=_json.dumps(resp))

    page.route("**/api/downloads/images**", images_route)
    page.route("**/api/downloads/file**", lambda route: route.fulfill(status=200, content_type="image/png", body=_web_png()))
    page.route("**/api/downloads/import", import_route)
    page.route("**/api/apple-photos/albums*", lambda route: route.fulfill(
        status=200, content_type="application/json", body='{"albums":["Kavya","Ananya"]}'))


def test_photos_from_downloads_filter_sort_select_import(page, base_url):
    list_calls, import_calls = [], []
    mock_downloads(page, list_calls, import_calls)
    open_home(page, base_url)
    page.locator("#sectionPhotosBtn").click()
    page.locator("#photosTabDownloads").click()
    expect(page.locator("#photosDownloadsPane")).to_be_visible()
    expect(page.locator("#photosFindWebPane")).to_be_hidden()
    expect(page).to_have_url(re.compile(r"#section=photos&tab=downloads"))
    cards = page.locator("#dlGrid .dl-card")
    expect(cards).to_have_count(5)
    assert cards.evaluate_all("els => els.map(e => e.dataset.dl)")[0] == "pinterest-images/p1.jpg"  # newest first
    folder_opts = page.locator("#dlFolderSelect option").all_text_contents()
    assert folder_opts[0].startswith("All folders") and folder_opts[1].startswith("Downloads (root)"), folder_opts
    assert any(o.startswith("pinterest-images/kajal") for o in folder_opts)

    # Move to Trash is unchecked by default.
    expect(page.locator("#dlMoveToTrash")).not_to_be_checked()
    expect(page.locator("#dlImportBtn")).to_be_disabled()

    page.locator("#dlFolderSelect").select_option("pinterest-images")
    expect(cards).to_have_count(2)
    assert list_calls[-1]["folder"] == "pinterest-images"
    page.locator("#dlFolderSelect").select_option("all")
    expect(cards).to_have_count(5)

    page.locator("#dlSortSelect").select_option("name")
    expect(cards.first).to_have_attribute("data-dl", "a1.jpg")
    assert list_calls[-1]["sort"] == "name"
    page.locator("#dlSortSelect").select_option("size")
    expect(cards.first).to_have_attribute("data-dl", "b2.png")
    page.locator("#dlRefreshBtn").click()
    expect(cards).to_have_count(5)

    cards.nth(0).click()
    cards.nth(2).click()
    expect(page.locator("#dlSelectedCount")).to_have_text("2 selected")
    expect(cards.nth(0)).to_have_class(re.compile(r"\bis-selected\b"))
    cards.nth(0).click()
    expect(page.locator("#dlSelectedCount")).to_have_text("1 selected")
    page.locator("#dlSelectAllBtn").click()
    expect(page.locator("#dlSelectedCount")).to_have_text("5 selected")
    page.locator("#dlClearBtn").click()
    expect(page.locator("#dlSelectedCount")).to_have_text("0 selected")

    cols = {}
    for size in ("1", "4"):
        page.locator(f'#homeCardSizeGroup .size-pill-btn[data-size="{size}"]').click()
        cols[size] = grid_cols(page, "#dlGrid")
    assert cols["1"] > cols["4"], cols
    page.locator('#homeCardSizeGroup .size-pill-btn[data-size="3"]').click()

    cards.nth(1).click()
    cards.nth(3).click()
    page.locator("#dlAlbum").fill("Ananya")
    page.locator("#dlImportBtn").click()
    expect(page.locator("#dlResult")).to_contain_text("Imported 2 photos into Apple Photos album “Ananya”")
    assert len(import_calls) == 1
    assert import_calls[0]["album"] == "Ananya"
    assert len(import_calls[0]["paths"]) == 2
    assert import_calls[0]["move_to_trash"] is False
    expect(page.locator("#dlSelectedCount")).to_have_text("0 selected")

    # Reload keeps the Photos → From Downloads section from the URL hash.
    page.reload()
    expect(page.locator("#photosDownloadsPane")).to_be_visible()
    assert not page.errors, page.errors


def test_downloads_endpoints_scan_traversal_and_dry_run_import(base_url, gallery_server):
    import json as _json
    import os
    import urllib.error
    import urllib.request
    from urllib.parse import quote

    home = os.path.join(gallery_server.root, "home")
    dl = os.path.join(home, "Downloads")
    os.makedirs(os.path.join(dl, "pinterest-images"), exist_ok=True)
    png = _web_png()
    for rel in ["one.png", "two.png", "pinterest-images/three.png", ".hidden.png", "notes.txt"]:
        with open(os.path.join(dl, rel), "wb") as f:
            f.write(png if rel.endswith(".png") else b"hello")
    outside = os.path.join(home, "outside.png")
    with open(outside, "wb") as f:
        f.write(png)
    link = os.path.join(dl, "escape.png")
    if not os.path.lexists(link):
        os.symlink(outside, link)

    def get(path):
        try:
            with urllib.request.urlopen(base_url + path, timeout=10) as r:
                return r.status, r.headers.get("Content-Type"), r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers.get("Content-Type"), e.read()

    def post(path, payload):
        req = urllib.request.Request(base_url + path, data=_json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, _json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, _json.loads(e.read())

    status, _, body = get("/api/downloads/images")
    assert status == 200
    data = _json.loads(body)
    rels = sorted(i["rel_path"] for i in data["images"])
    assert rels == ["one.png", "pinterest-images/three.png", "two.png"], rels
    ids = [f["id"] for f in data["folders"]]
    assert ids[:2] == ["all", "root"] and "pinterest-images" in ids
    status, _, body = get("/api/downloads/images?folder=root")
    assert sorted(i["rel_path"] for i in _json.loads(body)["images"]) == ["one.png", "two.png"]
    status, _, body = get("/api/downloads/images?folder=pinterest-images&sort=name")
    assert [i["rel_path"] for i in _json.loads(body)["images"]] == ["pinterest-images/three.png"]
    status, _, _ = get("/api/downloads/images?folder=" + quote("../", safe=""))
    assert status == 400

    status, ctype, body = get("/api/downloads/file?path=one.png")
    assert status == 200 and ctype == "image/png" and body == png
    for bad in ["../outside.png", "../../etc/hosts", "/etc/hosts", "escape.png", ".hidden.png", "notes.txt", "missing.png"]:
        status, _, _ = get("/api/downloads/file?path=" + quote(bad, safe=""))
        assert status in (403, 404), (bad, status)

    status, res = post("/api/downloads/import", {"album": "Test Album", "dry_run": True, "move_to_trash": True,
                                                 "paths": ["one.png", "../outside.png", "escape.png", "notes.txt"]})
    assert status == 200, res
    assert res["dry_run"] is True and res["imported"] == 0 and res["would_import"] == 1 and res["trashed"] == 0
    assert len(res["failed"]) == 3
    assert os.path.exists(os.path.join(dl, "one.png"))
    assert not os.path.isdir(os.path.join(home, ".Trash")) or "one.png" not in os.listdir(os.path.join(home, ".Trash"))
    status, res = post("/api/downloads/import", {"album": "", "paths": ["one.png"], "dry_run": True})
    assert status == 400
    status, res = post("/api/downloads/import", {"album": "X", "paths": [], "dry_run": True})
    assert status == 400


# --- From Downloads: Move to Trash (without importing) -------------------------

def test_downloads_move_to_trash_button_confirm_and_removal(page, base_url):
    import json as _json
    list_calls, import_calls, trash_calls = [], [], []
    mock_downloads(page, list_calls, import_calls)
    trashed = set()

    # Make the listing reflect items already moved to Trash.
    def images_route(route):
        from urllib.parse import parse_qs, urlparse
        items, folders = _dl_fixture()
        qs = parse_qs(urlparse(route.request.url).query)
        folder = (qs.get("folder") or ["all"])[0]
        list_calls.append({"folder": folder})
        items = [i for i in items if i["rel_path"] not in trashed]
        sel = items
        if folder == "root":
            sel = [i for i in items if not i["folder"]]
        elif folder not in ("all", ""):
            sel = [i for i in items if i["folder"] == folder or i["folder"].startswith(folder + "/")]
        sel = sorted(sel, key=lambda i: -i["mtime"])
        route.fulfill(status=200, content_type="application/json",
                      body=_json.dumps({"folder": folder, "sort": "newest", "images": sel, "count": len(sel),
                                        "total": len(items), "folders": folders, "exists": True}))

    def trash_route(route):
        body = route.request.post_data_json or {}
        trash_calls.append(body)
        paths = body.get("paths") or []
        trashed.update(paths)
        route.fulfill(status=200, content_type="application/json",
                      body=_json.dumps({"ok": True, "dry_run": False, "trashed": len(paths), "failed": [],
                                        "trashed_paths": paths}))

    page.route("**/api/downloads/images**", images_route)
    page.route("**/api/downloads/trash", trash_route)

    open_home(page, base_url)
    page.locator("#sectionPhotosBtn").click()
    page.locator("#photosTabDownloads").click()
    cards = page.locator("#dlGrid .dl-card")
    expect(cards).to_have_count(5)
    trash_btn = page.locator("#dlTrashBtn")
    expect(trash_btn).to_be_visible()
    expect(trash_btn).to_be_disabled()
    expect(trash_btn).to_have_text("Move to Trash")
    # Sits beside the import button in the action bar.
    ib = page.locator("#dlImportBtn").bounding_box()
    tb = trash_btn.bounding_box()
    assert tb["x"] >= ib["x"] + ib["width"] - 1 and abs(tb["y"] - ib["y"]) < 12, (ib, tb)

    cards.nth(0).click()
    cards.nth(1).click()
    expect(trash_btn).to_be_enabled()
    expect(trash_btn).to_have_text("Move to Trash (2)")

    # Moves to Trash immediately with no confirmation popup.
    dialogs = []
    def on_dialog(d):
        dialogs.append(d.message)
        d.dismiss()
    page.on("dialog", on_dialog)
    chosen = [cards.nth(0).get_attribute("data-dl"), cards.nth(1).get_attribute("data-dl")]
    trash_btn.click()
    expect(page.locator("#dlResult")).to_contain_text("Moved 2 photos to Trash")
    assert dialogs == [], dialogs
    assert len(trash_calls) == 1
    assert sorted(trash_calls[0]["paths"]) == sorted(chosen)
    assert not trash_calls[0].get("dry_run")
    expect(cards).to_have_count(3)
    for rel in chosen:
        expect(page.locator(f'#dlGrid .dl-card[data-dl="{rel}"]')).to_have_count(0)
    expect(page.locator("#dlSelectedCount")).to_have_text("0 selected")
    expect(trash_btn).to_be_disabled()
    assert import_calls == []  # nothing was imported into Apple Photos
    assert not page.errors, page.errors


def test_downloads_trash_endpoint_validation_and_dry_run(base_url, gallery_server):
    import json as _json
    import os
    import urllib.error
    import urllib.request

    home = os.path.join(gallery_server.root, "home")
    dl = os.path.join(home, "Downloads")
    os.makedirs(dl, exist_ok=True)
    png = _web_png()
    for rel in ["trash-a.png", "trash-b.png", ".trash-hidden.png", "trash-notes.txt"]:
        with open(os.path.join(dl, rel), "wb") as f:
            f.write(png if rel.endswith(".png") else b"hello")
    outside = os.path.join(home, "trash-outside.png")
    with open(outside, "wb") as f:
        f.write(png)
    link = os.path.join(dl, "trash-escape.png")
    if not os.path.lexists(link):
        os.symlink(outside, link)
    trash_dir = os.path.join(home, ".Trash")
    trash_before = sorted(os.listdir(trash_dir)) if os.path.isdir(trash_dir) else []

    def post(payload):
        req = urllib.request.Request(base_url + "/api/downloads/trash", data=_json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, _json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, _json.loads(e.read())

    status, res = post({"paths": []})
    assert status == 400
    status, res = post({})
    assert status == 400
    status, res = post({"paths": "trash-a.png"})
    assert status == 400

    status, res = post({"paths": ["trash-a.png", "../trash-outside.png", "trash-escape.png", ".trash-hidden.png",
                                  "trash-notes.txt", "trash-missing.png"], "dry_run": True})
    assert status == 200, res
    assert res["dry_run"] is True and res["would_trash"] == 1 and res["trashed"] == 0
    assert sorted(f["path"] for f in res["failed"]) == sorted(
        ["../trash-outside.png", "trash-escape.png", ".trash-hidden.png", "trash-notes.txt", "trash-missing.png"])
    # dry_run moved nothing.
    for p in [os.path.join(dl, "trash-a.png"), os.path.join(dl, ".trash-hidden.png"), os.path.join(dl, "trash-notes.txt"),
              outside, link]:
        assert os.path.lexists(p), p
    trash_after = sorted(os.listdir(trash_dir)) if os.path.isdir(trash_dir) else []
    assert trash_after == trash_before


def test_downloads_inline_size_pill_and_full_size_lightbox(page, base_url):
    list_calls, import_calls = [], []
    mock_downloads(page, list_calls, import_calls)
    open_home(page, base_url)
    page.locator("#sectionPhotosBtn").click()
    page.locator("#photosTabDownloads").click()
    cards = page.locator("#dlGrid .dl-card")
    expect(cards).to_have_count(5)

    # S / M / L / XL pill right inside the From Downloads control bar.
    pill = page.locator("#photosDownloadsPane #dlSizeGroup")
    expect(pill).to_be_visible()
    expect(pill.locator(".size-pill-btn")).to_have_count(4)
    widths = {}
    cols = {}
    for size in ("1", "2", "3", "4"):
        pill.locator(f'.size-pill-btn[data-size="{size}"]').click()
        expect(pill.locator(f'.size-pill-btn[data-size="{size}"]')).to_have_attribute("aria-pressed", "true")
        # Stays in sync with the toolbar sizer.
        expect(page.locator(f'#homeCardSizeGroup .size-pill-btn[data-size="{size}"]')).to_have_attribute("aria-pressed", "true")
        page.wait_for_timeout(100)
        widths[size] = cards.first.bounding_box()["width"]
        cols[size] = grid_cols(page, "#dlGrid")
    assert widths["1"] < widths["2"] < widths["3"] < widths["4"], widths
    assert cols["1"] > cols["4"], cols
    pill.locator('.size-pill-btn[data-size="3"]').click()

    # Full-size preview via the visible "Full size" button.
    order = cards.evaluate_all("els => els.map(e => e.dataset.dl)")
    cards.nth(1).hover()
    btn = cards.nth(1).locator(".dl-preview-btn")
    expect(btn).to_be_visible()
    btn.click()
    lb = page.locator("#lightboxOverlay")
    expect(lb).to_be_visible()
    expect(page.locator("#lightboxCounter")).to_have_text("2 / 5")
    expect(page.locator("#lightboxSetCover")).to_be_hidden()
    expect(page.locator("#lightboxRemovePhoto")).to_be_hidden()
    cap = page.locator("#lightboxCaption")
    expect(cap).to_be_visible()
    expect(cap).to_contain_text(order[1].split("/")[-1])
    expect(cap).to_contain_text("KB")
    # Opening the preview did not change selection.
    expect(page.locator("#dlSelectedCount")).to_have_text("0 selected")

    # Arrow buttons and keyboard navigation through the visible photos.
    page.locator("#lightboxNext").click()
    expect(page.locator("#lightboxCounter")).to_have_text("3 / 5")
    expect(cap).to_contain_text(order[2].split("/")[-1])
    page.keyboard.press("ArrowRight")
    expect(page.locator("#lightboxCounter")).to_have_text("4 / 5")
    page.keyboard.press("ArrowLeft")
    page.locator("#lightboxPrev").click()
    expect(page.locator("#lightboxCounter")).to_have_text("2 / 5")

    # Select / Selected toggle inside the lightbox marks the photo without closing.
    sel_btn = page.locator("#lightboxDlSelect")
    expect(sel_btn).to_be_visible()
    expect(sel_btn).to_contain_text("Select")
    sel_btn.click()
    expect(sel_btn).to_have_text("☑ Selected")
    expect(sel_btn).to_have_attribute("aria-pressed", "true")
    expect(lb).to_be_visible()
    page.keyboard.press("ArrowRight")
    expect(sel_btn).to_have_text("☐ Select")
    sel_btn.click()
    expect(sel_btn).to_have_text("☑ Selected")

    # Escape closes only the lightbox and stays in From Downloads.
    page.keyboard.press("Escape")
    expect(lb).to_be_hidden()
    expect(page.locator("#photosDownloadsPane")).to_be_visible()
    expect(page.locator("#dlSelectedCount")).to_have_text("2 selected")
    expect(page.locator(f'#dlGrid .dl-card[data-dl="{order[1]}"]')).to_have_class(re.compile(r"\bis-selected\b"))
    expect(page.locator(f'#dlGrid .dl-card[data-dl="{order[2]}"]')).to_have_class(re.compile(r"\bis-selected\b"))
    expect(page.locator("#dlTrashBtn")).to_have_text("Move to Trash (2)")

    # Double-click opens the full-size preview without changing selection.
    page.locator(f'#dlGrid .dl-card[data-dl="{order[4]}"] .dl-thumb img').dblclick()
    expect(lb).to_be_visible()
    expect(page.locator("#lightboxCounter")).to_have_text("5 / 5")
    page.locator("#lightboxClose").click()
    expect(lb).to_be_hidden()
    expect(page.locator("#dlSelectedCount")).to_have_text("2 selected")
    assert not page.errors, page.errors


# --- Actresses view: Shuffle ---------------------------------------------------
ACTRESS_CARDS = "#actressGrid .actress-card"


def _actress_card_names(page):
    return page.locator(ACTRESS_CARDS).evaluate_all("els => els.map(e => e.dataset.actress)")


def test_actresses_view_shuffle_button_permutes_and_sort_restores(page, base_url):
    open_home(page, base_url)
    expect(page.locator("#shuffleBtn")).to_be_visible()
    page.click("#sectionActressesBtn")
    expect(page.locator("#actressesWrap")).to_be_visible()
    shuffle = page.locator("#shuffleBtn")
    expect(shuffle).to_be_visible()
    expect(shuffle).to_have_text("🔀 Shuffle")
    expect(page.locator("#sortSelect")).to_have_value("az")
    assert _actress_card_names(page) == sorted(ACTIVE_ACTRESSES)

    shuffle.click()
    expect(page.locator("#sortSelect")).to_have_value("random")
    expect(page.locator(ACTRESS_CARDS)).to_have_count(len(ACTIVE_ACTRESSES))
    orders = {tuple(_actress_card_names(page))}
    for _ in range(20):
        shuffle.click()
        expect(page.locator(ACTRESS_CARDS)).to_have_count(len(ACTIVE_ACTRESSES))
        orders.add(tuple(_actress_card_names(page)))
    expect(page.locator("#sortSelect")).to_have_value("random")
    assert len(orders) > 1, "Shuffle never changed the actress card order"
    assert sorted(_actress_card_names(page)) == sorted(ACTIVE_ACTRESSES)

    # Shuffled order stays put while searching / clearing the search.
    shuffled = _actress_card_names(page)
    page.fill("#searchInput", "")
    page.locator("#searchInput").press("a")
    page.fill("#searchInput", "")
    assert _actress_card_names(page) == shuffled

    # Switching back to A-Z restores alphabetical order.
    page.select_option("#sortSelect", "az")
    assert _actress_card_names(page) == sorted(ACTIVE_ACTRESSES)
    page.select_option("#sortSelect", "za")
    assert _actress_card_names(page) == sorted(ACTIVE_ACTRESSES, reverse=True)
    # Picking Randomize from the sort menu shuffles too.
    page.select_option("#sortSelect", "random")
    assert sorted(_actress_card_names(page)) == sorted(ACTIVE_ACTRESSES)
    page.select_option("#sortSelect", "az")
    assert _actress_card_names(page) == sorted(ACTIVE_ACTRESSES)

    # Inside one actress's stories, Shuffle stays hidden (scoped to the grid).
    page.locator('#actressGrid .actress-card[data-actress="Kavya"]').click()
    expect(page.locator("#actressDetailBar")).to_be_visible()
    expect(shuffle).to_be_hidden()
    page.click("#actressBackBtn")
    expect(page.locator(ACTRESS_CARDS)).to_have_count(len(ACTIVE_ACTRESSES))
    expect(shuffle).to_be_visible()

    # Photos hides Shuffle; Stories shows it again.
    page.click("#sectionPhotosBtn")
    expect(shuffle).to_be_hidden()
    page.click("#sectionStoriesBtn")
    expect(shuffle).to_be_visible()
    assert page.errors == []


# Story ID reference (reader header, Edit Story modal, search) ---------------------

def _read_clipboard(page):
    try:
        page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=page.url.split("#")[0].rstrip("/"))
    except Exception:
        pass
    try:
        return page.evaluate("navigator.clipboard.readText()")
    except Exception:
        return None


def test_story_cards_do_not_show_story_id_at_rest_or_on_hover(page, base_url):
    open_home(page, base_url)
    # No story ID pills anywhere on the homepage cards.
    expect(page.locator(".photo-card .story-id-pill")).to_have_count(0)
    card = page.locator(f"{CARDS}[data-id='fx-ananya']")
    assert "fx-ananya" not in card.inner_text()
    card.hover()
    expect(card.locator(".card-hover-layer")).to_have_css("opacity", "1")
    assert "fx-ananya" not in card.inner_text()
    expect(card.locator(".story-id-pill")).to_have_count(0)

    # To Build Later cards stay free of the ID too.
    page.mouse.move(0, 0)
    page.locator('.nav-item[data-filter-type="backlog"]').click()
    backlog = page.locator(f"{CARDS}[data-id='fx-backlog']")
    expect(backlog).to_be_visible()
    backlog.hover()
    assert "fx-backlog" not in backlog.inner_text()
    expect(page.locator(".photo-card .story-id-pill")).to_have_count(0)

    # Single-actress story grid too.
    page.locator('.nav-item[data-filter-value="all"]').click()
    page.locator("#sectionActressesBtn").click()
    page.locator('#actressGrid .actress-card[data-actress="Kavya"]').click()
    acard = page.locator("#actressStoryGrid .photo-card[data-id='fx-kavya']")
    expect(acard).to_be_visible()
    acard.hover()
    assert "fx-kavya" not in acard.inner_text()
    expect(page.locator(".photo-card .story-id-pill")).to_have_count(0)
    assert page.errors == []


def test_reader_header_shows_story_id_and_click_copies(page, base_url):
    open_home(page, base_url)
    open_story(page, "fx-kavya")
    pill = page.locator("#readerStoryId")
    expect(pill).to_be_visible()
    expect(pill.locator(".story-id-pill-value")).to_have_text("fx-kavya")
    expect(pill).to_have_attribute("title", "Click to copy story ID")
    # Pill sits in the reader header bar.
    assert pill.evaluate("el => !!el.closest('.reader-bar')")

    pill.click()
    toast = page.locator("#toast")
    expect(toast).to_be_visible()
    expect(toast).to_have_text("Copied ID: fx-kavya")
    clip = _read_clipboard(page)
    if clip is not None:
        assert clip == "fx-kavya", clip
    # Reader stays open.
    expect(page.locator("#readerOverlay")).to_be_visible()

    # Moving to the next story updates the displayed ID.
    page.click("#readerNext")
    expect(pill.locator(".story-id-pill-value")).not_to_have_text("fx-kavya")
    new_id = pill.locator(".story-id-pill-value").inner_text().strip()
    assert new_id.startswith("fx-"), new_id
    assert page.errors == []


def test_reader_story_id_copy_falls_back_without_clipboard_api(page, base_url):
    page.add_init_script("Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true });")
    open_home(page, base_url)
    open_story(page, "fx-meera")
    page.locator("#readerStoryId").click()
    expect(page.locator("#toast")).to_have_text("Copied ID: fx-meera")
    expect(page.locator("#readerOverlay")).to_be_visible()
    assert page.errors == []


def test_edit_story_modal_shows_read_only_id_and_add_story_hides_it(page, base_url):
    open_home(page, base_url)
    open_story(page, "fx-priya")
    page.click("#readerEdit")
    expect(page.locator("#editorOverlay")).to_be_visible()
    expect(page.locator("#editorHeading")).to_have_text("Edit Story")
    wrap = page.locator("#editorStoryIdWrap")
    expect(wrap).to_be_visible()
    pill = page.locator("#editorStoryId")
    expect(pill.locator(".story-id-pill-value")).to_have_text("fx-priya")
    # Read-only: not an editable input.
    assert pill.evaluate("el => el.tagName") == "BUTTON"
    expect(page.locator("#editorOverlay input[value='fx-priya']:not([type=hidden])")).to_have_count(0)

    pill.click()
    expect(page.locator("#toast")).to_have_text("Copied ID: fx-priya")
    expect(page.locator("#editorOverlay")).to_be_visible()
    page.click("#editorCancel")
    expect(page.locator("#editorOverlay")).to_be_hidden()

    # Add Story: no ID yet, so the reference is hidden.
    page.click("#readerClose")
    expect(page.locator("#readerOverlay")).to_be_hidden()
    page.click("#addStoryBtn")
    expect(page.locator("#editorOverlay")).to_be_visible()
    expect(page.locator("#editorHeading")).to_have_text("Add Story")
    expect(wrap).to_be_hidden()
    page.click("#editorCancel")
    assert page.errors == []


def test_search_by_story_id_filters_to_that_story(page, base_url):
    open_home(page, base_url)
    page.fill("#searchInput", "fx-zoya")
    expect(page.locator(CARDS)).to_have_count(1)
    assert card_ids(page) == ["fx-zoya"]

    # Case-insensitive, partial, and with a leading "#".
    page.fill("#searchInput", "FX-MEER")
    expect(page.locator(CARDS)).to_have_count(1)
    assert card_ids(page) == ["fx-meera"]
    page.fill("#searchInput", "#fx-priya")
    expect(page.locator(CARDS)).to_have_count(1)
    assert card_ids(page) == ["fx-priya"]

    # Partial prefix shared by all active fixture stories.
    page.fill("#searchInput", "fx-")
    expect(page.locator(CARDS)).to_have_count(len(ACTIVE_ACTRESSES))
    assert "fx-backlog" not in card_ids(page)

    # To Build Later view.
    page.fill("#searchInput", "")
    page.locator('.nav-item[data-filter-type="backlog"]').click()
    page.fill("#searchInput", "fx-backlog")
    expect(page.locator(CARDS)).to_have_count(1)
    assert card_ids(page) == ["fx-backlog"]
    page.fill("#searchInput", "")

    # Single-actress story grid in the Actresses section.
    page.locator('.nav-item[data-filter-value="all"]').click()
    page.locator("#sectionActressesBtn").click()
    page.locator('#actressGrid .actress-card[data-actress="Kavya"]').click()
    expect(page.locator("#actressStoryGrid .photo-card")).to_have_count(1)
    page.fill("#searchInput", "fx-kavya")
    expect(page.locator("#actressStoryGrid .photo-card")).to_have_count(1)
    page.fill("#searchInput", "fx-zoya")
    expect(page.locator("#actressStoryGrid .photo-card")).to_have_count(0)
    assert page.errors == []


# English | Telugu toggle for dual-language (Telugu + Tenglish) stories ----------------

_MINI_PDF_HEX = "255044462d312e340a312030206f626a3c3c2f547970652f436174616c6f672f50616765732032203020523e3e656e646f626a0a322030206f626a3c3c2f547970652f50616765732f4b6964735b33203020525d2f436f756e7420315d3e3e656e646f626a0a332030206f626a3c3c2f547970652f506167652f506172656e742032203020522f4d65646961426f785b30203020323030203230305d3e3e656e646f626a0a747261696c65723c3c2f526f6f742031203020523e3e0a2525454f460a"


def _make_tenglish_fixture(gallery_server, sid="fx-kavya"):
    import json
    import os
    src = gallery_server.story_html_path(sid)
    dst = os.path.join(os.path.dirname(src), sid + "_tenglish.html")
    with open(src, encoding="utf-8") as f:
        html = f.read()
    html = html.replace("<body", '<body data-sg-test-variant="tenglish"', 1)
    with open(dst, "w", encoding="utf-8") as f:
        f.write(html)
    with open(src, encoding="utf-8") as f:
        primary = f.read()
    if "data-sg-test-variant" not in primary:
        with open(src, "w", encoding="utf-8") as f:
            f.write(primary.replace("<body", '<body data-sg-test-variant="telugu"', 1))
    _set_fixture_story(gallery_server, sid, tenglish_html_path=dst)
    return dst


def _frame_variant(page):
    frame = page.frame_locator("#readerFrame")
    expect(frame.locator("body")).to_be_attached()
    return frame.locator("body").get_attribute("data-sg-test-variant")


def test_html_only_story_hides_lone_html_indicator(page, base_url):
    open_home(page, base_url)
    open_story(page, "fx-meera")
    expect(page.locator("#readerFrame")).to_have_attribute("src", re.compile(r"/story-html/fx-meera"))
    expect(page.locator("#formatSwitch")).to_be_hidden()
    expect(page.locator("#segEnglish")).to_be_hidden()
    expect(page.locator("#segTelugu")).to_be_hidden()
    assert page.errors == []


def test_html_plus_pdf_story_keeps_html_pdf_toggle(page, base_url, gallery_server):
    import os
    pdf = os.path.join(gallery_server.root, "library", "fx-zoya.pdf")
    with open(pdf, "wb") as f:
        f.write(bytes.fromhex(_MINI_PDF_HEX))
    _set_fixture_story(gallery_server, "fx-zoya", pdf_path=pdf)
    open_home(page, base_url)
    open_story(page, "fx-zoya")
    expect(page.locator("#formatSwitch")).to_be_visible()
    expect(page.locator("#segHtml")).to_be_visible()
    expect(page.locator("#segPdf")).to_be_visible()
    expect(page.locator("#segEnglish")).to_be_hidden()
    expect(page.locator("#segTelugu")).to_be_hidden()
    expect(page.locator("#segHtml")).to_have_class(re.compile(r"\bactive\b"))
    page.click("#segPdf")
    expect(page.locator("#segPdf")).to_have_class(re.compile(r"\bactive\b"))
    expect(page.locator("#readerFrame")).not_to_have_attribute("src", re.compile(r"/story-html/"))
    page.wait_for_function("() => location.hash.includes('fmt=pdf')")
    page.click("#segHtml")
    expect(page.locator("#segHtml")).to_have_class(re.compile(r"\bactive\b"))
    expect(page.locator("#readerFrame")).to_have_attribute("src", re.compile(r"/story-html/fx-zoya"))
    assert page.errors == []


def test_english_telugu_toggle_switches_between_tenglish_and_telugu(page, base_url, gallery_server):
    _make_tenglish_fixture(gallery_server, "fx-kavya")
    open_home(page, base_url)
    open_story(page, "fx-kavya")

    # Toggle replaces the HTML indicator; default is Telugu.
    expect(page.locator("#formatSwitch")).to_be_visible()
    visible = page.locator("#formatSwitch .seg-btn:visible").all_text_contents()
    assert visible == ["English", "Telugu"], visible
    expect(page.locator("#segHtml")).to_be_hidden()
    expect(page.locator("#segPdf")).to_be_hidden()
    expect(page.locator("#segTelugu")).to_have_class(re.compile(r"\bactive\b"))
    expect(page.locator("#readerFrame")).to_have_attribute("src", re.compile(r"/story-html/fx-kavya(?!\?lang=en)"))
    assert _frame_variant(page) == "telugu"

    # English -> Tenglish HTML
    page.click("#segEnglish")
    expect(page.locator("#segEnglish")).to_have_class(re.compile(r"\bactive\b"))
    expect(page.locator("#segTelugu")).not_to_have_class(re.compile(r"\bactive\b"))
    expect(page.locator("#readerFrame")).to_have_attribute("src", re.compile(r"/story-html/fx-kavya\?lang=en"))
    assert _frame_variant(page) == "tenglish"
    page.wait_for_function("() => location.hash.includes('lang=en')")

    # Refresh keeps the English choice.
    page.reload()
    expect(page.locator("#readerOverlay")).to_be_visible()
    expect(page.locator("#segEnglish")).to_have_class(re.compile(r"\bactive\b"))
    expect(page.locator("#readerFrame")).to_have_attribute("src", re.compile(r"/story-html/fx-kavya\?lang=en"))
    assert _frame_variant(page) == "tenglish"

    # Telugu -> primary HTML again
    page.click("#segTelugu")
    expect(page.locator("#segTelugu")).to_have_class(re.compile(r"\bactive\b"))
    expect(page.locator("#readerFrame")).to_have_attribute("src", re.compile(r"/story-html/fx-kavya(?!\?lang=en)"))
    assert _frame_variant(page) == "telugu"
    page.wait_for_function("() => !location.hash.includes('lang=en')")

    # Switching to another story and back does not leak the English state into other stories.
    page.click("#segEnglish")
    expect(page.locator("#readerFrame")).to_have_attribute("src", re.compile(r"lang=en"))
    page.click("#readerNext")
    expect(page.locator("#readerOverlay")).to_be_visible()
    expect(page.locator("#segEnglish")).to_be_hidden()
    assert "lang=en" not in page.url, page.url
    assert page.errors == []


def test_english_variant_serves_tenglish_file_and_edits_target_it(page, base_url, gallery_server):
    import urllib.request
    dst = _make_tenglish_fixture(gallery_server, "fx-kavya")
    primary = gallery_server.story_html_path("fx-kavya")
    with open(primary, encoding="utf-8") as f:
        before_primary = f.read()
    en = urllib.request.urlopen(base_url + "/story-html/fx-kavya?lang=en").read().decode("utf-8")
    te = urllib.request.urlopen(base_url + "/story-html/fx-kavya").read().decode("utf-8")
    assert 'data-sg-test-variant="tenglish"' in en
    assert 'SG_EDIT_QS = "?lang=en"' in en
    assert 'data-sg-test-variant="telugu"' in te
    assert 'SG_EDIT_QS = ""' in te

    # A text removal issued from the English view edits only the Tenglish file.
    with open(dst, encoding="utf-8") as f:
        tenglish_before = f.read()
    marker = 'data-sg-test-variant="tenglish"'
    assert marker in tenglish_before
    import json
    req = urllib.request.Request(
        base_url + "/api/stories/fx-kavya/html-text/remove?lang=en",
        data=json.dumps({"text": marker}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    res = json.loads(urllib.request.urlopen(req).read().decode())
    assert res.get("removed") is True, res
    with open(dst, encoding="utf-8") as f:
        assert marker not in f.read()
    with open(primary, encoding="utf-8") as f:
        assert f.read() == before_primary

    # Undo restores the Tenglish file (snapshot remembers which file was edited).
    req = urllib.request.Request(
        base_url + "/api/stories/fx-kavya/html-text/undo",
        data=json.dumps({"undo_id": res.get("undo_id", "")}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    urllib.request.urlopen(req).read()
    with open(dst, encoding="utf-8") as f:
        assert f.read() == tenglish_before


# ---------------------------------------------------------------------------
# Inline Edit mode
# ---------------------------------------------------------------------------
def _inline_edit_frame(page):
    return page.frame_locator("#readerFrame")


def _enter_inline_edit(page):
    expect(page.locator("#readerInlineEditBtn")).to_be_visible()
    page.click("#readerInlineEditBtn")
    expect(page.locator("#inlineEditControls")).to_be_visible()
    expect(page.locator("#readerInlineEditBtn")).to_be_hidden()
    expect(_inline_edit_frame(page).locator("[data-sg-edit-block][contenteditable='true']").first).to_be_attached()


def _edit_paragraph_typo(page, old, new):
    """Replace a word inside an editable paragraph by selecting it and typing."""
    ok = page.evaluate(
        """([oldText]) => {
          const doc = document.getElementById('readerFrame').contentDocument;
          const walker = doc.createTreeWalker(doc.body, NodeFilter.SHOW_TEXT);
          let node;
          while ((node = walker.nextNode())) {
            const i = node.nodeValue.indexOf(oldText);
            if (i >= 0) {
              const range = doc.createRange();
              range.setStart(node, i);
              range.setEnd(node, i + oldText.length);
              const sel = doc.getSelection();
              sel.removeAllRanges();
              sel.addRange(range);
              const host = node.parentElement;
              host.focus();
              return true;
            }
          }
          return false;
        }""",
        [old],
    )
    assert ok, "could not find text to edit"
    page.keyboard.type(new)


def _assert_clean_html_file(text):
    assert "contenteditable" not in text
    assert "spellcheck" not in text
    assert "data-sg-edit" not in text
    assert "sg-inline-script" not in text
    assert "sg-inline-style" not in text
    assert "sg-img-wrap" not in text
    assert "__sgInlineEdit" not in text


def test_inline_edit_save_persists_and_backspace_does_not_remove_text(page, base_url, gallery_server):
    sid = "fx-meera"
    original = gallery_server.read_story_html(sid)
    open_home(page, base_url)
    open_story(page, sid)
    wait_story_frame_loaded(page, sid)
    _enter_inline_edit(page)

    para = _inline_edit_frame(page).locator("p", has_text="Paragraph 3 of Meera").first
    expect(para).to_have_attribute("contenteditable", "true")
    expect(para).to_have_attribute("spellcheck", "true")
    # Figures and images are never editable.
    assert _inline_edit_frame(page).locator("figure[contenteditable], img[contenteditable], .sg-img-wrap[contenteditable]").count() == 0

    # Select a word and press Backspace: it deletes the selection like a normal editor,
    # and must NOT trigger the highlight-to-remove-text shortcut.
    page.evaluate(
        """() => {
          const doc = document.getElementById('readerFrame').contentDocument;
          const walker = doc.createTreeWalker(doc.body, NodeFilter.SHOW_TEXT);
          let node;
          while ((node = walker.nextNode())) {
            const i = node.nodeValue.indexOf('Paragraph 3');
            if (i >= 0) {
              const range = doc.createRange();
              range.setStart(node, i);
              range.setEnd(node, i + 'Paragraph'.length);
              const sel = doc.getSelection();
              sel.removeAllRanges();
              sel.addRange(range);
              node.parentElement.focus();
              return;
            }
          }
        }"""
    )
    page.keyboard.press("Backspace")
    page.wait_for_timeout(400)
    expect(_inline_edit_frame(page).locator(".sg-sel-bar")).to_be_hidden()
    body = _inline_edit_frame(page).locator("body")
    expect(body).not_to_contain_text("Paragraph 3 of Meera")
    expect(body).to_contain_text("3 of Meera")
    expect(page.locator("#readerOverlay")).to_be_visible()
    expect(page.locator("#inlineEditControls")).to_be_visible()
    # Nothing saved yet.
    assert gallery_server.read_story_html(sid) == original

    page.keyboard.type("Paragraf")
    expect(body).to_contain_text("Paragraf 3 of Meera")
    expect(page.locator("#inlineEditStatus")).to_have_text("Unsaved changes")

    with page.expect_response(re.compile(rf"/api/stories/{sid}/inline-edit$")) as resp:
        page.click("#inlineEditSaveBtn")
    assert resp.value.json().get("changed") is True
    expect(page.locator("#inlineEditControls")).to_be_hidden()
    expect(page.locator("#readerInlineEditBtn")).to_be_visible()
    wait_story_frame_loaded(page, sid)
    saved = gallery_server.read_story_html(sid)
    assert "Paragraf 3 of Meera" in saved
    assert "Paragraph 3 of Meera" not in saved
    _assert_clean_html_file(saved)
    # Only that paragraph changed.
    assert saved.replace("Paragraf 3 of Meera", "Paragraph 3 of Meera") == original

    page.reload()
    expect(page.locator("#readerOverlay")).to_be_visible()
    wait_story_frame_loaded(page, sid)
    expect(_inline_edit_frame(page).locator("body")).to_contain_text("Paragraf 3 of Meera")
    expect(_inline_edit_frame(page).locator("[contenteditable]")).to_have_count(0)
    assert page.errors == []


def test_inline_edit_cmd_s_saves_and_undo_restores(page, base_url, gallery_server):
    sid = "fx-priya"
    original = gallery_server.read_story_html(sid)
    open_home(page, base_url)
    open_story(page, sid)
    wait_story_frame_loaded(page, sid)
    _enter_inline_edit(page)
    _edit_paragraph_typo(page, "Paragraph 4 of Priya", "Paragraph four of Priya")
    expect(_inline_edit_frame(page).locator("body")).to_contain_text("Paragraph four of Priya")

    with page.expect_response(re.compile(rf"/api/stories/{sid}/inline-edit$")) as resp:
        page.keyboard.press("Meta+s")
    assert resp.value.json().get("changed") is True
    expect(page.locator("#readerInlineEditBtn")).to_be_visible()
    wait_story_frame_loaded(page, sid)
    saved = gallery_server.read_story_html(sid)
    assert "Paragraph four of Priya" in saved
    _assert_clean_html_file(saved)
    expect(page.locator("#readerTextUndoBtn")).to_be_visible()

    page.click("#readerTextUndoBtn")
    expect(page.locator("#toast")).to_contain_text("Edit undone!")
    wait_story_frame_loaded(page, sid)
    assert gallery_server.read_story_html(sid) == original
    expect(_inline_edit_frame(page).locator("body")).to_contain_text("Paragraph 4 of Priya")
    expect(_inline_edit_frame(page).locator("[contenteditable]")).to_have_count(0)
    assert page.errors == []


def test_inline_edit_cancel_discards_unsaved_changes(page, base_url, gallery_server):
    sid = "fx-zoya"
    path = gallery_server.story_html_path(sid)
    original = gallery_server.read_story_html(sid)
    mtime = os.path.getmtime(path)
    open_home(page, base_url)
    open_story(page, sid)
    wait_story_frame_loaded(page, sid)
    _enter_inline_edit(page)
    _edit_paragraph_typo(page, "Paragraph 2 of Zoya", "Paragraph two of Zoya")
    expect(_inline_edit_frame(page).locator("body")).to_contain_text("Paragraph two of Zoya")
    page.click("#inlineEditCancelBtn")
    expect(page.locator("#inlineEditControls")).to_be_hidden()
    expect(page.locator("#readerInlineEditBtn")).to_be_visible()
    wait_story_frame_loaded(page, sid)
    expect(_inline_edit_frame(page).locator("body")).to_contain_text("Paragraph 2 of Zoya")
    expect(_inline_edit_frame(page).locator("body")).not_to_contain_text("Paragraph two of Zoya")
    expect(_inline_edit_frame(page).locator("[contenteditable]")).to_have_count(0)
    assert gallery_server.read_story_html(sid) == original
    assert os.path.getmtime(path) == mtime
    assert page.errors == []


def test_inline_edit_english_variant_only_changes_tenglish_file(page, base_url, gallery_server):
    dst = _make_tenglish_fixture(gallery_server, "fx-kavya")
    primary = gallery_server.story_html_path("fx-kavya")
    with open(primary, encoding="utf-8") as f:
        before_primary = f.read()
    with open(dst, encoding="utf-8") as f:
        before_en = f.read()
    open_home(page, base_url)
    open_story(page, "fx-kavya")
    wait_story_frame_loaded(page, "fx-kavya")
    page.click("#segEnglish")
    expect(page.locator("#readerFrame")).to_have_attribute("src", re.compile(r"lang=en"))
    wait_story_frame_loaded(page, "fx-kavya")
    assert _frame_variant(page) == "tenglish"
    _enter_inline_edit(page)
    _edit_paragraph_typo(page, "Paragraph 5 of Kavya", "Paragraph five of Kavya")
    with page.expect_response(re.compile(r"/api/stories/fx-kavya/inline-edit\?lang=en$")) as resp:
        page.keyboard.press("Control+s")
    assert resp.value.json().get("changed") is True
    wait_story_frame_loaded(page, "fx-kavya")
    with open(dst, encoding="utf-8") as f:
        after_en = f.read()
    with open(primary, encoding="utf-8") as f:
        assert f.read() == before_primary
    assert "Paragraph five of Kavya" in after_en
    assert after_en != before_en
    _assert_clean_html_file(after_en)
    # Still on the English variant after saving.
    assert _frame_variant(page) == "tenglish"

    # Switching language while editing exits edit mode without saving to the other file.
    _enter_inline_edit(page)
    _edit_paragraph_typo(page, "Paragraph 6 of Kavya", "Paragraph six of Kavya")
    page.on("dialog", lambda d: d.accept())
    page.click("#segTelugu")
    expect(page.locator("#readerInlineEditBtn")).to_be_visible()
    expect(page.locator("#inlineEditControls")).to_be_hidden()
    wait_story_frame_loaded(page, "fx-kavya")
    assert _frame_variant(page) == "telugu"
    expect(_inline_edit_frame(page).locator("[contenteditable]")).to_have_count(0)
    with open(primary, encoding="utf-8") as f:
        assert f.read() == before_primary
    with open(dst, encoding="utf-8") as f:
        assert f.read() == after_en
    assert page.errors == []


def test_inline_edit_exit_restores_reading_mode_and_hidden_on_pdf(page, base_url, gallery_server):
    sid = "fx-ananya"
    open_home(page, base_url)
    open_story(page, sid)
    wait_story_frame_loaded(page, sid)
    _enter_inline_edit(page)
    page.click("#inlineEditSaveBtn")  # no changes: just leaves edit mode
    expect(page.locator("#readerInlineEditBtn")).to_be_visible()
    wait_story_frame_loaded(page, sid)
    frame = _inline_edit_frame(page)
    expect(frame.locator("[contenteditable]")).to_have_count(0)
    expect(frame.locator("[data-sg-edit-block]")).to_have_count(0)

    # Normal reading mode: highlight + Backspace still removes text.
    phrase = "Paragraph 3 of Ananya"
    select_story_text(page, phrase)
    focus_inside_reader(page)
    with page.expect_response(re.compile(rf"/api/stories/{sid}/html-text/remove$")):
        page.keyboard.press("Backspace")
    expect(frame.locator("body")).not_to_contain_text(phrase)

    # PDF view hides the Edit button.
    pdf = os.path.join(gallery_server.root, "library", "fx-zoya.pdf")
    with open(pdf, "wb") as f:
        f.write(bytes.fromhex(_MINI_PDF_HEX))
    _set_fixture_story(gallery_server, "fx-zoya", html_path="", pdf_path=pdf)
    page.click("#readerClose")
    page.reload()
    open_story_pdf = page.locator('.photo-card[data-id="fx-zoya"]')
    open_story_pdf.click()
    expect(page.locator("#readerOverlay")).to_be_visible()
    expect(page.locator("#readerInlineEditBtn")).to_be_hidden()
    assert page.errors == []
