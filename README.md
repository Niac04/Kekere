# Kekere — PDF Compressor

A web app that shrinks PDF file sizes, built for people on slow or expensive
connections. No Ghostscript, so no AGPL obligations — safe to sell as a
closed-source product.

## Features

- **Compress** — three squeeze levels (Light/Balanced/Aggressive), or
- **Compress to a target size**: tell it "2 MB" and it gets there whatever the
  quality cost, then lists those costs next to the download. The only
  exception is a size that is physically impossible, where it returns the
  smallest file it can and says so.
- **Merge** — combine 2+ PDFs into one, in the order you upload them.
- **Split** — either every page as its own file, or custom ranges
  (e.g. "1-3,4-6,9" makes 3 files).
- **Rotate** — 90°/180°/270°, on all pages or a specific selection
  (e.g. "1,3,5-7").
- **Protect** — add a password to lock a PDF.
- **Unlock** — remove a password, given the correct one.

## How it works

- `compressor.py` — compression engine (pikepdf + Pillow image recompression).
- `target_size.py`: the target size engine. Goes from gentle to harsh and stops
  at the first step that fits: tidy up, trim vector outlines, compress images,
  remove attachments, turn the heaviest pages into pictures, then all pages.
  Uses pypdfium2 (BSD / Apache licensed) to render pages.
- `pdf_tools.py` — split, rotate, protect, unlock (pure pikepdf, no image
  processing needed for these).
- `app.py` — Flask web server: routes for all seven operations, each
  saving to its own private folder that is deleted automatically.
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

## Run the tests

```bash
pip install pytest
python -m pytest
```

## Update the live site on PythonAnywhere

In a Bash console, with your virtualenv active:

```bash
cd ~/Kekere          # capital K, it must match the folder name exactly
git pull
pip install -r requirements.txt
```

Then press **Reload** on the Web tab. If the site shows an error, check that
the path in the WSGI file uses the same capital letters as the folder.

Limits to know about:

- Uploads stop at 100MB per request, so the app caps the total at 95MB.
- A request is killed after 5 minutes.
- Free accounts get 100 CPU seconds a day and one worker. A big target size
  job can use a large share of that, and other visitors wait while it runs.

On a host that uses gunicorn, start it with `gunicorn app:app --timeout 300`.

## Limits (edit in `app.py`)

```python
MAX_FILE_SIZE_MB = 70
MAX_FILES_PER_REQUEST = 5
MAX_TOTAL_MB = 95
KEEP_MINUTES = 30
```

## Privacy

Uploads are deleted as soon as a job ends. Results can be downloaded for 30
minutes, or until the user presses "Delete my files now". Old results are
cleared when the next visitor arrives, so on a quiet day files can sit on disk
a little longer, although their links stop working on time.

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

- No job queue. One long job blocks other visitors on a single worker.
- No virus scanning on uploads.
- No rate limiting. Add `Flask-Limiter` to stop one user hogging the server.
