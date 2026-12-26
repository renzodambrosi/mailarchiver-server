"""Public authentication gateway. Archive servers listen only on private Unix sockets."""
import asyncio
import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import subprocess
import sys
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

import httpx
from .public_url import PUBLIC, ORIGIN, PREFIX, COOKIE_PATH, SUFFIX
from .localization import template, english
from .diagnostics import install, tr
import jwt
import psycopg
import uvicorn
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse, JSONResponse
from psycopg import sql
from psycopg.rows import dict_row
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

env = os.environ.get
ROOT = Path("/srv/archives")
STATIC = Path(__file__).parent / "static"

SECURE = PUBLIC.startswith("https://")
ISSUER = env("OIDC_ISSUER","").rstrip("/")
CLIENT = env("OIDC_CLIENT_ID")
CALLBACK = PUBLIC+"/auth/callback"
SECRET = os.environ["SERVER_SECRET"].encode()
# __Host- cookies must use Path=/, so use scoped __Secure- cookies below a prefix.
COOKIE = (("__Secure-archive" if PREFIX else "__Host-archive") if SECURE else "archive_session") + SUFFIX
OIDC_COOKIE = ("__Secure-oidc" if PREFIX else "__Host-oidc") + SUFFIX
ph = PasswordHasher()
dummy = ph.hash(secrets.token_hex())
children = {}
log = logging.getLogger("uvicorn.error")


def registry():
    return psycopg.connect(host="db",dbname="registry",user="postgres",
                           password=os.environ["POSTGRES_PASSWORD"],row_factory=dict_row)


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def derive(uid, purpose):
    return hmac.new(SECRET,f"{uid}/{purpose}".encode(),"sha256").hexdigest()


def password(value):
    if not isinstance(value,str) or not 12<=len(value)<=256:
        raise HTTPException(400,"Servono da 12 a 256 caratteri")
    return ph.hash(value)


def username(value):
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,62}",value):
        raise HTTPException(400,"Usa lettere minuscole, numeri, punti, trattini o underscore")
    return value


def init():
    if len(SECRET)<32:
        raise RuntimeError("Check SERVER_SECRET")
    if ISSUER and (not ISSUER.startswith("https://") or not CLIENT or not env("OIDC_CLIENT_SECRET") or not SECURE):
        raise RuntimeError("Keycloak requires HTTPS, client ID and secret")
    with registry() as c:
        c.execute("""
        REVOKE CONNECT ON DATABASE registry FROM public;
        CREATE TABLE IF NOT EXISTS members(
          id serial PRIMARY KEY, login text UNIQUE NOT NULL, pw text, admin boolean DEFAULT false,
          enabled boolean DEFAULT true, issuer text, sub text, UNIQUE(issuer,sub));
        ALTER TABLE members ADD COLUMN IF NOT EXISTS totp text;
        ALTER TABLE members ADD COLUMN IF NOT EXISTS last_step bigint DEFAULT -1;
        ALTER TABLE members ADD COLUMN IF NOT EXISTS quota_mib bigint NOT NULL DEFAULT 0;
        ALTER TABLE members ADD COLUMN IF NOT EXISTS deposit_hash text;
        CREATE TABLE IF NOT EXISTS sessions(
          token text PRIMARY KEY, member int REFERENCES members(id), expires timestamptz NOT NULL);
        """)
        if not c.execute("SELECT id FROM members LIMIT 1").fetchone():
            c.execute("INSERT INTO members(login,pw,admin) VALUES(%s,%s,true)",
                      (username(env("ADMIN_USER","admin")),password(env("ADMIN_PASSWORD"))))


