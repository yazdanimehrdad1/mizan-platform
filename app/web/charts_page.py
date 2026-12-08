"""`GET /charts/{token}`: interactive charts in the browser (Phase 7, owner chose Chart.js).

The link comes from /charts in Telegram and is signed and expires after 24 h
(`app.core.links`). The page shows the last 90 days. All numbers are computed and
converted to the user's units here; the page only draws them. Chart.js is loaded
from a CDN, pinned to one version with a Subresource Integrity hash, so a changed
file on the CDN is refused by the browser.
"""

import json
from datetime import UTC, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse

from app.config import Settings
from app.contracts.user import User
from app.core.links import verify_link
from app.db import logs as logs_repo
from app.db import users as users_repo
from app.db.database import Database
from app.db.logs import DaySummary
from app.services.units import FL_OZ_PER_ML
from app.web.deps import database_dependency, settings_dependency

DAYS_SHOWN = 90
LB_PER_KG = 1 / 0.45359237
CHART_JS = "https://cdn.jsdelivr.net/npm/chart.js@4.5.1/dist/chart.umd.min.js"
CHART_JS_SRI = "sha384-jb8JQMbMoBUzgWatfe6COACi2ljcDdZQ2OxczGA3bGNeWe+6DChMTBJemed7ZnvJ"

router = APIRouter()


def chart_data(user: User, days: list[DaySummary]) -> dict[str, object]:
    """The series the page draws, already in the user's units (pure; tested)."""
    us = user.display_units == "us"

    def weight(value: float | None) -> float | None:
        if value is None:
            return None
        return round(value * LB_PER_KG, 1) if us else round(value, 1)

    return {
        "labels": [day.day.isoformat() for day in days],
        "weight_unit": "lb" if us else "kg",
        "water_unit": "fl oz" if us else "ml",
        "weight": [weight(day.weight_kg) for day in days],
        "trend": [weight(day.trend_kg) for day in days],
        "kcal": [round(day.kcal) if day.meal_count else None for day in days],
        "protein": [round(day.protein_g) if day.meal_count else None for day in days],
        "steps": [day.steps for day in days],
        "sleep": [day.sleep_hours for day in days],
        "water": [
            (round(day.water_ml * FL_OZ_PER_ML) if us else round(day.water_ml)) or None
            for day in days
        ],
    }


def render_page(data: dict[str, object]) -> str:
    # "<" is escaped so no value can close the <script> tag early.
    payload = json.dumps(data).replace("<", "\\u003c")
    return (
        _PAGE.replace("__DATA__", payload)
        .replace("__CHART_JS__", CHART_JS)
        .replace("__SRI__", CHART_JS_SRI)
    )


@router.get("/charts/{token}", response_class=HTMLResponse, tags=["web"])
async def charts_page(
    token: str,
    db: Annotated[Database, Depends(database_dependency)],
    settings: Annotated[Settings, Depends(settings_dependency)],
) -> HTMLResponse:
    secret = settings.chart_link_secret
    if secret is None:
        raise HTTPException(status_code=404, detail="not found")
    now = datetime.now(UTC)
    user_id = verify_link(token, secret.get_secret_value(), now)
    if user_id is None:
        raise HTTPException(status_code=404, detail="link expired or invalid")
    user = await users_repo.get_user(db, user_id)
    today = now.astimezone(ZoneInfo(user.timezone)).date()  # the user's day, not UTC's
    days = await logs_repo.day_summaries(
        db, user_id, today - timedelta(days=DAYS_SHOWN - 1), today, user.timezone
    )
    return HTMLResponse(
        render_page(chart_data(user, days)),
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Mizan charts</title>
<style>
  body { font-family: system-ui, sans-serif; margin: 0; padding: 16px; background: #fafafa;
         color: #222; }
  h1 { font-size: 20px; margin: 0 0 12px; }
  .card { background: #fff; border-radius: 12px; padding: 12px; margin-bottom: 16px;
          box-shadow: 0 1px 3px rgba(0,0,0,.08); max-width: 900px; }
  h2 { font-size: 15px; margin: 0 0 8px; font-weight: 600; }
</style>
<script src="__CHART_JS__" integrity="__SRI__" crossorigin="anonymous"></script>
</head>
<body>
<h1>Last 90 days</h1>
<div class="card"><h2>Trend weight</h2><canvas id="weight"></canvas></div>
<div class="card"><h2>Calories and protein</h2><canvas id="food"></canvas></div>
<div class="card"><h2>Steps</h2><canvas id="steps"></canvas></div>
<div class="card"><h2>Sleep (hours)</h2><canvas id="sleep"></canvas></div>
<div class="card"><h2>Water</h2><canvas id="water"></canvas></div>
<script>
const data = __DATA__;
const blue = "#2563eb", grey = "#9ca3af", green = "#16a34a", amber = "#d97706";
function chart(id, datasets, unit) {
  new Chart(document.getElementById(id), {
    data: { labels: data.labels, datasets },
    options: {
      spanGaps: true,
      interaction: { mode: "index", intersect: false },
      scales: {
        y: { title: { display: !!unit, text: unit } },
        y2: { position: "right", display: "auto", grid: { drawOnChartArea: false } },
      },
    },
  });
}
chart("weight", [
  { type: "line", label: "Trend", data: data.trend, borderColor: blue, pointRadius: 0 },
  { type: "scatter", label: "Scale", data: data.weight, borderColor: grey,
    backgroundColor: grey, pointRadius: 2 },
], data.weight_unit);
chart("food", [
  { type: "bar", label: "Calories", data: data.kcal, backgroundColor: amber, yAxisID: "y" },
  { type: "line", label: "Protein (g)", data: data.protein, borderColor: green,
    yAxisID: "y2" },
], "kcal");
chart("steps", [{ type: "bar", label: "Steps", data: data.steps, backgroundColor: blue }], "");
chart("sleep", [{ type: "bar", label: "Sleep", data: data.sleep, backgroundColor: grey }], "h");
chart("water", [{ type: "bar", label: "Water", data: data.water, backgroundColor: blue }],
      data.water_unit);
</script>
</body>
</html>
"""
