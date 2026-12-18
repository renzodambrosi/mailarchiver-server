"""Isolated child process for one archive."""
import os
import threading
import uvicorn
from . import db, worker
from .web import app

if __name__=="__main__":
    db.init_schema()
    threading.Thread(target=worker.main,args=(False,),daemon=True).start()
    uvicorn.run(app,uds=os.environ["ARCHIVE_SOCKET"],access_log=False,proxy_headers=False)
