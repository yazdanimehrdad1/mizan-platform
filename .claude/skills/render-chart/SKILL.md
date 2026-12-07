---
name: render-chart
description: matplotlib style guide for charts sent in Telegram (one finding per chart, title states the finding, US units by default).
---

# Render a chart

- **One finding per chart.** The title states the finding: "Trend weight down 1.2 lb this week", not "Weight".
- **Phone first:** 1080×1080 px PNG (or 1080×1350), large fonts (≥ 28 px equivalent), at most 2 series, no gridline clutter.
- **Units:** the user's display units (default US: lb, oz, fl oz). Convert from metric storage in code.
- **Targets** as a dashed horizontal line labeled "target".
- **Raw vs trend weight:** raw as light dots, trend as a solid line.
- **Labels in the user's language**; Persian text must render right-to-left with a font that has Persian glyphs.
- **Pure function:** `render_<chart>(data: <Contract>, units: DisplayUnits) -> bytes`. No DB access; the caller uploads to the private bucket.
- **Test:** render with fixture data, assert PNG bytes and size; keep one golden image per chart for visual review.
