from __future__ import annotations


def build_pagination_links(
    *,
    page: int,
    total_pages: int,
    radius: int = 2,
    edge_count: int = 1,
) -> list[dict[str, int | bool | str]]:
    safe_total = max(1, int(total_pages or 1))
    safe_page = min(max(1, int(page or 1)), safe_total)
    safe_radius = max(0, int(radius or 0))
    safe_edge_count = max(0, int(edge_count or 0))

    visible_pages = {
        *range(1, min(safe_edge_count, safe_total) + 1),
        *range(max(1, safe_page - safe_radius), min(safe_total, safe_page + safe_radius) + 1),
        *range(max(1, safe_total - safe_edge_count + 1), safe_total + 1),
    }

    links: list[dict[str, int | bool | str]] = []
    previous_page = 0
    for page_number in sorted(visible_pages):
        if previous_page and page_number > previous_page + 1:
            links.append({"kind": "ellipsis"})
        links.append(
            {
                "kind": "page",
                "page": page_number,
                "is_current": page_number == safe_page,
            }
        )
        previous_page = page_number
    return links
