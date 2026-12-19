"""Read-only Gmail remote scan. Never use a header match as proof of identity."""
import hashlib
import re
from . import db,store


def run(ctx,r,acc):
    if acc["provider"]!="gmail" or not r.is_gmail:
        raise ValueError("Gmail only")
    f=r.all_mail_folder(r.folders())
    if not f:
        raise ValueError("Gmail All Mail unavailable")
    folder=f["raw"]
    uv=r.select(folder,readonly=True)
    if not uv:
        raise ValueError("UIDVALIDITY")
    ids=r.uid_search(None,"ALL")
    linked=known=candidates=0
    for i in range(0,len(ids),200):
        ctx.check_cancel()
        batch=ids[i:i+200]
        with db.conn() as c:
            seen={x["uid"] for x in c.execute("""SELECT uid FROM email_locations
                WHERE account_id=%s AND folder=%s AND uidvalidity=%s AND uid=ANY(%s)""",
                (acc["id"],folder,uv,batch))}
        known+=len(seen)
        todo=[u for u in batch if u not in seen]
        headers={}
        if todo:
            for h in r.fetch(todo,"(UID X-GM-MSGID BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])"):
                m=re.search(rb"(?im)^message-id:\s*([^\r\n]+)",h["body"] or b"")
                if m and h["gm_msgid"] and h["uid"] in todo:
                    headers[h["uid"]]=(store.normalize_msgid(m[1].decode(errors="replace")),h["gm_msgid"])
        with db.conn() as c:
            mids={x["msgid_norm"] for x in c.execute("""SELECT msgid_norm FROM emails
                WHERE msgid_norm=ANY(%s) AND purged_at IS NULL""",([h[0] for h in headers.values()],))}
        matches=[uid for uid,h in headers.items() if h[0] in mids]
        candidates+=len(matches)
        for j in range(0,len(matches),8):
            ctx.check_cancel()
            for item in r.fetch(matches[j:j+8],"(UID X-GM-MSGID INTERNALDATE BODY.PEEK[])"):
                uid=item["uid"]
                if not item["body"] or not item["internal_date"] or uid not in headers or item["gm_msgid"]!=headers[uid][1]:
                    continue
                with db.conn() as c,c.cursor() as cur:
                    row=cur.execute("""SELECT id FROM emails WHERE raw_sha256=%s AND purged_at IS NULL FOR SHARE""",
                        (hashlib.sha256(item["body"]).hexdigest(),)).fetchone()
                    if row and store.verify_email(cur,row["id"]):
                        store.add_locations(cur,row["id"],[dict(vfolder=acc["name"]+"/Gmail",source_type="imap",hidden=True,
                            account_id=acc["id"],folder=folder,uidvalidity=uv,uid=uid,internal_date=item["internal_date"])])
                        linked+=1
        ctx.update(min(i+200,len(ids)),len(ids),f"Gmail · SHA-256 {linked}",force=True)
    return dict(linked=linked,candidates=candidates,known=known,scanned=len(ids)),f"Gmail · UID +{linked} / {candidates} · {len(ids)}"
