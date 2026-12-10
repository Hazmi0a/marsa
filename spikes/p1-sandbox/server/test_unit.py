"""Unit tests for the publish step and tickets. Run: cd api && python -m pytest -q"""
import io
import zipfile

from marsa_spike import publish as pub
from marsa_spike import tickets


def test_insert_first_in_head():
    out = pub.insert_platform_script("<!DOCTYPE html><html><head><script>app()</script></head></html>")
    assert out.index("_marsa/storage.js") < out.index("app()")
    assert out.count("_marsa/storage.js") == 1


def test_reupload_strips_old_script():
    once = pub.insert_platform_script("<html><head><title>x</title></head><body></body></html>")
    # a self-exported page (outerHTML) may serialise the attribute as data-marsa-platform=""
    exported = once.replace("data-marsa-platform>", 'data-marsa-platform="">')
    twice = pub.insert_platform_script(exported)
    assert twice.count("_marsa/storage.js") == 1


def test_no_head_and_fragment():
    assert pub.insert_platform_script("<html><body>hi</body></html>").startswith("<html><head><script")
    assert pub.insert_platform_script("<p>hi</p>").startswith("<script")


def test_depth_prefix():
    assert 'src="../../_marsa/storage.js"' in pub.insert_platform_script("<head></head>", depth=2)


def test_publish_zip_and_live_switch(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("index.html", "<html><head></head></html>")
        z.writestr("sub/p.html", "<html><head></head></html>")
        z.writestr("../evil.html", "x")
    v1 = pub.publish(tmp_path, "app1", "a.zip", buf.getvalue())
    live = tmp_path / "published" / "app1" / "live"
    assert (live / "sub" / "p.html").read_text().count("../_marsa/storage.js") == 1
    assert not (tmp_path / "published" / "evil.html").exists()
    v2 = pub.publish(tmp_path, "app1", "index.html", b"<html><head></head></html>")
    assert v1 != v2 and live.resolve().name == v2
    assert len(list((tmp_path / "quarantine" / "app1").iterdir())) == 2


def test_ticket_roundtrip_and_tamper():
    t = tickets.issue("app1", "alice", True)
    v = tickets.verify(t, "app1")
    assert v and v.user == "alice" and v.write
    assert tickets.verify(t, "app2") is None
    body, sig = t.split(".")
    assert tickets.verify(body + "." + sig[:-2] + "AA", "app1") is None
    assert tickets.verify("garbage", "app1") is None


def test_ticket_idle_and_max():
    t0 = 1_000_000
    t = tickets.issue("a", "u", False, now=t0)
    assert tickets.verify(t, "a", now=t0 + tickets.IDLE_SECONDS + 1) is None
    v = tickets.verify(t, "a", now=t0 + 10)
    r = tickets.renew(v, now=t0 + tickets.IDLE_SECONDS - 5)
    assert tickets.verify(r, "a", now=t0 + tickets.IDLE_SECONDS + 60)            # renewal slides idle expiry
    v = tickets.verify(r, "a", now=t0 + tickets.IDLE_SECONDS)
    late = tickets.renew(v, now=t0 + tickets.MAX_SECONDS - 1)
    assert tickets.verify(late, "a", now=t0 + tickets.MAX_SECONDS + 1) is None   # never past max