def provision(uid):
    # No shared DB roles, search paths or OS identities between tenants.
    role=f"archive_{uid}"
    ident=sql.Identifier(role)
    pwd=derive(uid,"postgres")
    with registry() as c:
        c.autocommit=True
        if not c.execute("SELECT 1 FROM pg_roles WHERE rolname=%s",(role,)).fetchone():
            c.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(ident,sql.Literal(pwd)))
        if not c.execute("SELECT 1 FROM pg_database WHERE datname=%s",(role,)).fetchone():
            c.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(ident,ident))
        c.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(ident))
    home=ROOT/str(uid)
    user=20000+uid
    for path in [home]+[home/d for d in ("import","export","work","data")]:
        if path.is_symlink():
            raise ValueError("directory non valida")
        path.mkdir(mode=0o700,exist_ok=True)
        os.chown(path,user,user)
        path.chmod(0o700)
    sock=Path("/run/archives")/str(uid)
    sock.mkdir(mode=0o700,exist_ok=True)
    os.chown(sock,user,user)
    (sock/"api").unlink(missing_ok=True)
    config={k:v for k,v in os.environ.items() if k.startswith(("OCR_","MS_","EXTRACT_","TIKA_","IMAP_EXCLUDE_","IMAP_RECONNECT_","MAX_","PDF_"))
            or k in ("PATH","LANG","TZ","LANG_PRIORITY","IMAGE_DECODE_TIMEOUT","DB_POOL_SIZE","UPLOAD_MAX_GB","DEDUP_MODE","ALLOW_INSECURE_IMAP","SSL_CERT_FILE")}
    config.update(QUOTA_FILE=f"/run/quota-{uid}",DEPOSIT_KEY=derive(uid,"deposit"),HOME=str(home),TMPDIR=str(home/"work"),TENANT_HOME=str(home),
                  EXPORT_DIR_INTERNAL=str(home/"export"),WORK_DIR=str(home/"work"),DATA_DIR=str(home/"data"),
                  DATABASE_URL=f"postgresql://{role}:{pwd}@db/{role}",SECRET_KEY=derive(uid,"credentials"),
                  PYTHONDONTWRITEBYTECODE="1",PYTHONUNBUFFERED="1",ARCHIVE_SOCKET=str(sock/"api"),
                  PUBLIC_URL=PUBLIC)
    return subprocess.Popen([sys.executable,"-m","mailarchive.tenant"],env=config,
                            user=user,group=user,extra_groups=[],umask=0o077)


def manage():
    with registry() as c:
        limits={u["id"]:u["quota_mib"] for u in c.execute("SELECT id,quota_mib FROM members WHERE enabled")}
    ids=set(limits)
    for uid,quota in limits.items():
        dest=Path("/run")/f"quota-{uid}"
        if not dest.exists() or dest.read_text()!=str(quota):
            temp=dest.with_suffix(".tmp")
            temp.write_text(str(quota))
            temp.chmod(0o644)
            temp.replace(dest)
    for uid,proc in list(children.items()):
        if uid not in ids or proc.poll() is not None:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            del children[uid]
    for uid in sorted(ids-children.keys()):
        try:
            children[uid]=provision(uid)
        except Exception:
            log.exception("Archive %s failed to start",uid)


async def supervisor():
    while True:
        try:
            await run_in_threadpool(manage)
        except Exception:
            log.exception("Supervisor")
        await asyncio.sleep(3)


@asynccontextmanager
async def lifespan(app):
    ROOT.mkdir(exist_ok=True)
    Path("/run/archives").mkdir(exist_ok=True)
    init()
    task=asyncio.create_task(supervisor())
    servers=[]
    if env("DEPOSIT_ENABLED")=="true":
        from .deposit import start
        servers=await start(registry,digest,derive)
    yield
    for listener in servers:
        listener.close()
        await listener.wait_closed()
    task.cancel()
    for proc in list(children.values()):
        if proc.poll() is None:
            proc.terminate()


app=FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)


def current(token):
    with registry() as c:
        return c.execute("""SELECT id,login,admin,totp IS NOT NULL AS mfa,pw IS NOT NULL AS local FROM members
            JOIN sessions ON member=id WHERE token=%s AND expires>now() AND enabled""",(digest(token),)).fetchone()


@app.middleware("http")
async def protect(req,call_next):
    from fastapi.responses import JSONResponse
    path=req.url.path
    if req.method not in ("GET","HEAD") and (req.headers.get("origin")!=ORIGIN or req.headers.get("sec-fetch-site")=="cross-site"):
        return JSONResponse({"detail":tr("Origine non valida, controlla PUBLIC_URL")},403)
    public=path in ("/login","/auth/local","/auth/keycloak","/auth/callback","/health","/assets/server.css","/assets/login.js","/assets/preferences.js","/mobile.webmanifest","/mobile-sw.js","/assets/ma-192.png","/assets/ma-512.png")
    if not public:
        token=req.cookies.get(COOKIE,"")
        user=await run_in_threadpool(current,token) if token else None
        if not user:
            if path.startswith(("/api/","/auth/","/manage/")):
                return JSONResponse({"detail":tr("Accedi nuovamente")},401)
            return RedirectResponse(PREFIX+"/login?view="+("mobile" if path=="/mobile" else "desktop" if path=="/desktop" else "auto"),303)
        if (path=="/admin" or path.startswith("/manage/")) and not user["admin"]:
            return JSONResponse({"detail":tr("Accesso riservato")},403)
        req.state.user=user
    response=await call_next(req)
    response.headers["Cache-Control"]="no-store"
    response.headers["Referrer-Policy"]="same-origin"
    response.headers["X-Content-Type-Options"]="nosniff"
    response.headers["X-Frame-Options"]="SAMEORIGIN"
    return response


