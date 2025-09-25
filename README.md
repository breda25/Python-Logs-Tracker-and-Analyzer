# Logs Tracker & Analyzer (minimal Python desktop app)

Native Python desktop app with a minimalist dark UI.
Prefers an embedded HTML/CSS UI (native WebView) when available; falls back to Tkinter.
Uses SF Pro Display font (with system fallback).
Manual window processing plus optional background loop (start/stop) within the GUI.
Processes only .csv and .txt logs by modified date.
Extremely accurate row detection: SUCCESS / FAILED / SKIPPED/WARNING with context-aware heuristics.
Stores history in a tiny SQLite DB, lists sessions and files grouped by session.
Recreates successful files into SUCCESS folder as `log_<scriptname>_<MMDDYY_HHMM>.<ext>`.

## Run (GUI only)

Windows PowerShell:

```
python app.py
```

Notes:
- The date fields use DD-MM-YY and refer to the file modified time.
- Only .txt and .csv are considered.
- The selected SUCCESS folder will be ensured as ".../SUCCESS".
 - To force the Tkinter fallback UI, run: `python app.py --tk`

## Files
- `app.py` – All-in-one UI, analyzer, and SQLite logic.
- `lta_history.sqlite3` – Created on first run, stores sessions and files.

## Tips
- For highest performance, point to a specific folder and narrow by date.
- Use the Stop button to halt background mode.
- Use "Open DB" to quickly inspect processed files grouped by session.