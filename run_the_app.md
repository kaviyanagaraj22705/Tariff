# How to run and use the Tariff Recovery Intelligence app

A beginner's guide. Everything uses **made-up sample data**. No real SAP system is touched and **no real email is ever sent**.

## What the app does (in one paragraph)

Sometimes a supplier tells you that an import duty (tariff) was refunded to them. If your contract says they must share
that refund with you, your company can claim part of it back. This app finds the refund notices, finds the tariff on your
invoices, reads the contract, works out how much you can claim, and walks a human reviewer through approving the claim and
tracking the money until the credit note arrives. **Amounts are always calculated by fixed rules in code, never by AI.**

---

## Quick start (already set up)

1. Open **Docker Desktop** and wait until it is running.
2. Open **PowerShell** and run:
   ```powershell
   cd C:\Users\HP\Documents\visualstudiocode\06_Tariff\tariff-refund-recovery-agent
   docker compose up -d
   .\scripts\run_app.ps1
   ```
3. Open **http://localhost:8501** in your browser.
4. Type your name in the sidebar box **Reviewer name**.
5. Check the sidebar says `AI mode: openrouter`. If it says `mock`, set `AI_MODE=openrouter` and your
   `OPENROUTER_API_KEY` in `.env`, then restart (close the Python windows and run `run_app.ps1` again).

To stop: press `Ctrl+C` in PowerShell and close the minimized API window.
First time on this computer? Do the one-time setup in Part 1 first.

---

## Part 1: Start the app

### One-time setup (skip if already done)

Open **PowerShell** and run:

```powershell
cd C:\Users\HP\Documents\visualstudiocode\06_Tariff\tariff-refund-recovery-agent
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
.\.venv\Scripts\python.exe scripts\generate_sample_data.py
.\.venv\Scripts\python.exe scripts\seed_database.py
```