install(app)


def session(uid,view):
    token=secrets.token_urlsafe(36)
    with registry() as c:
        c.execute("DELETE FROM sessions WHERE expires<=now()")
        c.execute("INSERT INTO sessions VALUES(%s,%s,now()+interval '12 hours')",(digest(token),uid))
    res=RedirectResponse(COOKIE_PATH + (view if view in ("mobile","desktop") else ""),303)
    res.set_cookie(COOKIE,token,path=COOKIE_PATH,max_age=43200,secure=SECURE,httponly=True,samesite="lax")
    return res


@app.get("/favicon.ico")
def icon():
    from fastapi.responses import Response
    return Response(status_code=204)


@app.get("/health")
def health():
    return {"ok":True,"keycloak":bool(ISSUER),"version":Path(__file__).with_name("VERSION").read_text().strip()}


@app.get("/login")
def login(req:Request):
    return template(req,"login.html")


@app.get("/mobile.webmanifest")
def manifest():
    from fastapi.responses import JSONResponse
    return JSONResponse({
        "name":"Mail Archiver", "short_name":"Mail Archiver",
        "id":PREFIX+"/mobile","start_url":PREFIX+"/mobile","scope":PREFIX+"/",
        "display":"standalone","theme_color":"#075965","background_color":"#075965",
        "icons":[{"src":f"{PREFIX}/assets/ma-{n}.png","sizes":f"{n}x{n}","type":"image/png"}
                 for n in (192,512)]
    },media_type="application/manifest+json")


@app.get("/mobile-sw.js")
def mobile_worker():
    return FileResponse(STATIC/"mobile-sw.js",media_type="text/javascript")


@app.get("/assets/{name}")
def assets(name:str,req:Request):
    if name not in ("ma-192.png","ma-512.png","preferences.js","server.css","login.js","mobile.js","attachments.js","admin.js","client.js"):
        raise HTTPException(404)
    return template(req,name) if name.endswith(".js") else FileResponse(STATIC/name)


@app.get("/auth/keycloak")
def oidc_start(view:str="auto"):
    if not ISSUER:
        raise HTTPException(404)
    state,nonce,verifier=[secrets.token_urlsafe(36) for _ in range(3)]
    payload=jwt.encode(dict(state=state,nonce=nonce,verifier=verifier,view=view,exp=int(time.time())+600),
                       derive(0,"oidc"),algorithm="HS256")
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    query=urlencode(dict(client_id=CLIENT,redirect_uri=CALLBACK,response_type="code",scope="openid profile",
                         state=state,nonce=nonce,code_challenge=challenge,code_challenge_method="S256"))
    res=RedirectResponse(ISSUER+"/protocol/openid-connect/auth?"+query)
    res.set_cookie(OIDC_COOKIE,payload,path=COOKIE_PATH,max_age=600,secure=True,httponly=True,samesite="lax")
    return res


def keycloak_identity(code,state,cookie):
    ctx=jwt.decode(cookie,derive(0,"oidc"),algorithms=["HS256"],options={"require":["exp"]})
    if not secrets.compare_digest(ctx["state"],state):
        raise ValueError()
    base=ISSUER+"/protocol/openid-connect/"
    response=httpx.post(base+"token",data=dict(client_id=CLIENT,client_secret=env("OIDC_CLIENT_SECRET"),
        grant_type="authorization_code",redirect_uri=CALLBACK,code=code,code_verifier=ctx["verifier"]),timeout=15)
    token=response.raise_for_status().json()["id_token"]
    keys=httpx.get(base+"certs",timeout=10).raise_for_status().json()["keys"]
    kid=jwt.get_unverified_header(token)["kid"]
    key=next(k for k in keys if k["kid"]==kid and k["kty"]=="RSA" and k.get("use","sig")=="sig")
    claims=jwt.decode(token,jwt.PyJWK.from_dict(key).key,algorithms=["RS256"],issuer=ISSUER,audience=CLIENT,
                      options={"require":["iss","aud","iat","exp","sub","nonce"]})
    if claims["nonce"]!=ctx["nonce"] or claims.get("azp",CLIENT)!=CLIENT:
        raise ValueError()
    return claims["sub"],ctx["view"]


