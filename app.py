import os
import uuid
import shutil
import zipfile
from flask import Flask, request, render_template, send_file, jsonify, after_this_request

from compressor import compress_pdf, compress_to_target, merge_pdfs, PRESETS
from pdf_tools import split_pdf, rotate_pdf, protect_pdf, unlock_pdf, PageSpecError
import pikepdf

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
OUTPUT_DIR = os.path.join(BASE_DIR, "outputs")
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)

# --- Free tier limits (tune these once you add a paid tier) ---
MAX_FILE_SIZE_MB = 70
MAX_FILES_PER_REQUEST = 5
app.config["MAX_CONTENT_LENGTH"] = MAX_FILE_SIZE_MB * MAX_FILES_PER_REQUEST * 1024 * 1024


@app.route("/")
def index():
    return render_template(
        "index.html",
        max_file_size_mb=MAX_FILE_SIZE_MB,
        max_files=MAX_FILES_PER_REQUEST,
    )


@app.route("/compress", methods=["POST"])
def compress():
    files = request.files.getlist("pdfs")
    preset = request.form.get("preset", "balanced")
    target_mb_raw = request.form.get("target_mb", "").strip()

    use_target = False
    target_mb = None
    if target_mb_raw:
        try:
            target_mb = float(target_mb_raw)
            if target_mb > 0:
                use_target = True
        except ValueError:
            pass

    if preset not in PRESETS:
        preset = "balanced"

    if not files or files[0].filename == "":
        return jsonify({"error": "No files uploaded."}), 400

    if len(files) > MAX_FILES_PER_REQUEST:
        return jsonify({"error": f"Max {MAX_FILES_PER_REQUEST} files per batch on the free tier."}), 400

    job_id = str(uuid.uuid4())
    job_upload_dir = os.path.join(UPLOAD_DIR, job_id)
    job_output_dir = os.path.join(OUTPUT_DIR, job_id)
    os.makedirs(job_upload_dir, exist_ok=True)
    os.makedirs(job_output_dir, exist_ok=True)

    results = []
    try:
        for f in files:
            if not f.filename.lower().endswith(".pdf"):
                results.append({"filename": f.filename, "error": "Not a PDF file."})
                continue

            in_path = os.path.join(job_upload_dir, f.filename)
            out_path = os.path.join(job_output_dir, f.filename)
            f.save(in_path)

            size_mb = os.path.getsize(in_path) / (1024 * 1024)
            if size_mb > MAX_FILE_SIZE_MB:
                results.append({"filename": f.filename, "error": f"File exceeds {MAX_FILE_SIZE_MB}MB free-tier limit."})
                continue

            try:
                if use_target:
                    stats = compress_to_target(in_path, out_path, target_mb=target_mb)
                    entry = {
                        "filename": f.filename,
                        "before_bytes": stats["before_bytes"],
                        "after_bytes": stats["after_bytes"],
                        "saved_pct": stats["saved_pct"],
                    }
                    if not stats.get("hit_target"):
                        entry["note"] = f"Couldn't reach {target_mb}MB without ruining quality — got as small as possible instead."
                    results.append(entry)
                else:
                    stats = compress_pdf(in_path, out_path, preset=preset)
                    results.append({
                        "filename": f.filename,
                        "before_bytes": stats["before_bytes"],
                        "after_bytes": stats["after_bytes"],
                        "saved_pct": stats["saved_pct"],
                    })
            except Exception as e:
                results.append({"filename": f.filename, "error": str(e)})

        successful = [r for r in results if "error" not in r]

        if not successful:
            shutil.rmtree(job_upload_dir, ignore_errors=True)
            shutil.rmtree(job_output_dir, ignore_errors=True)
            return jsonify({"results": results, "download_url": None})

        if len(successful) == 1:
            download_url = f"/download/{job_id}/{successful[0]['filename']}"
        else:
            zip_path = os.path.join(job_output_dir, "kekere_compressed.zip")
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for r in successful:
                    fp = os.path.join(job_output_dir, r["filename"])
                    zf.write(fp, arcname=r["filename"])
            download_url = f"/download/{job_id}/kekere_compressed.zip"

        return jsonify({"results": results, "download_url": download_url})

    finally:
        shutil.rmtree(job_upload_dir, ignore_errors=True)


