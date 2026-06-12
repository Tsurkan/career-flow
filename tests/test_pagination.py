from app.services.pagination import build_pagination_links


def _pages(links):
    return [link.get("page") if link.get("kind") == "page" else "..." for link in links]


def test_pagination_links_show_edges_window_and_ellipses():
    links = build_pagination_links(page=58, total_pages=118)

    assert _pages(links) == [1, "...", 56, 57, 58, 59, 60, "...", 118]
    current = [link for link in links if link.get("is_current")]
    assert current == [{"kind": "page", "page": 58, "is_current": True}]


def test_pagination_links_clamp_invalid_page():
    links = build_pagination_links(page=999, total_pages=3)

    assert _pages(links) == [1, 2, 3]
    assert links[-1]["is_current"] is True
