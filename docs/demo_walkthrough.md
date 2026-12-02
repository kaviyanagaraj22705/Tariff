# Demo walkthrough (about 10 minutes)

Start: `.\scripts\run_app.ps1`, open http://localhost:8501, enter a reviewer name in the sidebar.

1. **Executive dashboard** – counts, potential recovery, claims by status.
2. **Document management** – invoice PDFs, contracts, notices with extraction status; upload a document to ingest it.
3. **Tariff detection** – 9 explicit charges (confirmed), 6 hidden surcharges, DDP and price anomalies (indicators, not confirmed tariffs). Select a row for reason and evidence.
4. **Contract intelligence** – clause quote, section, page, original PDF page. SUP-1003 has no refund clause → no entitlement.
5. **Refund matching** – notice items → invoice lines with scores; ambiguous notices stay unresolved.
6. **Recovery calculator** – `CLM-SZB-001-1`: refund 2,000 × 80% (§9.3, p.3) = 1,600 − prior credit 200 (CN-SZB-0007) = **1,400.00** (tariff charged 2,500 is the cap).
7. **Claim review** – read the evidence pack, then Approve. Approving a Draft claim is refused by the backend. Edit/Reject store feedback.
8. **Supplier draft** → *Mark as sent (simulated)* (nothing is emailed).
9. **Recovery ledger** – record a response, reconcile credit `CN-DEMO-1` 1,000 (Partially Credited, 400 outstanding), then 400 (Fully Credited), close. Re-using a credit-note number is refused.
10. **Feedback and evaluation** – corrections by category, evaluation table; *Learning loop* tab: *Simulate a training run*, *Evaluate on held-out data*, inspect and disable rules.
11. **Settings** – AI mode, Reprocess (keeps history) vs Reset.
