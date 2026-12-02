# Installation (Windows, PowerShell)

Requirements: Python 3.13 (3.11+ should work), optionally Docker Desktop (PostgreSQL) and Tesseract OCR.

```powershell
cd tariff-refund-recovery-agent
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
.\.venv\Scripts\python.exe scripts\generate_sample_data.py     # deterministic synthetic data in data/
.\.venv\Scripts\python.exe scripts\seed_database.py            # create tables + run pipeline
.\scripts\run_app.ps1                                          # API :8000 + UI http://localhost:8501
```

**Database.** `docker compose up -d` starts PostgreSQL 16 (`DATABASE_URL` in `.env`). PostgreSQL is **required**: if it is
unreachable the app stops with an error telling you to start it. pytest runs on PostgreSQL too, in scratch databases
(`tariff_test_*`) that it creates and drops; your real database is never touched by the tests.

**AI mode.** `AI_MODE=mock` (default) is fully deterministic and needs no key. `AI_MODE=claude` with `ANTHROPIC_API_KEY`
and `CLAUDE_MODEL` enables Claude for notice extraction, clause analysis and explanations; output is accepted only after
grounding checks. The Claude path has **not been run against the live API**. The key is never stored or hardcoded.

**OCR.** Scanned PDFs without a text layer are read with Tesseract (`choco install tesseract -y` in an administrator shell). The app finds it on PATH, via `TESSERACT_CMD`, or in `C:/Program Files/Tesseract-OCR`; verified on a scanned copy of a real invoice.
Without it such documents are flagged for human review instead of being read.

**Tests.** `.\.venv\Scripts\python.exe -m pytest`

Troubleshooting: "Cannot reach the API" in the UI → start uvicorn (an old process may hold port 8000);
Postgres refused → start Docker Desktop, then `docker compose up -d`.
