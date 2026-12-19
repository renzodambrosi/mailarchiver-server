"""Portable credentials. Only the encrypted envelope travels with the archive."""
import base64
import os
import json
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from fastapi import HTTPException
from .util import encrypt,decrypt


def ticket(password):
    if not password:
        return None
    if not 12<=len(password)<=256:
        raise HTTPException(400,"Usa una password di backup tra 12 e 256 caratteri")
    return encrypt(password)


def cipher(password,salt):
    key=Scrypt(salt=salt,length=32,n=2**15,r=8,p=1).derive(password.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def pack(accounts,secrets,password):
    salt=os.urandom(16)
    payload=json.dumps([accounts,secrets],sort_keys=True,default=str).encode()
    return salt+cipher(password,salt).encrypt(payload)


def unpack(blob,password):
    try:
        return json.loads(cipher(password,blob[:16]).decrypt(blob[16:]))
    except InvalidToken:
        raise ValueError("Password backup errata o credenziali danneggiate") from None


def restore(c,rows,secrets,ids):
    for a in rows:
        secret=secrets.get(str(a["id"]),{})
        row=c.execute("""INSERT INTO accounts(name,provider,host,port,use_ssl,tls_verify,username,auth_type,
            folders_exclude,secret_enc,oauth_enc,enabled) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,false)
            ON CONFLICT(name) DO NOTHING RETURNING id""",
            (a["name"],a["provider"],a["host"],a["port"],a["use_ssl"],a.get("tls_verify",True),
             a["username"],a["auth_type"],a.get("folders_exclude") or "",encrypt(secret.get("password")),
             encrypt(secret.get("oauth")))).fetchone()
        if row:
            ids[a["name"]]=row["id"]
            restore_automation(c,row["id"],a)
            for f in a.get("folder_state",[]):
                c.execute("""INSERT INTO account_folders(account_id,name,uidvalidity,last_uid)
                          VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                          (row["id"],f["name"],f["uidvalidity"],f["last_uid"]))


RANGES={"last":0,"all":-1,"24h":1,"7d":7,"30d":30}


def restore_automation(c,aid,a):
    days=a.get("sync_days",RANGES.get(a.get("sync_range"),0))
    mode=a.get("retention_mode","trash")
    scope=a.get("retention_scope","automatic")
    minutes=int(a.get("sync_minutes",0))
    age=int(a.get("retention_days",0))
    if (days not in RANGES.values() or mode not in ("permanent","trash")
            or scope not in ("automatic","manual","all") or minutes<0 or age<0):
        raise ValueError("Parametri non validi")
    plain=a.get("plain_imap",not a["use_ssl"] and not a.get("starttls",True))
    c.execute("""UPDATE accounts SET sync_minutes=%s,sync_days=%s,auto_filters=%s,
                 retention_days=%s,retention_mode=%s,retention_scope=%s,plain_imap=%s,
                 last_sync_at=%s,sync_cursor=%s,takeout_at=%s,last_check_at=%s WHERE id=%s AND NOT enabled""",
              (minutes,days,bool(a.get("auto_filters")),age,mode,scope,bool(plain),
               a.get("last_sync_at"),a.get("sync_cursor"),a.get("takeout_at"),a.get("last_check_at"),aid))
