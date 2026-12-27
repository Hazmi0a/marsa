import io
import time
import zipfile

import pytest

from marsa import bundle, scan, tickets


def test_ticket_roundtrip_and_expiry():
    t = tickets.issue("abcdefgh12", "alice", True, ["finance-team"], 900, 36000)
    v = tickets.verify(t, "abcdefgh12")
    assert v and v.user == "alice" and v.write and v.groups == ["finance-team"] and v.tab
    assert tickets.verify(t, "otherapp99") is None
    assert tickets.verify(t[:-2] + "xx", "abcdefgh12") is None
    old = tickets.issue("abcdefgh12", "alice", False, [], 900, 36000, tab="tab1", now=time.time() - 1000)
    assert tickets.verify(old, "abcdefgh12") is None
    d = tickets.decode(old, "abcdefgh12", allow_expired=True)
    assert d and d.tab == "tab1"


def test_ticket_renew_capped_by_max():
    t = tickets.verify(tickets.issue("abcdefgh12", "bob", False, [], 900, 1000), "abcdefgh12")
    r = tickets.verify(tickets.renew(t, 900, now=time.time() + 500), "abcdefgh12", now=time.time() + 500)
    assert r.exp <= r.max and r.tab == t.tab


def test_mask():
    assert tickets.mask("/a/x1/t/SECRET.sig/index.html") == "/a/x1/t/***/index.html"


def _zip(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
    return b.getvalue()


def test_unpack_rules():
    assert bundle.unpack("x.html", b"<p>") == {"index.html": b"<p>"}
    files = bundle.unpack("a.zip", _zip({"myapp/index.html": "<p>", "myapp/css/s.css": "a{}", "__MACOSX/x": "y"}))
    assert set(files) == {"index.html", "css/s.css"}
    with pytest.raises(bundle.InvalidUpload) as e:
        bundle.unpack("a.zip", _zip({"index.html": "x", "run.php": "<?php"}))
    assert "run.php" in e.value.reasons[0]
    with pytest.raises(bundle.InvalidUpload):
        bundle.unpack("a.zip", _zip({"../evil.html": "x"}))
    with pytest.raises(bundle.InvalidUpload):
        bundle.unpack("a.exe", b"MZ")


def test_script_inserted_once_with_relative_depth():
    out = bundle.served_copy({"index.html": b"<html><head><title>t</title></head></html>",
                              "sub/p.html": b"<!doctype html><p>x"})
    assert out["index.html"].count(b"_marsa/storage.js") == 1
    assert b'src="../_marsa/storage.js"' in out["sub/p.html"]
    again = bundle.served_copy({"index.html": out["index.html"]})
    assert again["index.html"].count(b"_marsa/storage.js") == 1


def test_scan_personal_data_and_arabic_digits():
    # 1000000008 passes the Saudi ID checksum; written in Arabic-Indic digits too.
    html = ("<script>var staff=[" + ",".join('{"name":"N%d","id":1}' % i for i in range(6)) + "];"
            "var id='1000000008'; var id2='١٠٠٠٠٠٠٠٠٨'; var m='0551234567'; var e='someone@corp.sa';"
            "var iban='SA03 8000 0000 6080 1016 7519';</script>")
    f = scan.scan({"index.html": html.encode()}, [], ["apps.localhost"])
    rules = [x["rule"] for x in f if x["category"] == "personal_data"]
    assert rules.count("saudi_id") == 2 and "phone" in rules and "email" in rules and "iban" in rules and "name_table" in rules
    assert all("1000000008" not in x["detail"] for x in f)


def test_scan_outside_calls_fixed_address_rule():
    html = """<link href="https://fonts.googleapis.com/css2?family=X" rel=stylesheet>
    <script src="https://cdn.example.net/lib.js"></script>
    <script>fetch("https://open.er-api.com/v6/latest/USD");
    fetch(`https://open.er-api.com/v6/latest/${cur}`);
    fetch("https://open.er-api.com/v6/x", {method: "POST", body: data});</script>"""
    f = [x for x in scan.scan({"index.html": html.encode()}, ["https://fonts.googleapis.com", "https://open.er-api.com"], [])
         if x["category"] == "outside_call"]
    passes = [x["passes"] for x in f]
    assert passes == [True, False, True, False, False], f


def test_summary_review_rules():
    f = [{"category": "personal_data"}, {"category": "outside_call", "passes": False}]
    assert scan.summarize(f, False, ["personal_data"])["needs_review"]
    assert not scan.summarize(f[1:], False, ["personal_data"])["needs_review"]
    assert scan.summarize([], True, ["personal_data"])["needs_review"]
