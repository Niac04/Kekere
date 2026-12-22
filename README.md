# Kekere

**Small files, no surprises.** Kekere is a free web app that shrinks, merges,
splits, rotates, locks and unlocks PDFs. It is built for people on slow or
expensive connections, and nobody needs an account to use it.

*Kekere* means "small" in Yoruba.

![Kekere showing a PDF shrunk to a 2 MB target, with a panel explaining what it cost in quality](docs/screenshot.png)

## What it can do

| Tool | What it does |
|---|---|
| **Compress** | Three squeeze levels: Light, Balanced and Aggressive |
| **Compress to a target size** | Ask for 2 MB and it gets there, then tells you what it cost in quality |
| **Merge** | Joins 2 to 5 PDFs into one, in the order you choose |
| **Split** | One file per page, or custom ranges such as `1-3, 4-6, 9` |
| **Rotate** | Turns every page, or only the pages you pick |
| **Protect** | Locks a PDF with a password |
| **Unlock** | Removes a password, if you know it |

## What makes it different

* **It is honest about quality.** After shrinking to a target size, it lists
  which pages changed and whether colour, selectable text or links were lost.
* **It saves your data.** Size and file type are checked before anything is
  uploaded.
* **You can look first.** Open a compressed file in the browser before
  downloading it.
* **A dropped connection is not a disaster.** Results stay available for 30
  minutes, so you can download again.
* **You control your files.** Press "Delete my files now" and they are gone.
* **It works on phones.** All six tools fit on a small screen.

## Run it on your computer

You need Python 3 and Git. Kekere has been tested on Python 3.13.

**Windows (PowerShell)**

```powershell
git clone https://github.com/Niac04/Kekere.git
cd Kekere
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe app.py
```

**Mac or Linux**

```bash
git clone https://github.com/Niac04/Kekere.git
cd Kekere
python3 -m venv venv
venv/bin/python -m pip install -r requirements.txt
venv/bin/python app.py
```

Then open http://127.0.0.1:5000 in your browser.

## How reaching a target size works

Kekere starts gently and stops at the first step that fits:

1. Remove hidden extras and pack the file tightly
2. Trim drawing details far finer than the eye can see
3. Lower the quality of images, a little at a time
4. Remove files attached inside the PDF
5. Turn the heaviest pages into pictures, so lighter pages stay sharp
6. Turn every page into a picture, at lower and lower resolution

If a size is physically impossible, it returns the smallest file it can make
and says so.

## Project structure

| File | Purpose |
|---|---|
| `app.py` | The Flask web server and all the routes |
| `compressor.py` | Image compression and merging |
| `target_size.py` | The target size engine and its quality report |
| `pdf_tools.py` | Split, rotate, protect and unlock |
| `templates/` and `static/` | The pages, styling and browser code |
| `tests/` | Automatic tests |

**Built with** Flask, pikepdf, Pillow and pypdfium2.

## Settings

Change these at the top of `app.py`:

| Setting | Default | Meaning |
|---|---|---|
| `MAX_FILE_SIZE_MB` | 70 | Largest single file |
| `MAX_FILES_PER_REQUEST` | 5 | Most files in one go |
| `MAX_TOTAL_MB` | 95 | Largest upload in total |
| `KEEP_MINUTES` | 30 | How long results can be downloaded |

## Run the tests

With your virtual environment active:

```bash
python -m pip install pytest
python -m pytest
```

## Privacy

Uploads are deleted as soon as a job ends. Result links stop working after 30
minutes, or as soon as the user deletes the files. Expired results are cleared
from the disk the next time someone uses the app.

## Known limitations

* Big files take time, and one long job can keep other users waiting.
* Uploads are not scanned for viruses.
* There is no limit on how often one person can use it.
