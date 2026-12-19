"""Read-only checks on complete EMLs and content-addressed blobs."""
import csv
import hashlib
from pathlib import Path
from . import db,store
from .config import settings


def check(ctx):
    folder=Path(settings.export_dir)
    folder.mkdir(exist_ok=True,parents=True)
    name=f"mailarchive-integrity-{ctx.id}.csv"
    temp=folder/("."+name+".part")
    n=errors=0
    try:
        with temp.open("w",encoding="utf-8",newline="") as stream:
            report=csv.writer(stream)
            report.writerow(["kind","id_or_sha256"])
            with db.conn() as c:
                bounds=c.execute("""SELECT coalesce(max(id),0) last_id,count(*) total,
                    (SELECT count(*) FROM blobs) blobs FROM emails WHERE purged_at IS NULL""").fetchone()
            ctx.update(0,bounds["total"]+bounds["blobs"],"SHA-256",force=True)
            for phase in ("eml","blob"):
                last=0 if phase=="eml" else ""
                while True:
                    with db.conn() as c:
                        rows=c.execute("SELECT id FROM emails WHERE id>%s AND id<=%s AND purged_at IS NULL ORDER BY id LIMIT 200",
                            (last,bounds["last_id"])) if phase=="eml" else c.execute("SELECT sha256 id FROM blobs WHERE sha256>%s ORDER BY sha256 LIMIT 200",(last,))
                        page=rows.fetchall()
                    if not page:
                        break
                    for row in page:
                        last=row["id"]
                        ctx.check_cancel()
                        with db.conn() as c,c.cursor() as cur:
                            if phase=="eml":
                                ok=store.verify_email(cur,last)
                            else:
                                b=cur.execute("SELECT size,data FROM blobs WHERE sha256=%s",(last,)).fetchone()
                                ok=b and b["size"]==len(b["data"]) and hashlib.sha256(b["data"]).hexdigest()==last
                        if not ok:
                            report.writerow([phase,last])
                            errors+=1
                        n+=1
                        ctx.update(progress=n,message=f"SHA-256 · {phase} · {errors} !")
        temp.replace(folder/name)
    finally:
        temp.unlink(missing_ok=True)
    return dict(checked=n,errors=errors,file=name),f"SHA-256 · {n} · {errors} ! · {name}"
