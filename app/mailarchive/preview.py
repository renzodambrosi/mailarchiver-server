"""Document renderer in a networkless, unprivileged container without archive volumes."""
import asyncio
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile

from fastapi import FastAPI, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
lock=asyncio.Lock()
OFFICE={"doc","docx","xls","xlsx","ppt","pptx","odt","ods","odp","rtf","docm","xlsm","pptm","xlsb","pps","ppsx","ppsm"}
MAX=max(1,int(os.getenv("MAX_PREVIEW_MB","200")))*1024**2


def run(folder,cmd,timeout):
    with subprocess.Popen(cmd,cwd=folder,env=dict(HOME=str(folder),LANG="C.UTF-8",PATH="/usr/bin:/bin"),
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,start_new_session=True) as proc:
        try:
            stdout,_=proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid,signal.SIGKILL)
            raise HTTPException(422) from None
        if proc.returncode:
            raise HTTPException(422)
        return stdout


def render(data,ext,page):
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        file=folder/("document."+ext)
        file.write_bytes(data)
        if ext!="pdf":
            run(folder,["libreoffice","-env:UserInstallation="+(folder/"config").as_uri(),
                "--headless","--norestore","--convert-to","pdf","--outdir",tmp,str(file)],50)
        pdf=folder/"document.pdf"
        if not pdf.is_file():
            raise HTTPException(422)
        info=run(folder,["pdfinfo",str(pdf)],8)
        m=re.search(rb"(?m)^Pages:\s+(\d+)",info)
        if not m or not 1<=page<=int(m[1]):
            raise HTTPException(422)
        run(folder,["pdftoppm","-f",str(page),"-l",str(page),"-singlefile","-scale-to","1600",
                    "-jpeg",str(pdf),"page"],15)
        return Response((folder/"page.jpg").read_bytes(),media_type="image/jpeg",
                        headers={"X-Pages":str(int(m[1]))})


@app.post("/page/{ext}/{page}")
async def document(req:Request,ext:str,page:int):
    if ext not in OFFICE|{"pdf"} or page<1:
        raise HTTPException(415)
    if not 0<int(req.headers.get("content-length",0))<=MAX:
        raise HTTPException(413)
    async with lock:
        return await run_in_threadpool(render,await req.body(),ext,page)
