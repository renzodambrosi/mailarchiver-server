"""Exercise both listeners on a disposable local stack."""
import imaplib,os,ssl,sys,secrets,time
from instance import login,base
ctx=ssl.create_default_context(cafile=sys.argv[1])
admin=login(os.getenv("ADMIN_USER","admin"),os.environ["ADMIN_PASSWORD"])
users=[]
def fresh():
    name="deposit-"+secrets.token_hex(5)
    password=secrets.token_urlsafe(16)
    url=base+"/manage/users"
    admin.post(url,json=dict(login=name,password=password)).raise_for_status()
    users.append(next(u["id"] for u in admin.get(url).json()["users"] if u["login"]==name))
    client=login(name,password)
    for _ in range(60):
        if client.get(base+"/desktop").ok:break
        time.sleep(.5)
    info=client.get(base+"/auth/deposit").json()
    pw=client.post(base+"/auth/deposit",json={"enabled":True}).json()["password"]
    return client,info,pw

try:
    s1,i1,p1=fresh()
    s2,i2,p2=fresh()
    m=imaplib.IMAP4_SSL("localhost",int(i1["tls"]),ssl_context=ctx,timeout=20)
    m.login(i1["login"],p1)
    assert m.create("Work")[0]=="OK"
    assert m.append("Work",None,None,b"From: demo@example.org\r\nSubject: Marker\r\n\r\nBody\r\n")[0]=="OK"
    assert m.select("Work")[1]==[b"0"]
    n=imaplib.IMAP4("localhost",int(i2["starttls"]),timeout=20)
    n.starttls(ctx)
    n.login(i2["login"],p2)
    assert not any(b"Work" in x for x in n.list()[1])
    for s,count in [(s1,1),(s2,0)]:
        assert s.post(base+"/api/search",json={"q":"Marker"}).json()["total"]==count
    s1.post(base+"/auth/deposit",json={"enabled":False}).raise_for_status()
    assert m.append("INBOX",None,None,b"Subject: Revoked\r\n\r\nX")[0]=="NO"
    m.logout()
    n.logout()
    print("IMAPS, STARTTLS, APPEND, isolation and revocation OK")
finally:
    for uid in users:
        admin.post(base+"/manage/users",json=dict(id=uid,enabled=False)).raise_for_status()