@app.route("/merge", methods=["POST"])
def merge():
    files = request.files.getlist("pdfs")

    if not files or len(files) < 2:
        return jsonify({"error": "Upload at least 2 PDFs to merge."}), 400

    if len(files) > MAX_FILES_PER_REQUEST:
        return jsonify({"error": f"Max {MAX_FILES_PER_REQUEST} files per batch on the free tier."}), 400

    job_id = str(uuid.uuid4())
    job_upload_dir = os.path.join(UPLOAD_DIR, job_id)
    job_output_dir = os.path.join(OUTPUT_DIR, job_id)
    os.makedirs(job_upload_dir, exist_ok=True)
    os.makedirs(job_output_dir, exist_ok=True)

    try:
        in_paths = []
        for f in files:
            if not f.filename.lower().endswith(".pdf"):
                return jsonify({"error": f"{f.filename} is not a PDF."}), 400
            in_path = os.path.join(job_upload_dir, f.filename)
            f.save(in_path)

            size_mb = os.path.getsize(in_path) / (1024 * 1024)
            if size_mb > MAX_FILE_SIZE_MB:
                return jsonify({"error": f"{f.filename} exceeds {MAX_FILE_SIZE_MB}MB free-tier limit."}), 400

            in_paths.append(in_path)

        out_path = os.path.join(job_output_dir, "kekere_merged.pdf")
        stats = merge_pdfs(in_paths, out_path)

        return jsonify({
            "files_merged": stats["files_merged"],
            "after_bytes": stats["after_bytes"],
            "download_url": f"/download/{job_id}/kekere_merged.pdf",
        })

    except Exception as e:
        shutil.rmtree(job_output_dir, ignore_errors=True)
        return jsonify({"error": str(e)}), 500
    finally:
        shutil.rmtree(job_upload_dir, ignore_errors=True)


@app.route("/split", methods=["POST"])
def split():
    files = request.files.getlist("pdfs")
    mode = request.form.get("mode", "each_page")
    ranges_spec = request.form.get("ranges", "").strip()

    if not files or files[0].filename == "":
        return jsonify({"error": "No file uploaded."}), 400
    if len(files) > 1:
        return jsonify({"error": "Split works on one file at a time."}), 400

    f = files[0]
    if not f.filename.lower().endswith(".pdf"):
        return jsonify({"error": "Not a PDF file."}), 400

    job_id = str(uuid.uuid4())
    job_upload_dir = os.path.join(UPLOAD_DIR, job_id)
    job_output_dir = os.path.join(OUTPUT_DIR, job_id)
    os.makedirs(job_upload_dir, exist_ok=True)
    os.makedirs(job_output_dir, exist_ok=True)

    try:
        in_path = os.path.join(job_upload_dir, f.filename)
        f.save(in_path)

        size_mb = os.path.getsize(in_path) / (1024 * 1024)
        if size_mb > MAX_FILE_SIZE_MB:
            return jsonify({"error": f"File exceeds {MAX_FILE_SIZE_MB}MB free-tier limit."}), 400

        if mode == "ranges" and not ranges_spec:
            return jsonify({"error": "Enter page ranges, e.g. 1-3,4-6"}), 400

        results = split_pdf(in_path, job_output_dir, mode=mode, ranges_spec=ranges_spec if mode == "ranges" else None)

        if len(results) == 1:
            download_url = f"/download/{job_id}/{results[0]['filename']}"
        else:
            zip_path = os.path.join(job_output_dir, "kekere_split.zip")
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for r in results:
                    zf.write(r["path"], arcname=r["filename"])
            download_url = f"/download/{job_id}/kekere_split.zip"

        return jsonify({
            "files_created": len(results),
            "download_url": download_url,
        })

    except PageSpecError as e:
        shutil.rmtree(job_output_dir, ignore_errors=True)
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        shutil.rmtree(job_output_dir, ignore_errors=True)
        return jsonify({"error": "Couldn't split that file. Make sure it's a valid PDF."}), 500
    finally:
        shutil.rmtree(job_upload_dir, ignore_errors=True)


@app.route("/rotate", methods=["POST"])
def rotate():
    files = request.files.getlist("pdfs")
    angle_raw = request.form.get("angle", "90")
    pages_spec = request.form.get("pages", "all").strip() or "all"

    if not files or files[0].filename == "":
        return jsonify({"error": "No file uploaded."}), 400

    f = files[0]
    if not f.filename.lower().endswith(".pdf"):
        return jsonify({"error": "Not a PDF file."}), 400

    try:
        angle = int(angle_raw)
    except ValueError:
        return jsonify({"error": "Invalid rotation angle."}), 400

    job_id = str(uuid.uuid4())
    job_upload_dir = os.path.join(UPLOAD_DIR, job_id)
    job_output_dir = os.path.join(OUTPUT_DIR, job_id)
    os.makedirs(job_upload_dir, exist_ok=True)
    os.makedirs(job_output_dir, exist_ok=True)

    try:
        in_path = os.path.join(job_upload_dir, f.filename)
        f.save(in_path)

        size_mb = os.path.getsize(in_path) / (1024 * 1024)
        if size_mb > MAX_FILE_SIZE_MB:
            return jsonify({"error": f"File exceeds {MAX_FILE_SIZE_MB}MB free-tier limit."}), 400

        out_path = os.path.join(job_output_dir, f.filename)
        stats = rotate_pdf(in_path, out_path, angle=angle, pages_spec=pages_spec)

        return jsonify({
            "pages_rotated": stats["pages_rotated"],
            "total_pages": stats["total_pages"],
            "download_url": f"/download/{job_id}/{f.filename}",
        })

    except PageSpecError as e:
        shutil.rmtree(job_output_dir, ignore_errors=True)
        return jsonify({"error": str(e)}), 400
    except ValueError as e:
        shutil.rmtree(job_output_dir, ignore_errors=True)
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        shutil.rmtree(job_output_dir, ignore_errors=True)
        return jsonify({"error": "Couldn't rotate that file. Make sure it's a valid PDF."}), 500
    finally:
        shutil.rmtree(job_upload_dir, ignore_errors=True)