| Command | What it does | What you should see |
|---|---|---|
| `python -m venv .venv` | Creates a private Python environment | A new `.venv` folder |
| `pip install -r requirements.txt` | Installs the libraries | Package names scrolling by, no red errors |
| `copy .env.example .env` | Creates your settings file | A `.env` file |
| `generate_sample_data.py` | Creates the fake suppliers, invoices, contracts and refund notices in `data\` | A line starting `Sample data generated` |
| `seed_database.py` | Loads the data and runs the whole analysis | A JSON summary ending with `"claims": 9` |

### Required: PostgreSQL

The app uses PostgreSQL only. Start Docker Desktop and run `docker compose up -d` **before** `seed_database.py`
or `run_app.ps1`. If PostgreSQL is not running the app stops with a message saying so.

### Every time: start the app

```powershell
cd C:\Users\HP\Documents\visualstudiocode\06_Tariff\tariff-refund-recovery-agent
.\scripts\run_app.ps1
```

This starts two things: the **API** on port 8000 (the engine) and the **screen** on port 8501 (what you click).
Now open your browser at **http://localhost:8501**.

- Technical API page (optional): http://localhost:8000/docs
- To stop: press `Ctrl+C` in the PowerShell window, and close the minimized API window (or end the Python process).
- If the page says **"Cannot reach the API"**: an old copy may be holding port 8000, or the API did not start.
  Close old Python/uvicorn processes and run the script again.

### Run the tests (optional)

```powershell
.\.venv\Scripts\python.exe -m pytest
```
Expected: all tests pass (dots and no `F`). It takes a couple of minutes.

### About AI mode

- **Mock:** no AI calls, used for automated tests and offline checks only. Set `AI_MODE=mock` in `.env`.
- **OpenRouter or Claude:** set `AI_MODE=openrouter` (or `claude`) and put the key in `.env`
  (`OPENROUTER_API_KEY=...`), or paste it on the **Settings** page. AI only helps read documents and write explanations;
  anything it says is checked against the source text, and bad answers are ignored. Free models are slow
  (a full reset can take several minutes), but normal clicking stays fast.
- The current mode is shown at the bottom of the left sidebar ("AI mode: ...").

---

## Part 2: The screen layout

- **Left sidebar:** the list of pages, a **Reviewer name** box, the current AI mode and database, and a
  **How to use this app** box.
- **Reviewer name:** type your name once (for example `A. Sharma`). Every approve, edit, reject and ledger action is
  stored under this name. Without it, those buttons show a warning and do nothing.

---

## Part 3: Page-by-page walkthrough

Follow the pages from top to bottom the first time. Each one shows what you put in and what you get.

### 1. Executive dashboard
- **Input:** none.
- **Output:** headline numbers (suppliers, invoices, detections, claims), the total **potential recovery** in INR, and
  charts of claims by status and by supplier.
- **Use it to:** get the big picture. Every number is counted from the database.

### 2. Document management
- **Input (optional):** upload a contract PDF, invoice PDF, or refund notice (`.eml` or `.txt`) using the upload box.
- **Output:** a table of all documents with their type, supplier, reference, how they were read (rules or AI) and a status
  `OK` or `NEEDS_REVIEW`. Select a document to preview it and see the issues found (for example, a missing field).
- **Use it to:** check that every document was read, and to fix or reprocess one that needs review.

### 3. Tariff detection
- **Input:** filters (status, supplier, minimum confidence). Optionally select a row.
- **Output:** one row per invoice line with a label:
  - **Explicit tariff detected**: the invoice itself shows a tariff/duty charge with an amount. This is the only kind treated as confirmed.
  - **Possible hidden tariff**, **DDP tariff review required**, **Price anomaly detected**: only *hints* for a human. They are never treated as confirmed tariffs.
  - **No tariff evidence found**: hidden by default.
- Selecting a row shows the reason, evidence source, method and confidence.
- **Correct a mistake:** for a charge line, open the form under the selected row, choose the correct classification, add a
  reason and click **Record correction**. This feeds the learning loop (page 9).
- You can download the filtered table as CSV.

### 4. Contract intelligence
- **Input:** choose a supplier or contract.
- **Output:** the contract clauses found: the exact **quote**, section, page, category (for example explicit refund
  sharing, price adjustment, or "no refund sharing found"), the percentage (only if written in the clause), conditions,
  and the original PDF page.
- **Important:** if no clause exists, the result is "no entitlement". A missing clause is never assumed to mean you can claim.

### 5. Refund matching
- **Input:** none (optionally select a notice).
- **Output:** each line of each supplier refund notice, matched to an invoice line with a score from 0 to 100 and a written
  reason. Status meanings:
  - **EXACT / STRONG:** accepted automatically.
  - **POSSIBLE / AMBIGUOUS / NO_MATCH:** not accepted; the claim is blocked until a human corrects it
    (use **Edit → Matching** on the Claim review page).

### 6. Recovery calculator
- **Input:** pick a claim.
- **Output:** the full calculation with every step: tariff charged, supplier refund amount, contract percentage, previously
  credited amount, offsets and the **final potential recovery**.
- **Worked example (demo claim `CLM-SZB-001-1`):** supplier refund 2,000 × 80% (contract section 9.3, page 3) = 1,600;
  minus the 200 already credited (credit note CN-SZB-0007) = **INR 1,400.00**. The tariff actually charged (2,500) caps
  the base.
- Blocked claims show no amount and list the reason (for example "no refund-sharing clause" or "match unresolved").
- This page is read-only. To change an input, use **Edit** on the Claim review page.

### 7. Claim review (the decision page)
- **Input:** choose a claim (by default those in *Pending Review* or *Draft*), then use the tabs.
- **Tabs:**
  1. **Evidence pack:** facts split into *Confirmed facts*, *AI-detected possibilities (not confirmed)* and *Unresolved
     assumptions*. You can download the claim as a PDF.
  2. **Calculation:** the same steps as the calculator.
  3. **Contract clause:** the exact quote next to the original contract page.
  4. **Decision:** your action. Needs your reviewer name.
     - **Approve:** only possible for *Pending Review* claims. Enter the approved amount (not above the calculated amount).
       If the calculation has assumptions, tick the box confirming you reviewed them. Click **Approve claim**.
       *Output:* status becomes Approved and the supplier email draft unlocks.
     - **Edit:** choose what to correct (Matching, Calculation input, Contract interpretation), enter the new value and a
       **justification** (required), then **Save edit and recalculate**. *Output:* the claim is recalculated by the rules and
       your change is stored as feedback.
     - **Reject:** give a reason. *Output:* the claim is Rejected and nothing can be sent.
  5. **Supplier draft:** appears only after approval. Click **Mark as sent (simulated)**. *Output:* the status becomes
     "Sent (Simulated)". **No email is transmitted.**
- **Draft** claims (red "Blocked" box) cannot be approved. The backend refuses even if someone bypasses the screen.

### 8. Recovery ledger
- **Input:** select a claim row in the table (it shows estimated, approved, credited and outstanding amounts).
- **Output / actions (available after the claim was sent):**
  - **Record supplier response:** choose Acknowledged, Accepted, Info requested or Disputed and type the (simulated) message.
  - **Reconcile credit note:** enter the credit note number and amount. A credit note number can be used **only once**, and the
    amount cannot exceed what is outstanding. The status moves to *Partially Credited* then *Fully Credited*.
  - **Dispute / Close claim:** mark a dispute, or close a finished claim.
- Below, the **audit trail** lists every action, who did it and when.
- **Demo:** after sending `CLM-SZB-001-1`, reconcile credit `CN-DEMO-1` for 1000 (400 stays outstanding), then reconcile 400
  with another number such as `CN-DEMO-2` to reach *Fully Credited*, then **Close**.

### 9. Feedback and evaluation
Two tabs:
- **Corrections and evaluation**
  - **Output:** counts of corrections, approvals, edits and rejections, the **reviewer acceptance rate**
    (approvals ÷ decisions), a chart of correction categories, the correction table, and an evaluation table that compares
    the app's results with the answer key that came with the sample data.
  - These numbers show internal consistency on sample data, not real-world accuracy.
- **Learning loop**
  - **Consolidate corrections into rules:** turns your corrections into stored rules (needs the same kind of correction on
    at least 2 different invoice lines; contradicting corrections become a CONFLICT and are not used).
  - **Simulate a training run:** for demos only. A clearly labelled "simulated-oracle" reviewer creates corrections from a
    separate training dataset.
  - **Evaluate on held-out data:** runs the whole pipeline twice on a different dataset (without and with the rules) and
    shows **before vs after**. Takes about a minute in mock mode.
  - The rules table lets you **disable** any rule. Alias rules apply at the next full reset; phrase rules apply on reprocess.
  - The result is only a measured improvement on sample data. Some items stay wrong on purpose (wording never seen).

### 10. Settings
- **AI provider tab:** choose Mock, Claude API or OpenRouter, paste a key (held in memory only, lost when the API restarts),
  model name, then **Apply**.
- **Data and processing tab:**
  - **Reprocess (keep review history):** rebuilds detections, matches and unreviewed claims; keeps approved claims, reviews,
    feedback, rules, ledger and audit history.
  - **Reset and run pipeline:** wipes everything (including all decisions) and reloads sample data. Tick the confirmation box
    first.
- **Application tab:** database health and current settings.

---

## Part 4: A 5-minute first run

1. Run `.\scripts\run_app.ps1` and open http://localhost:8501.
2. Type your name in the sidebar.
3. **Executive dashboard:** note the potential recovery.
4. **Claim review:** pick `CLM-SZB-001-1`, read the Evidence pack, go to **Decision → Approve** (amount 1400) and click
   **Approve claim**.
5. **Supplier draft** tab: click **Mark as sent (simulated)**.
6. **Recovery ledger:** select the claim, record a response, then reconcile credit `CN-DEMO-1` for 1000, then another number
   for 400.
7. **Feedback and evaluation:** see your approval counted in the acceptance rate.

## Part 5: Troubleshooting

| Problem | Fix |
|---|---|
| "Cannot reach the API" | Start the API (`run_app.ps1` does this). Close any old process holding port 8000, then retry. |
| Buttons say "Enter your reviewer name" | Type your name in the sidebar box. |
| "Rejected by the backend" message | A business rule stopped you on purpose (for example, no approval yet, credit number reused). Read the message. |
| Everything is empty | Run `scripts\seed_database.py`, or use **Settings → Reset and run pipeline**. |
| Reset takes very long | You are in OpenRouter/Claude mode. Switch to `AI_MODE=mock` for demos. |
| Scanned PDFs are not read | They need Tesseract OCR (the app finds the default install folder automatically); otherwise they are flagged for review. |
| "Cannot connect to PostgreSQL" | Docker is not running. Start Docker Desktop, run `docker compose up -d`, then retry. |

## Safety rules the app enforces

- Nothing is sent to a supplier without a human **Approve** recorded in the database (enforced by the backend).
- No amount is ever calculated by AI.
- A missing contract clause is not an entitlement; unclear matches are never accepted automatically.
- Suspected tariffs are labelled as suspected, never as confirmed.
- Every correction and action is recorded with the reviewer name and time.
