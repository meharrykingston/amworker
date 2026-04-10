import os
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse

from config import LOG_PATH, MONGODB_DB, MONGODB_URI, PRODUCT_LIST_URL, TARGET_URL


app = FastAPI(title="Astikan AMWorker", version="1.0.0")


def _recent_logs(limit: int = 10):
    log_dir = Path(LOG_PATH)
    if not log_dir.exists():
        return []
    items = []
    for entry in sorted(log_dir.glob("run_*.log"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]:
        stat = entry.stat()
        items.append(
            {
                "name": entry.name,
                "size_kb": round(stat.st_size / 1024, 1),
                "updated_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
            }
        )
    return items


def _status_payload():
    return {
        "service": "amworker",
        "status": "online",
        "worker": "thyrocareworker",
        "target_url": TARGET_URL,
        "product_list_url": PRODUCT_LIST_URL,
        "mongo_configured": bool(MONGODB_URI),
        "mongo_database": MONGODB_DB,
        "logs": _recent_logs(),
        "server_time_utc": datetime.now(timezone.utc).isoformat(),
        "host": os.uname().nodename,
    }


@app.get("/healthz")
async def healthz():
    return JSONResponse(_status_payload())


@app.get("/", response_class=HTMLResponse)
async def index():
    data = _status_payload()
    log_rows = "".join(
        f"<tr><td>{item['name']}</td><td>{item['size_kb']} KB</td><td>{item['updated_at']}</td></tr>"
        for item in data["logs"]
    ) or "<tr><td colspan='3'>No log files yet.</td></tr>"

    mongo_state = "Connected in config" if data["mongo_configured"] else "Not configured"
    return f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>Astikan AMWorker</title>
    <style>
      :root {{
        color-scheme: light;
        --bg: #eef4ff;
        --card: rgba(255,255,255,0.86);
        --line: rgba(48, 83, 160, 0.14);
        --text: #1d2b53;
        --muted: #60739a;
        --primary: linear-gradient(135deg, #3d63ff, #6e3bff);
        --good: #12b886;
      }}
      * {{ box-sizing: border-box; }}
      body {{
        margin: 0;
        font-family: Inter, ui-sans-serif, system-ui, sans-serif;
        color: var(--text);
        background:
          radial-gradient(circle at top left, rgba(101, 119, 255, 0.18), transparent 28%),
          radial-gradient(circle at top right, rgba(54, 205, 255, 0.18), transparent 22%),
          linear-gradient(180deg, #f8fbff 0%, var(--bg) 100%);
      }}
      .shell {{
        max-width: 1080px;
        margin: 0 auto;
        padding: 40px 24px 64px;
      }}
      .hero {{
        display: grid;
        gap: 16px;
        grid-template-columns: 1.4fr 1fr;
        margin-bottom: 24px;
      }}
      .card {{
        border: 1px solid var(--line);
        background: var(--card);
        backdrop-filter: blur(12px);
        border-radius: 28px;
        box-shadow: 0 20px 70px rgba(61, 99, 255, 0.10);
      }}
      .intro {{
        padding: 28px;
      }}
      .intro h1 {{
        margin: 0 0 8px;
        font-size: 38px;
        line-height: 1.05;
      }}
      .intro p {{
        margin: 0;
        font-size: 17px;
        line-height: 1.6;
        color: var(--muted);
      }}
      .statusBox {{
        padding: 28px;
        display: grid;
        gap: 12px;
        align-content: center;
      }}
      .badge {{
        width: fit-content;
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 8px 14px;
        border-radius: 999px;
        background: rgba(18,184,134,0.12);
        color: #0f9f72;
        font-weight: 700;
      }}
      .grid {{
        display: grid;
        gap: 20px;
        grid-template-columns: repeat(3, minmax(0, 1fr));
        margin-bottom: 24px;
      }}
      .stat {{
        padding: 24px;
      }}
      .label {{
        font-size: 13px;
        letter-spacing: 0.06em;
        text-transform: uppercase;
        color: var(--muted);
      }}
      .value {{
        margin-top: 10px;
        font-size: 25px;
        font-weight: 800;
      }}
      .section {{
        padding: 28px;
      }}
      table {{
        width: 100%;
        border-collapse: collapse;
      }}
      th, td {{
        text-align: left;
        padding: 14px 12px;
        border-bottom: 1px solid var(--line);
      }}
      th {{
        font-size: 13px;
        text-transform: uppercase;
        letter-spacing: 0.05em;
        color: var(--muted);
      }}
      .button {{
        display: inline-block;
        margin-top: 14px;
        padding: 12px 18px;
        border-radius: 14px;
        text-decoration: none;
        color: white;
        font-weight: 700;
        background: var(--primary);
      }}
      @media (max-width: 900px) {{
        .hero, .grid {{
          grid-template-columns: 1fr;
        }}
        .intro h1 {{
          font-size: 30px;
        }}
      }}
    </style>
  </head>
  <body>
    <main class="shell">
      <section class="hero">
        <article class="card intro">
          <div class="badge">Automation Live</div>
          <h1>Astikan AMWorker</h1>
          <p>Automation service for Thyrocare workflows, catalog scraping, booking support, and product data sync.</p>
          <a class="button" href="/healthz">Open JSON health</a>
        </article>
        <article class="card statusBox">
          <div class="label">Runtime status</div>
          <div class="value">Online</div>
          <div class="label">Mongo</div>
          <div>{mongo_state}</div>
        </article>
      </section>

      <section class="grid">
        <article class="card stat">
          <div class="label">Worker</div>
          <div class="value">{data["worker"]}</div>
        </article>
        <article class="card stat">
          <div class="label">Target URL</div>
          <div class="value" style="font-size:18px">{data["target_url"]}</div>
        </article>
        <article class="card stat">
          <div class="label">Server time</div>
          <div class="value" style="font-size:18px">{data["server_time_utc"]}</div>
        </article>
      </section>

      <section class="card section">
        <h2 style="margin-top:0">Recent worker logs</h2>
        <table>
          <thead>
            <tr><th>File</th><th>Size</th><th>Updated</th></tr>
          </thead>
          <tbody>{log_rows}</tbody>
        </table>
      </section>
    </main>
  </body>
</html>"""
