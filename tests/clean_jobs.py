"""Integration check. Only run on a disposable empty DB."""
from mailarchive import db, web


def check():
    db.init_schema()
    with db.conn() as c:
        assert not c.execute("SELECT id FROM jobs LIMIT 1").fetchone()
        for status in ("done","cancelled","running","paused","waiting","filter_pending","queued","error"):
            c.execute("INSERT INTO jobs(type,status) VALUES ('import_path',%s)",(status,))
        c.execute("INSERT INTO emails(raw_sha256,raw_size,intake) SELECT md5(i::text),123,1 FROM generate_series(1,10000) i")
    with db.conn() as c:
        # Even if the worker has locked an email, history cleanup must finish.
        c.execute("SELECT id FROM emails WHERE id=1 FOR UPDATE")
        assert web.jobs_clean(web.JobsClean(what="done"))=={"deleted":2}
        assert web.jobs_clean(web.JobsClean(what="done"))=={"deleted":0}
        assert {j["status"] for j in web.list_jobs()}=={"running","paused","waiting","filter_pending","queued","error"}
        assert web.jobs_clean(web.JobsClean(what="error"))=={"deleted":1}
        assert len(web.list_jobs())==5
        assert c.execute("SELECT count(*) n FROM emails WHERE intake=1").fetchone()["n"]==10000
        try:
            web.get_job(1)
        except web.HTTPException as e:
            assert e.status_code==404
        else:
            raise AssertionError("Cleared job visible")
    print("Cleanup and 10000 linked emails OK")


if __name__=="__main__":
    check()
