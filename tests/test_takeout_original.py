from mailarchive.store import takeout_canonical as canonical, takeout_lossy as lossy

SERVER=b"From: a@example.test\r\nMessage-ID: <1@example.test>\r\nSubject: Test\r\n\r\nHello\r\nFrom here on\r\n"
TAKEOUT=(b"X-GM-THRID: 123\nX-Gmail-Labels: Inbox,\n Work\n"+SERVER.replace(b"\r\n",b"\n")).replace(b"\nFrom here",b"\n>From here")


def test_takeout_changes_only():
    assert canonical(TAKEOUT)==canonical(SERVER)
    assert canonical(TAKEOUT+b"\n")==canonical(SERVER)


def test_real_differences():
    for old,new in ((b"Hello",b"hello"),(b"Subject: Test",b"Subject: Test 2"),(b"Subject: Test\n",b""),
                    (b"Hello",b"X-GM-THRID: 1\nHello"),(b"Hello",b"Hello ")):
        assert old in TAKEOUT
        assert canonical(TAKEOUT.replace(old,new))!=canonical(SERVER)


def test_destroyed_characters():
    server="Perché è così".encode("latin-1")
    assert lossy(server)=="Perch\ufffd \ufffd cos\ufffd".encode()
    assert lossy("Perché \u20ac".encode())=="Perché \u20ac".encode()
    assert lossy(b"a\xe8\xe0b")==lossy("a\ufffdb".encode())  # exporters differ in how many they write
    assert lossy(server)!=lossy(server.replace(b"cos",b"cas"))
