"""Run with: python -m pytest"""
import io
import os
import sys
import time

import pikepdf
import pytest
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as kekere


@pytest.fixture
def client(tmp_path, monkeypatch):
    for name in ("UPLOAD_DIR", "OUTPUT_DIR"):
        folder = tmp_path / name
        folder.mkdir()
        monkeypatch.setattr(kekere, name, str(folder))
    return kekere.app.test_client()


def pdf(pages=3, password=None):
    doc, out = pikepdf.new(), io.BytesIO()
    for _ in range(pages):
        doc.add_blank_page()
    doc.save(out, encryption=pikepdf.Encryption(user=password, owner=password) if password else False)
    return out.getvalue()


def scan(pages=3):
    pics = [Image.effect_noise((900, 1200), 80 + i).convert("RGB") for i in range(pages)]
    out = io.BytesIO()
    pics[0].save(out, "PDF", save_all=True, append_images=pics[1:], quality=95)
    return out.getvalue()


def post(client, tool, *files, **fields):
    return client.post(f"/{tool}", data={
        "pdfs": [(io.BytesIO(data), name) for name, data in files], **fields})


def fetch(client, url):
    res = client.get(url)
    assert res.status_code == 200
    return res.data


def page_count(data, **kw):
    with pikepdf.open(io.BytesIO(data), **kw) as doc:
        return len(doc.pages)


def test_home(client):
    assert client.get("/").status_code == 200


@pytest.mark.parametrize("path", [
    "/download/../app.py", "/download/%2e%2e/app.py", "/download/x/..%2f..%2fapp.py",
    "/download/00000000-0000-0000-0000-000000000000/..%2f..%2fapp.py"])
def test_download_cannot_leave_its_folder(client, path):
    assert client.get(path).status_code == 404
    assert os.path.exists(kekere.__file__)


def test_delete_cannot_leave_its_folder(client):
    for bad in ("..", "%2e%2e", "x"):
        client.post(f"/delete/{bad}")
    assert os.path.isdir(kekere.OUTPUT_DIR) and os.path.exists(kekere.__file__)


@pytest.mark.parametrize("raw,safe", [
    ("../../evil.pdf", "evil.pdf"), ("C:\\docs\\a.PDF", "a.pdf"), ("Ìwé #1 100%.pdf", "Ìwé #1 100%.pdf"),
    (".pdf", "pdf"), ("a\x00b.pdf", "a_b.pdf")])
def test_clean_name(raw, safe):
    assert kekere.clean_name(raw) == safe


def test_target_size_is_reached_and_costs_reported(client):
    data = scan()
    target = len(data) * 0.1 / 1e6
    result = post(client, "compress", ("s.pdf", data), target_mb=str(target)).json["results"][0]
    assert result["hit_target"] and result["cons"]
    out = fetch(client, result["download_url"])
    assert len(out) <= target * 1e6 and page_count(out) == 3


def test_presets_never_grow_a_file(client):
    data = pdf()
    r = post(client, "compress", ("a.pdf", data), preset="light").json["results"][0]
    assert r["after_bytes"] <= len(data)


def test_same_name_twice_keeps_both(client):
    r = post(client, "compress", ("a.pdf", pdf(1)), ("a.pdf", pdf(2))).json["results"]
    assert [page_count(fetch(client, x["download_url"])) for x in r] == [1, 2]


def test_one_bad_file_does_not_sink_the_batch(client):
    res = post(client, "compress", ("ok.pdf", pdf()), ("fake.pdf", b"hello"), ("locked.pdf", pdf(password="x"))).json
    assert "error" not in res["results"][0]
    assert "not a real PDF" in res["results"][1]["error"]
    assert "Unlock tab" in res["results"][2]["error"]


@pytest.mark.parametrize("bad", ["0", "abc", "nan", "inf"])
def test_bad_target(client, bad):
    assert post(client, "compress", ("a.pdf", pdf()), target_mb=bad).status_code == 400


def test_merge_and_odd_names(client):
    res = post(client, "merge", ("a#1.pdf", pdf(1)), ("b%.pdf", pdf(2))).json
    assert page_count(fetch(client, res["download_url"])) == 3


def test_split(client):
    assert post(client, "split", ("a.pdf", pdf(5)), mode="ranges", ranges="1-2,5").json["files_created"] == 2
    assert post(client, "split", ("a.pdf", pdf()), mode="ranges", ranges="9").status_code == 400


def test_rotate(client):
    res = post(client, "rotate", ("a#1.pdf", pdf()), angle="90", pages="2").json
    assert res["pages_rotated"] == 1
    fetch(client, res["download_url"])


def test_protect_then_unlock(client):
    locked = fetch(client, post(client, "protect", ("a.pdf", pdf()), password="s3").json["download_url"])
    with pytest.raises(pikepdf.PasswordError):
        page_count(locked)
    assert post(client, "unlock", ("a.pdf", locked), password="no").status_code == 400
    res = post(client, "unlock", ("a.pdf", locked), password="s3").json
    assert page_count(fetch(client, res["download_url"])) == 3


def test_download_twice_then_delete_then_expiry(client):
    res = post(client, "rotate", ("a.pdf", pdf())).json
    fetch(client, res["download_url"])
    fetch(client, res["download_url"])
    assert client.post(f"/delete/{res['job_id']}").json["deleted"]
    assert client.get(res["download_url"]).status_code == 404

    res = post(client, "rotate", ("a.pdf", pdf())).json
    old = time.time() - kekere.KEEP_MINUTES * 60 - 5
    os.utime(os.path.join(kekere.OUTPUT_DIR, res["job_id"]), (old, old))
    assert client.get(res["download_url"]).status_code == 404
    assert os.listdir(kekere.OUTPUT_DIR) == [] and os.listdir(kekere.UPLOAD_DIR) == []
