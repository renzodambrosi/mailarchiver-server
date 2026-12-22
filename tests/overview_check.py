"""Integration check for a local disposable test instance, using ALLOW_BENCHMARK=yes."""
import os,struct,tempfile,time,requests
from pathlib import Path
from urllib.parse import urlsplit
import bench_load as load
from bench_load import api,submit,base

def done(job):
    for _ in range(120):
        row=api(f"jobs/{job}")
        if row["status"]=="done":return
        assert row["status"] in ("queued","running"),row
        time.sleep(.5)
    raise AssertionError("timeout")

try:
    prefix=urlsplit(base).path.rstrip("/")
    manifest=requests.get(base+"/mobile.webmanifest").json()
    assert manifest["start_url"]==prefix+"/mobile"
    for icon in manifest["icons"]:
        n=int(icon["sizes"].split("x")[0])
        png=requests.get(base+icon["src"][len(prefix):]).content
        assert struct.unpack(">II",png[16:24])==(n,n)
    assert "javascript" in requests.get(base+"/mobile-sw.js").headers["Content-Type"]
    assert requests.get(base+"/api/overview").status_code==401
    assert requests.get(base+"/mobile",allow_redirects=False).status_code==303
    load.s=load.fresh()
    from load_profile import admin
    req=base+"/manage/update-request"
    assert load.s.post(req,json=dict(version="1.16.0")).status_code==403
    assert admin.post(req,json=dict(version="../invalid")).status_code==400
    assert admin.post(req,json=dict(version="1.16.0")).ok
    assert prefix+"/mobile.webmanifest" in load.s.get(base+"/mobile").text
    expected=3 if os.getenv("DEDUP_MODE")=="hash" else 2
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        from email.message import EmailMessage
        for i in range(3):
            msg=EmailMessage()
            msg["From"]="source@example.test"
            msg["Message-ID"]="<shared@example.test>"
            if i==2:
                msg.replace_header("From","other@example.test")
            msg["Subject"]=f"Report {i}"
            msg["Date"]="Sat, 1 Jan 2022 12:00:00 +0000"
            msg.set_content(f"Test {i}")
            msg.add_attachment(b"a"*8192,maintype="text",subtype="plain",filename="data.TxT")
            path=folder/f"report{i}.eml"
            path.write_bytes(msg.as_bytes())
            done(submit(path))
        data=api("overview")
        assert data["messages"]==expected and data["months"][0]["messages"]==expected,data
        assert data["saved"]>=8192 and data["bytes"]>=expected*8192,data
        assert api("stats")["db_bytes"]>0
        def matches(field,value):
            return api("search",dict(adv=[dict(field=field,value=value,op="AND")]))["total"]
        for field,value,count in [("extension",".txt",expected),("extension","TXT",expected),
                                  ("extension","xt",0),("mime","Text/Plain",expected),("mime","image/jpeg",0)]:
            assert matches(field,value)==count,(field,value)
        groups=api("duplicates")
        if expected==3:
            assert len(groups)==1 and groups[0]["copies"]==groups[0]["variants"]==2,groups
            assert matches("duplicate_of",str(groups[0]["anchor"]))==2
            assert not api("duplicates?page=2")
        else:
            assert not groups,groups
        for field,value,count in [("message_min","1",expected),("message_max","1",0),
                                  ("part_min","8",expected),("part_max","7",0)]:
            assert matches(field,value)==count,(field,value)
        largest=api("largest")
        assert len(largest)==expected and largest[0]["size"]==8192
        api("smart",{"name":"Reports","criteria":{"adv":[{"field":"extension","value":"txt"}]}})
        assert api("smart")[0]["name"]=="Reports"
        api("smart",dict(previous=api("smart"),replace=[dict(name="Work/Reports",criteria=dict(q="Report"))]))
        assert api("smart")[0]["criteria"]["_order"]==0
        api("smart",dict(previous=api("smart"),replace=[dict(name="Reports",criteria={})]))
        api("smart",{"name":"Reports","remove":True})
        assert not api("smart")
        for i in range(2):
            msg=EmailMessage()
            msg["From"]="reply@example.test"
            msg["Message-ID"]=f"<reply{i}@example.test>"
            msg["References"]="<shared@example.test>" if not i else "<reply0@example.test>"
            msg.set_content("Test")
            path=folder/f"reply{i}.eml"
            path.write_bytes(msg.as_bytes())
            done(submit(path))
        assert matches("thread",str(largest[0]["email_id"]))==expected+2
        split=EmailMessage()
        split["From"]="source@example.test"
        split["Message-ID"]="<separate-parts@example.test>"
        split.set_content("Test")
        split.add_attachment(b"a"*100,maintype="application",subtype="pdf",filename="tiny.PDF")
        split.add_attachment(b"b"*16384,maintype="image",subtype="jpeg",filename="photo.jpg")
        path=folder/"split.eml"
        path.write_bytes(split.as_bytes())
        done(submit(path))
        def query(adv,group=True):
            rules=[dict(field=f,value=v,op=op,**{"not":neg}) for f,v,op,neg in adv]
            return api("search",dict(adv=rules,same_attachment=group))["total"]
        size=("part_min","10","AND",False)
        pdf=("extension","pdf","AND",False)
        assert query([pdf,size],False)==1
        assert query([pdf,size])==0
        assert query([pdf,("mime","image/jpeg","AND",False)])==0
        assert query([pdf,("part_min","10","OR",False)])==1
        assert query([pdf,("part_min","10","AND",True)])==1
        assert query([size,("attachments","photo.jpg","AND",False)])==1
        assert query([size,("attachments","tiny.PDF","AND",False)])==0
        assert query([size,("part_max","1","AND",False)])==0
        threads=api("search",dict(group_threads=True,size=1))
        assert threads["total"]==2,threads
        groups=api("search",dict(group_threads=True))["items"]
        ids=max((g["members"] for g in groups),key=len)
        assert len(ids)==expected+2
        assert len(api("search?count=0",dict(subset=ids[1:]))["items"])==expected+1
        duplicates=api("duplicate-plan",{"mode":1})
        assert len(duplicates)==expected-2
        assert all(r["keeper"]!=r["id"] for r in duplicates)
        preview=api("search?count=0",dict(attachment_preview=True,size=250))
        multi=next(r for r in preview["items"] if len(r["parts"])==2)
        assert len({p["path"] for p in multi["parts"]})==2
        for _ in range(120):
            parts=api("emails/"+str(largest[0]["email_id"]))["parts"]
            if not any(p.get("extract_status") in ("running","pending") for p in parts):
                break
            time.sleep(.25)
        api("remove-attachment",largest[0])
        assert matches("extension","txt")==expected-1
        assert api("overview")["messages"]==expected+3
        api("remove-attachment",dict(email_id=multi["id"],paths=[p["path"] for p in multi["parts"]],
                                     raw_sha256=multi["parts"][0]["raw_sha256"]))
        assert not matches("extension","pdf") and not matches("extension","jpg")
        assert api("overview")["messages"]==expected+3
        print("Overview, duplicates and attachment queries OK")
finally:
    load.disable()
