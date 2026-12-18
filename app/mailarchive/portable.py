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
