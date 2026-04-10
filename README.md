# Astikan AMWorker

`amworker` is a Python automation service used for Thyrocare-oriented workflows such as:

- browser automation with Playwright
- product scraping
- booking-assist flows
- product export to Excel
- Mongo-backed product persistence

## Project structure

- `main.py` - CLI entrypoint for the worker
- `status_app.py` - lightweight web/status app for health checks and operational visibility
- `workers/thyrocareworker/` - main worker implementation
- `data/` - runtime screenshots, sessions, and logs

## Local setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
python main.py
```

## Web status app

```bash
source .venv/bin/activate
uvicorn status_app:app --host 0.0.0.0 --port 8010
```

Important routes:

- `/` - human-friendly status page
- `/healthz` - JSON health payload

## Environment

Create a local `.env` with the required worker credentials and runtime variables. `.env` is intentionally ignored from Git.