@app.get("/auth/callback")
def callback(req:Request,state:str="",code:str=""):
    if not ISSUER:
        raise HTTPException(404)
    try:
        sub,view=keycloak_identity(code,state,req.cookies.get(OIDC_COOKIE,""))
    except Exception:
        raise HTTPException(401,"Autenticazione Keycloak non riuscita") from None
    with registry() as c:
        if env("OIDC_AUTO_CREATE","false").lower()=="true":
            c.execute("INSERT INTO members(login,issuer,sub) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",
                      ("kc-"+digest(ISSUER+"/"+sub)[:16],ISSUER,sub))
        user=c.execute("SELECT id FROM members WHERE issuer=%s AND sub=%s AND enabled",(ISSUER,sub)).fetchone()
    if not user:
        raise HTTPException(403,"Identità non abilitata. Chiedi all’amministratore di associare il tuo ID Keycloak.")
    res=session(user["id"],view)
    res.delete_cookie(OIDC_COOKIE,path=COOKIE_PATH,secure=True,httponly=True)
    return res


attempts=defaultdict(deque)
def vault(uid):
    from cryptography.fernet import Fernet
    return Fernet(base64.urlsafe_b64encode(bytes.fromhex(derive(uid,"totp-v1"))))


def match_step(key,code,now):
    if not isinstance(code,str) or not re.fullmatch("[0-9]{6}",code):
        return None
    step=int(now)//30
    for counter in (step,step-1,step+1):
        block=hmac.digest(key,counter.to_bytes(8,"big"),"sha1")
        pos=block[-1]&15
        value=int.from_bytes(block[pos:pos+4],"big") & 0x7fffffff
        if hmac.compare_digest(code,f"{value%1000000:06}"):
            return counter


def consume(c,uid,secret,code):
    step=match_step(vault(uid).decrypt(secret.encode()),code,time.time())
    if step is None or not c.execute("""UPDATE members SET last_step=%s
        WHERE id=%s AND totp=%s AND last_step<%s RETURNING id""",(step,uid,secret,step)).fetchone():
        raise HTTPException(401,"TOTP non valido o già usato / Invalid or reused TOTP")


@app.post("/auth/totp")
def factor(req:Request,data:dict):
    from cryptography.fernet import InvalidToken
    uid=req.state.user["id"]
    with registry() as c:
        u=c.execute("SELECT pw,totp FROM members WHERE id=%s FOR UPDATE",(uid,)).fetchone()
        try:
            if not u["pw"] or not ph.verify(u["pw"],str(data.get("password",""))[:257]):
                raise HTTPException(403,"Password")
        except VerificationError:
            raise HTTPException(403,"Password")
        cipher=vault(uid)
        if u["totp"]:
            if data.get("action")!="disable":
                raise HTTPException(409,"TOTP enabled")
            consume(c,uid,u["totp"],data.get("code"))
            c.execute("UPDATE members SET totp=NULL,last_step=-1 WHERE id=%s",(uid,))
        elif data.get("action")=="start":
            key=secrets.token_bytes(20)
            return {"key":base64.b32encode(key).decode(),"ticket":cipher.encrypt(key).decode()}
        elif data.get("action")=="enable":
            try:
                key=cipher.decrypt(str(data.get("ticket","")).encode(),ttl=300)
            except InvalidToken:
                raise HTTPException(400,"TOTP expired")
            step=match_step(key,data.get("code"),time.time())
            if step is None:
                raise HTTPException(400,"TOTP")
            c.execute("UPDATE members SET totp=%s,last_step=%s WHERE id=%s",(cipher.encrypt(key).decode(),step,uid))
        else:
            raise HTTPException(400,"TOTP")
        c.execute("DELETE FROM sessions WHERE member=%s AND token<>%s",(uid,digest(req.cookies[COOKIE])))
    return {"ok":True}


login_slots=asyncio.Semaphore(3)


