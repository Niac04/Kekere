# Kekere — PDF Compressor

A web app that shrinks PDF file sizes, built for people on slow or expensive
connections. No Ghostscript, so no AGPL obligations — safe to sell as a
closed-source product.

## Features

- **Compress** — three squeeze levels (Light/Balanced/Aggressive), or
- **Compress to a target size** — tell it "under 2MB" and it tries
  progressively stronger compression until it gets there (or gets as close
  as it can without destroying the file).
- **Merge** — combine 2+ PDFs into one, in the order you upload them.
- **Split** — either every page as its own file, or custom ranges
  (e.g. "1-3,4-6,9" makes 3 files).
- **Rotate** — 90°/180°/270°, on all pages or a specific selection
  (e.g. "1,3,5-7").
- **Protect** — add a password to lock a PDF.
- **Unlock** — remove a password, given the correct one.

## How it works

- `compressor.py` — compression engine (pikepdf + Pillow image recompression).
- `pdf_tools.py` — split, rotate, protect, unlock (pure pikepdf, no image
  processing needed for these).
- `app.py` — Flask web server: routes for all seven operations, each
  saving to a per-job temp folder that's deleted right after download.
- `templates/` + `static/` — the front end. Six tabs (Compress, Merge,
  Split, Rotate, Protect, Unlock), each with its own drag-and-drop zone.

## Run it locally

```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Then open http://127.0.0.1:5000

## Deploy it publicly (free tier options)

**Render.com** (easiest):
1. Push this folder to a GitHub repo.
2. On Render: New → Web Service → connect the repo.
3. Build command: `pip install -r requirements.txt`
4. Start command: `gunicorn app:app`
5. Deploy. You'll get a public URL like `kekere.onrender.com`.

**Railway.app** works almost identically, and PythonAnywhere is a decent
free option too if Render's free tier sleep time is annoying you.

## Free-tier limits (edit in `app.py`)

```python
MAX_FILE_SIZE_MB = 20
MAX_FILES_PER_REQUEST = 5
```

These exist so a paid tier has something to unlock. Bump them, or gate them
behind a login/payment check once you add accounts.

## Turning this into money — a realistic order of operations

1. **Ship the free web app first.** No login required. Get it in front of
   real people (your AIR/SMAIR network, freelance clients, student WhatsApp
   groups) and see if they actually come back and use it again.
2. **Add usage limits + a paid tier** once you see real traffic — e.g.
   unlimited files/day, larger size cap, batch of 50+ at once. Wire up
   Paystack or Flutterwave for Naira payments, Stripe if you want
   international cards too.
3. **Package the desktop version.** `compressor.py` has zero Flask
   dependency — you can wrap it in a simple Tkinter GUI (or reuse the
   `compress_pdfs.py` CLI script from before) and freeze it with PyInstaller
   into a `.exe`. Sell it as a one-time purchase for people who want
   offline, no-upload batch processing.
4. **Mobile, only if the web numbers justify it.** Turn the web app into a
   PWA first (just needs a manifest.json + service worker — cheap to add)
   before committing to a native app.

## Known limitations to fix before charging money

- No job queue — big batches will block the single dev server. Move to
  background workers (Celery/RQ) or at least threaded gunicorn workers
  before real traffic.
- No virus/malware scanning on uploads — add one before accepting public
  uploads at scale.
- No rate limiting — add `Flask-Limiter` to stop one user from hammering
  your server.
- No HTTPS locally — your host (Render etc.) handles this automatically in
  production, just don't skip it.