@app.route("/protect", methods=["POST"])
def protect():
    files = request.files.getlist("pdfs")
    password = request.form.get("password", "")

    if not files or files[0].filename == "":
        return jsonify({"error": "No file uploaded."}), 400
    if not password:
        return jsonify({"error": "Enter a password."}), 400

    f = files[0]
    if not f.filename.lower().endswith(".pdf"):
        return jsonify({"error": "Not a PDF file."}), 400

    job_id = str(uuid.uuid4())
    job_upload_dir = os.path.join(UPLOAD_DIR, job_id)
    job_output_dir = os.path.join(OUTPUT_DIR, job_id)
    os.makedirs(job_upload_dir, exist_ok=True)
    os.makedirs(job_output_dir, exist_ok=True)

    try:
        in_path = os.path.join(job_upload_dir, f.filename)
        f.save(in_path)

        size_mb = os.path.getsize(in_path) / (1024 * 1024)
        if size_mb > MAX_FILE_SIZE_MB:
            return jsonify({"error": f"File exceeds {MAX_FILE_SIZE_MB}MB free-tier limit."}), 400

        out_path = os.path.join(job_output_dir, f.filename)
        protect_pdf(in_path, out_path, password=password)

        return jsonify({"download_url": f"/download/{job_id}/{f.filename}"})

    except Exception as e:
        shutil.rmtree(job_output_dir, ignore_errors=True)
        return jsonify({"error": "Couldn't protect that file. Make sure it's a valid PDF."}), 500
    finally:
        shutil.rmtree(job_upload_dir, ignore_errors=True)


@app.route("/unlock", methods=["POST"])
def unlock():
    files = request.files.getlist("pdfs")
    password = request.form.get("password", "")

    if not files or files[0].filename == "":
        return jsonify({"error": "No file uploaded."}), 400
    if not password:
        return jsonify({"error": "Enter the file's password."}), 400

    f = files[0]
    if not f.filename.lower().endswith(".pdf"):
        return jsonify({"error": "Not a PDF file."}), 400

    job_id = str(uuid.uuid4())
    job_upload_dir = os.path.join(UPLOAD_DIR, job_id)
    job_output_dir = os.path.join(OUTPUT_DIR, job_id)
    os.makedirs(job_upload_dir, exist_ok=True)
    os.makedirs(job_output_dir, exist_ok=True)

    try:
        in_path = os.path.join(job_upload_dir, f.filename)
        f.save(in_path)

        size_mb = os.path.getsize(in_path) / (1024 * 1024)
        if size_mb > MAX_FILE_SIZE_MB:
            return jsonify({"error": f"File exceeds {MAX_FILE_SIZE_MB}MB free-tier limit."}), 400

        out_path = os.path.join(job_output_dir, f.filename)
        unlock_pdf(in_path, out_path, password=password)

        return jsonify({"download_url": f"/download/{job_id}/{f.filename}"})

    except pikepdf.PasswordError:
        shutil.rmtree(job_output_dir, ignore_errors=True)
        return jsonify({"error": "Wrong password for this file."}), 400
    except Exception as e:
        shutil.rmtree(job_output_dir, ignore_errors=True)
        return jsonify({"error": "Couldn't unlock that file."}), 500
    finally:
        shutil.rmtree(job_upload_dir, ignore_errors=True)


@app.route("/download/<job_id>/<path:filename>")
def download(job_id, filename):
    job_output_dir = os.path.join(OUTPUT_DIR, job_id)
    file_path = os.path.join(job_output_dir, filename)

    if not os.path.isfile(file_path):
        return "File not found or already expired.", 404

    @after_this_request
    def cleanup(response):
        # Delete the job's output folder shortly after serving the file.
        try:
            shutil.rmtree(job_output_dir, ignore_errors=True)
        except Exception:
            pass
        return response

    return send_file(file_path, as_attachment=True, download_name=filename)


if __name__ == "__main__":
    app.run(debug=False, host="0.0.0.0", port=5000)
