from flask import render_template

from app.services.stats import build_stats


def register(app):
    @app.get("/stats")
    def stats():
        data = build_stats(days=90)
        summary_map = {row.get("label"): row.get("value") for row in data.get("summary") or []}
        response_total = (
            int(summary_map.get("stats.summary.reply") or 0)
            + int(summary_map.get("stats.summary.interview") or 0)
            + int(summary_map.get("stats.summary.offer") or 0)
            + int(summary_map.get("stats.summary.rejected") or 0)
        )
        data["hero_stats"] = [
            {
                "label": "stats.summary.total_jobs",
                "value": int(summary_map.get("stats.summary.total_jobs") or 0),
            },
            {
                "label": "stats.summary.applied",
                "value": int(summary_map.get("stats.summary.applied") or 0),
            },
            {
                "label": "stats.summary.response_total",
                "value": response_total,
            },
            {
                "label": "stats.summary.report_candidates",
                "value": int(summary_map.get("stats.summary.report_candidates") or 0),
            },
        ]
        return render_template("stats.html", **data)
