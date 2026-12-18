import os, sys, random
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from email.message import EmailMessage
from mailarchive import mime_store as m


def build(i):
    msg = EmailMessage()
    msg["From"] = "Mario Rossì <mario@example.it>"
    msg["To"] = "a@b.c, Ünïcode <u@x.y>"
    msg["Subject"] = f"Prova {i} àèìòù " + "lungo " * 20
    msg["Message-ID"] = f"<id{i}@example>"
    msg.set_content("Testo semplice àè\n" * 5)
    msg.add_alternative("<p>html <b>bold</b></p>", subtype="html")
    msg.add_attachment(os.urandom(5000 + i), maintype="application", subtype="pdf", filename=f"doc {i}.pdf")
    inner = EmailMessage(); inner["Subject"] = "inner"; inner.set_content("inner body")
    msg.add_attachment(inner)
    return msg.as_bytes()


def test_roundtrip():
    for i in range(30):
        raw = build(i)
        for r in (raw, raw.replace(b"\n", b"\r\n"), b"preamble junk\n" + raw):
            n = m.parse(r)
            assert n.render() == r
            atts = [x for x in n.walk() if x.is_attachment]
            assert r.startswith(b"preamble") or any(a.filename == f"doc {i}.pdf" for a in atts)
            for x in n.walk():
                if x.kind == "leaf":
                    c = m.compact_leaf(x.body, x.cte)
                    if x.cte == "base64":
                        assert c is not None
                    if c:
                        assert m.expand_leaf(*c) == x.body


def test_broken():
    cases = [
        b"Subject: x\n\nno multipart",
        b"Content-Type: multipart/mixed; boundary=zz\n\n--zz\nContent-Type: text/plain\n\nhi\n--zz\n\nunterminated",
        b"Content-Type: multipart/mixed; boundary=zz\n\nnodelims at all",
        b"no headers blank",
        b"\r\n\r\nbody only",
        b"",
        b"Content-Type: text/plain\nContent-Transfer-Encoding: base64\n\nnot base64!!\n",
    ]
    for c in cases:
        assert m.parse(c).render() == c


def test_random_bytes():
    rnd = random.Random(1)
    for _ in range(200):
        raw = build(rnd.randint(0, 5))
        raw = bytearray(raw)
        for _ in range(5):
            raw[rnd.randrange(len(raw))] = rnd.randrange(256)
        raw = bytes(raw)
        assert m.parse(raw).render() == raw