@app.post("/auth/local")
async def local(req:Request):
    data=await req.json()
    name=str(data.get("login","")).lower().strip()[:64]
    record=attempts[name]
    while record and time.monotonic()-record[0]>300:
        record.popleft()
    if len(record)>=10:
        raise HTTPException(429,"Troppi tentativi, riprova fra cinque minuti")
    record.append(time.monotonic())
    def check():
        with registry() as c:
            user=c.execute("SELECT id,pw,totp FROM members WHERE login=%s AND enabled",(name,)).fetchone()
        try:
            ph.verify(user["pw"] if user and user["pw"] else dummy,str(data.get("password",""))[:257])
        except VerificationError:
            raise HTTPException(401,"Credenziali non valide")
        if not user or not user["pw"]:
            raise HTTPException(401,"Credenziali non valide")
        if user["totp"]:
            with registry() as c:
                consume(c,user["id"],user["totp"],data.get("code"))
        return session(user["id"],data.get("view"))
    async with login_slots:
        res=await run_in_threadpool(check)
    attempts.pop(name,None)
    return res


@app.post("/auth/logout")
def logout(req:Request):
    with registry() as c:
        c.execute("DELETE FROM sessions WHERE token=%s",(digest(req.cookies[COOKIE]),))
    res=RedirectResponse(PREFIX+"/login",303)
    res.delete_cookie(COOKIE,path=COOKIE_PATH,secure=SECURE,httponly=True)
    return res


@app.get("/auth/me")
def me(req:Request):
    return req.state.user


@app.post("/auth/password")
def change(req:Request,data:dict):
    with registry() as c:
        user=req.state.user
        old=c.execute("SELECT pw FROM members WHERE id=%s",(user["id"],)).fetchone()["pw"]
        try:
            if not old or not ph.verify(old,str(data.get("old",""))):
                raise HTTPException(403,"Password errata")
        except VerificationError:
            raise HTTPException(403,"Password errata")
        c.execute("UPDATE members SET pw=%s WHERE id=%s",(password(data["password"]),user["id"]))
        c.execute("DELETE FROM sessions WHERE member=%s",(user["id"],))
    return {"ok":True}


@app.get("/auth/deposit")
def deposit_status(req:Request):
    with registry() as c:
        user=c.execute("SELECT login,deposit_hash IS NOT NULL AS enabled FROM members WHERE id=%s",
                       (req.state.user["id"],)).fetchone()
    return dict(**user,available=env("DEPOSIT_ENABLED")=="true",host=urlsplit(PUBLIC).hostname,
                tls=env("DEPOSIT_TLS_PORT","1993"),starttls=env("DEPOSIT_STARTTLS_PORT","1143"))


@app.post("/auth/deposit")
def deposit_change(req:Request,data:dict):
    if env("DEPOSIT_ENABLED")!="true":
        raise HTTPException(409,"Deposito disabilitato")
    pw=secrets.token_urlsafe(27) if data.get("enabled") is True else None
    with registry() as c:
        c.execute("UPDATE members SET deposit_hash=%s WHERE id=%s",(digest(pw) if pw else None,req.state.user["id"]))
    return {"password":pw}


@app.post("/manage/update-request")
def update_request(data:dict):
    version=str(data.get("version",""))
    if not re.fullmatch(r"[0-9]{1,8}\.[0-9]{1,8}\.[0-9]{1,8}",version):
        return JSONResponse({"detail":"Invalid version"},400)
    temp=ROOT/("update-"+secrets.token_hex(12))
    with temp.open("x") as f:
        f.write(version+"\n")
    temp.replace(ROOT/"update.request")
    return {"path":"STORAGE/update.request"}


@app.get("/manage/users")
def users():
    with registry() as c:
        rows=c.execute("SELECT id,login,admin,enabled,sub,quota_mib,totp IS NOT NULL AS mfa,pw IS NOT NULL AS local FROM members ORDER BY id").fetchall()
        for row in rows:
            uid=row["id"]
            from .capacity import files_size
            row["files"]=files_size(ROOT/str(uid))
            row["ready"]=uid in children and Path(f"/run/archives/{uid}/api").is_socket()
            row["bytes"]=c.execute("SELECT pg_database_size(oid) AS n FROM pg_database WHERE datname=%s",
                                    (f"archive_{uid}",)).fetchone()
            row["bytes"]=(row["bytes"] or {}).get("n",0)
        return {"users":rows,"keycloak":bool(ISSUER)}


