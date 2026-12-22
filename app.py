import os
import re
import shutil
import time
import uuid
import zipfile
from contextlib import contextmanager

import pikepdf
from flask import Flask, jsonify, render_template, request, send_file, url_for

from compressor import PRESETS, compress_pdf, merge_pdfs
from pdf_tools import PageSpecError, protect_pdf, rotate_pdf, split_pdf, unlock_pdf
from target_size import compress_to_target

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
OUTPUT_DIR = os.path.join(BASE_DIR, "outputs")
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)

# --- Free tier limits (tune these once you add a paid tier) ---
MAX_FILE_SIZE_MB = 70
MAX_FILES_PER_REQUEST = 5
MAX_TOTAL_MB = 95  # PythonAnywhere refuses uploads over 100MB per request
app.config["MAX_CONTENT_LENGTH"] = MAX_TOTAL_MB * 1024 * 1024

# Results stay this long so a dropped download can be tried again.
KEEP_MINUTES = 30


class UserError(Exception):
    """A problem the user can fix. The message is shown to them as is."""


# --- Files and folders -----------------------------------------------------

def clean_name(raw):
    """Turn whatever the browser sent into a safe file name with no folders."""
    name = re.split(r"[\\/]", raw or "")[-1]
    name = re.sub(r'[\x00-\x1f\x7f<>:"|?*]', "_", name).strip(" .")
    stem, ext = os.path.splitext(name)
    # Linux allows 255 bytes per name; leave room for suffixes like _page12
    stem = stem.encode("utf-8", "ignore")[:150].decode("utf-8", "ignore").strip()
    return (stem or "document") + ext.lower()


def unique_name(name, taken):
    stem, ext = os.path.splitext(name)
    n = 2
    while name.lower() in taken:
        name = f"{stem} ({n}){ext}"
        n += 1
    taken.add(name.lower())
    return name


def job_folder(job_id):
    """The output folder for a job, or None if the id is not one of ours."""
    try:
        if str(uuid.UUID(job_id)) != job_id:
            return None
    except ValueError:
        return None
    return os.path.join(OUTPUT_DIR, job_id)


def sweep_old_jobs():
    """Delete leftovers older than KEEP_MINUTES. Runs on every request."""
    cutoff = time.time() - KEEP_MINUTES * 60
    for root in (UPLOAD_DIR, OUTPUT_DIR):
        for entry in os.scandir(root):
            try:
                if entry.is_dir(follow_symlinks=False) and entry.stat().st_mtime < cutoff:
                    shutil.rmtree(entry.path, ignore_errors=True)
            except FileNotFoundError:
                pass  # another worker got there first


class Job:
    def __init__(self):
        self.id = str(uuid.uuid4())
        self.uploads = os.path.join(UPLOAD_DIR, self.id)
        self.outputs = os.path.join(OUTPUT_DIR, self.id)
        self.taken = set()
        os.makedirs(self.uploads)
        os.makedirs(self.outputs)

    def receive(self, upload):
        """Save one upload and check it really is a PDF. Returns (name, path)."""
        name = clean_name(upload.filename)
        if not name.lower().endswith(".pdf"):
            raise UserError(f"{name} is not a PDF.")
        name = unique_name(name, self.taken)
        path = os.path.join(self.uploads, name)
        upload.save(path)
        if os.path.getsize(path) > MAX_FILE_SIZE_MB * 1024 * 1024:
            raise UserError(f"{name} is over the {MAX_FILE_SIZE_MB}MB limit.")
        with open(path, "rb") as f:
            if b"%PDF" not in f.read(1024):
                raise UserError(f"{name} is not a real PDF, even though its name says so.")
        return name, path

    def output(self, name):
        return os.path.join(self.outputs, name)

    def zip(self, zip_name, names):
        with zipfile.ZipFile(self.output(zip_name), "w", zipfile.ZIP_DEFLATED) as zf:
            for name in names:
                zf.write(self.output(name), arcname=name)
        return self.link(zip_name)

    def link(self, name):
        return url_for("download", job_id=self.id, filename=name)


def explain(error):
    """A message the user can act on, for any error a PDF can cause."""
    if isinstance(error, (UserError, PageSpecError)):
        return str(error)
    if isinstance(error, pikepdf.PasswordError):
        return "This PDF is locked with a password. Remove it in the Unlock tab first."
    if isinstance(error, pikepdf.PdfError):
        return "This PDF looks damaged, so it could not be opened."
    app.logger.exception("Unexpected error", exc_info=error)
    return "Something went wrong with this file. Please try again."


