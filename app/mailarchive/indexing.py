"""Shared criteria for paginated diagnostics and reprocessing the same selection."""
from fastapi import APIRouter, HTTPException
from . import db, jobs

router=APIRouter()
RULES={
    "errors":"p.extract_status='error'",
    "empty":"p.extract_status IN ('done','skipped','error') AND coalesce(btrim(p.text_content),'')=''",
    "ocr":"p.ocr",
    "office":r"""(p.filename ~* '\.(doc[xm]?|xls[xm]?|ppt[xm]?|od[tsgp])$'
              OR p.content_type ~* '(openxmlformats|opendocument|msword|ms-excel|ms-powerpoint)')""",
}
BASE="p.kind='leaf' AND p.extract_method IS DISTINCT FROM 'body'"


def criteria(group,mime):
    if group not in RULES:
        raise HTTPException(400,"Categoria non valida")
    sql=BASE+" AND "+RULES[group]
    if mime:
        return sql+" AND coalesce(p.content_type,'application/octet-stream')=%s",(mime,)
    return sql,()


@router.get("/api/index/list/{group}")
def listing(group:str,mime:str="",page:int=1):
    where,args=criteria(group,mime)
    all_rows,_=criteria(group,"")
    with db.conn() as c:
        types=c.execute(f"""SELECT coalesce(p.content_type,'application/octet-stream') AS mime,count(*) AS n
            FROM mime_parts p WHERE {all_rows} GROUP BY 1 ORDER BY 2 DESC,1""").fetchall()
        total=sum(r["n"] for r in types if not mime or mime==r["mime"])
        pages=max(1,(total+99)//100)
        page=min(max(1,page),pages)
        items=c.execute(f"""SELECT p.email_id,p.filename,p.content_type,p.size,p.extract_method,p.extract_error,
            e.subject,e.from_addr,e.date FROM mime_parts p JOIN emails e ON e.id=p.email_id
            WHERE {where} ORDER BY p.id DESC LIMIT 100 OFFSET %s""",args+((page-1)*100,)).fetchall()
    return dict(types=types,total=total,pages=pages,page=page,items=items)


@router.post("/api/index/retry/{group}")
def retry(group:str,mime:str=""):
    criteria(group,mime)
    return {"job_id":jobs.enqueue("reindex",{"group":group,"mime":mime})}