@app.post("/manage/users")
def save_user(req:Request,data:dict):
    uid=int(data.get("id",0))
    sub=str(data.get("sub") or "").strip() or None
    if sub and not ISSUER:
        raise HTTPException(400,"Keycloak non configurato")
    pw=password(data["password"]) if data.get("password") else None
    try:
        with registry() as c:
            c.execute("LOCK TABLE members IN SHARE ROW EXCLUSIVE MODE")
            if uid:
                if uid==req.state.user["id"]:
                    raise HTTPException(400,"Usa il cambio password personale")
                old=c.execute("SELECT * FROM members WHERE id=%s",(uid,)).fetchone()
                if not old:
                    raise HTTPException(404)
                if not data.get("sso_only"):
                    pw=pw or old["pw"]
            if data.get("sso_only"):
                pw=None
            if not pw and not sub:
                raise HTTPException(400,"Indica una password o un ID Keycloak")
            admin=data.get("admin") is True
            if uid:
                c.execute("UPDATE members SET deposit_hash=NULL,pw=%s,admin=%s,enabled=%s,issuer=%s,sub=%s WHERE id=%s",
                          (pw,admin,data.get("enabled") is True,ISSUER if sub else None,sub,uid))
                c.execute("DELETE FROM sessions WHERE member=%s",(uid,))
            else:
                uid=c.execute("INSERT INTO members(login,pw,admin,issuer,sub) VALUES(%s,%s,%s,%s,%s) RETURNING id",
                          (username(str(data.get("login","")).lower()),pw,admin,ISSUER if sub else None,sub)).fetchone()["id"]
            if "quota_mib" in data:
                n=data["quota_mib"]
                if type(n)!=int or not 0<=n<=1000000000:
                    raise HTTPException(400,"Quota MiB")
                c.execute("UPDATE members SET quota_mib=%s WHERE id=%s",(n,uid))
            if data.get("reset_totp") is True or not pw:
                c.execute("UPDATE members SET totp=NULL,last_step=-1 WHERE id=%s",(uid,))
            if not c.execute("SELECT 1 FROM members WHERE admin AND enabled AND pw IS NOT NULL").fetchone():
                raise HTTPException(400,"Mantieni un amministratore locale attivo")
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409,"Nome o identità già utilizzati")
    return {"ok":True}


@app.get("/")
def landing(req:Request):
    phone=re.search("Android.*Mobile|iPhone|iPod|Windows Phone",req.headers.get("user-agent",""),re.I)
    return RedirectResponse(PREFIX + ("/mobile" if phone or req.headers.get("sec-ch-ua-mobile")=="?1" else "/desktop"))


@app.get("/admin")
def admin(req:Request):
    return template(req,"admin.html")


@app.get("/mobile")
def mobile(req:Request):
    return template(req,"mobile.html")


@app.api_route("/{path:path}",methods=["GET","POST","PUT","DELETE","PATCH","HEAD"])
async def forward(req:Request,path:str):
    if path=="desktop":
        path=""
    elif not path.startswith(("api/","static/")):
        raise HTTPException(404)
    uid=req.state.user["id"]
    sock=f"/run/archives/{uid}/api"
    if uid not in children or not Path(sock).is_socket():
        return template(req,"starting.html",503)
    if path in ("","static/app.js"):
        return template(req,"index.html" if not path else "app.js")
    client=httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=sock),timeout=600)
    headers={k:v for k,v in req.headers.items() if k in ("content-type","accept","accept-language","range","content-length")}
    headers["accept-language"] = "en" if english(req) else "it"
    url="http://archive/"+quote(path,safe="/")+"?"+req.url.query
    try:
        request=client.build_request(req.method,url,content=req.stream() if req.method in ("POST","PUT","PATCH","DELETE") else None,headers=headers)
        response=await client.send(request,stream=True)
    except Exception:
        await client.aclose()
        raise HTTPException(503,"Archivio in avvio o non raggiungibile")
    async def close():
        await response.aclose()
        await client.aclose()
    out={k:v for k,v in response.headers.items() if k not in ("connection","transfer-encoding","set-cookie","date","server")}
    return StreamingResponse(response.aiter_raw(),response.status_code,headers=out,background=BackgroundTask(close))


if __name__=="__main__":
    tls=env("TLS_ENABLED","false").lower()=="true"
    uvicorn.run(app,host="0.0.0.0",port=8080,proxy_headers=False,access_log=False,
                ssl_certfile="/certs/fullchain.pem" if tls else None,ssl_keyfile="/certs/privkey.pem" if tls else None)