@contextmanager
def new_job():
    """Uploads always go at the end; results go too if the job failed."""
    job = Job()
    try:
        yield job
    except Exception:
        shutil.rmtree(job.outputs, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(job.uploads, ignore_errors=True)


def uploaded_files(at_least=1, at_most=MAX_FILES_PER_REQUEST):
    files = [f for f in request.files.getlist("pdfs") if f.filename]
    if len(files) < at_least:
        raise UserError("Choose a PDF first." if at_least == 1
                        else f"Choose at least {at_least} PDFs.")
    if len(files) > at_most:
        raise UserError("This tool works on one file at a time." if at_most == 1
                        else f"You can send up to {at_most} files at once.")
    return files


# --- Every request ---------------------------------------------------------

@app.before_request
def before():
    if request.endpoint != "static":
        sweep_old_jobs()


@app.after_request
def after(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"  # job links are private
    return response


@app.errorhandler(UserError)
@app.errorhandler(PageSpecError)
@app.errorhandler(pikepdf.PasswordError)
@app.errorhandler(pikepdf.PdfError)
def bad_file(error):
    return jsonify({"error": explain(error)}), 400


@app.errorhandler(413)
def too_big(_):
    return jsonify({"error": f"That upload is too big. The limit is {MAX_TOTAL_MB}MB in total."}), 413


@app.errorhandler(500)
def crashed(_):
    return jsonify({"error": "Something went wrong on our side. Please try again."}), 500


# --- Pages and tools -------------------------------------------------------

@app.route("/")
def index():
    return render_template(
        "index.html",
        max_file_size_mb=MAX_FILE_SIZE_MB,
        max_files=MAX_FILES_PER_REQUEST,
        max_total_mb=MAX_TOTAL_MB,
        keep_minutes=KEEP_MINUTES,
    )


@app.route("/compress", methods=["POST"])
def compress():
    files = uploaded_files()
    preset = request.form.get("preset", "balanced")
    if preset not in PRESETS:
        preset = "balanced"

    target_mb = None
    raw = request.form.get("target_mb", "").strip()
    if raw:
        try:
            target_mb = float(raw)
        except ValueError:
            target_mb = 0
        if not 0 < target_mb < float("inf"):
            raise UserError("Enter a target size in MB, for example 2 or 0.5.")

    with new_job() as job:
        results, done = [], []
        for upload in files:
            # One bad file must not sink the rest of the batch.
            name = clean_name(upload.filename)
            try:
                name, path = job.receive(upload)
                if target_mb:
                    stats = compress_to_target(path, job.output(name), target_mb)
                    stats["target_mb"] = target_mb
                else:
                    stats = compress_pdf(path, job.output(name), preset=preset)
                done.append(name)
                results.append({**stats, "filename": name, "download_url": job.link(name)})
            except Exception as error:
                results.append({"filename": name, "error": explain(error)})

        url = None
        if len(done) == 1:
            url = job.link(done[0])
        elif done:
            url = job.zip("kekere_compressed.zip", done)
        else:
            shutil.rmtree(job.outputs, ignore_errors=True)
        return jsonify({"job_id": job.id, "results": results, "download_url": url})


@app.route("/merge", methods=["POST"])
def merge():
    files = uploaded_files(at_least=2)
    with new_job() as job:
        paths = [job.receive(f)[1] for f in files]
        stats = merge_pdfs(paths, job.output("kekere_merged.pdf"))
        return jsonify({
            "job_id": job.id,
            "files_merged": stats["files_merged"],
            "after_bytes": stats["after_bytes"],
            "download_url": job.link("kekere_merged.pdf"),
        })


@app.route("/split", methods=["POST"])
def split():
    [upload] = uploaded_files(at_most=1)
    mode = "ranges" if request.form.get("mode") == "ranges" else "each_page"
    ranges = request.form.get("ranges", "").strip()
    if mode == "ranges" and not ranges:
        raise UserError("Enter the pages you want, for example 1-3, 4-6.")
    with new_job() as job:
        _, path = job.receive(upload)
        parts = split_pdf(path, job.outputs, mode=mode,
                          ranges_spec=ranges if mode == "ranges" else None)
        names = [p["filename"] for p in parts]
        url = job.link(names[0]) if len(names) == 1 else job.zip("kekere_split.zip", names)
        return jsonify({"job_id": job.id, "files_created": len(names), "download_url": url})


@app.route("/rotate", methods=["POST"])
def rotate():
    [upload] = uploaded_files(at_most=1)
    try:
        angle = int(request.form.get("angle", "90"))
    except ValueError:
        angle = 1
    if angle % 90:
        raise UserError("Pick 90, 180 or 270 degrees.")
    pages = request.form.get("pages", "").strip() or "all"
    with new_job() as job:
        name, path = job.receive(upload)
        stats = rotate_pdf(path, job.output(name), angle=angle, pages_spec=pages)
        return jsonify({
            "job_id": job.id,
            "pages_rotated": stats["pages_rotated"],
            "total_pages": stats["total_pages"],
            "download_url": job.link(name),
        })


@app.route("/protect", methods=["POST"])
def protect():
    [upload] = uploaded_files(at_most=1)
    password = request.form.get("password", "")
    if not password:
        raise UserError("Enter a password.")
    with new_job() as job:
        name, path = job.receive(upload)
        protect_pdf(path, job.output(name), password=password)
        return jsonify({"job_id": job.id, "download_url": job.link(name)})


@app.route("/unlock", methods=["POST"])
def unlock():
    [upload] = uploaded_files(at_most=1)
    password = request.form.get("password", "")
    if not password:
        raise UserError("Enter the file's password.")
    with new_job() as job:
        name, path = job.receive(upload)
        try:
            unlock_pdf(path, job.output(name), password=password)
        except pikepdf.PasswordError:
            raise UserError("That password is wrong for this file.")
        return jsonify({"job_id": job.id, "download_url": job.link(name)})


# --- Results ---------------------------------------------------------------

@app.route("/download/<job_id>/<filename>")
def download(job_id, filename):
    folder = job_folder(job_id)
    # Only serve a name that is really listed in this job's own folder.
    if not folder or not os.path.isdir(folder) or filename not in os.listdir(folder):
        return render_template("expired.html", keep_minutes=KEEP_MINUTES), 404
    look = request.args.get("view") == "1" and filename.endswith(".pdf")
    response = send_file(os.path.join(folder, filename),
                         as_attachment=not look, download_name=filename)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.route("/delete/<job_id>", methods=["POST"])
def delete(job_id):
    folder = job_folder(job_id)
    if folder:
        shutil.rmtree(folder, ignore_errors=True)
    return jsonify({"deleted": bool(folder) and not os.path.exists(folder)})


if __name__ == "__main__":
    app.run(debug=False, host="127.0.0.1", port=5000)
