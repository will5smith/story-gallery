"""Playwright end-to-end tests for the Story Gallery front end.

Run with:  ./run-e2e-tests.sh
"""
import re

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
    assert labels == ["PDF", "HTML"], labels
    expect(page.locator("#segPhotos")).to_have_count(0)
    expect(page.locator("#formatSwitch")).not_to_contain_text("Photos")
    # Fixture stories are HTML-only, so the unavailable PDF option stays hidden.
    expect(page.locator("#segHtml")).to_be_visible()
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
        gap_to_right = search["x"] - (pill["x"] + pill["width"])
        gap_to_left = pill["x"] - (left["x"] + left["width"])
        # The pill sits directly beside the right-hand controls (toolbar gap is 14px),
        # not floating in the middle between the title and the search box.
        assert 0 <= gap_to_right <= 20, (width, gap_to_right)
        # When the toolbar has spare room the pill is pushed away from the title;
        # at narrower widths the controls fill the row, so only check it hugs the right group.
        if width >= 1440:
            assert gap_to_left > gap_to_right, (width, gap_to_left, gap_to_right)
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
