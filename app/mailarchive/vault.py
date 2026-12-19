"""Portable SQLite secret envelope v1. Metadata identity is authenticated with each secret."""
import base64
import json
import os
from nacl.secret import SecretBox
from nacl.pwhash import argon2id
from .util import decrypt

NAME="ma_vault_v1"


def box(password,salt):
    return SecretBox(argon2id.kdf(32,password.encode(),salt,opslimit=3,memlimit=67108864))


def pack(rows,password):
    items=[]
    for row in rows:
        a=dict(row)
        secret=decrypt(a.get("secret_enc")) or {}
        token=decrypt(a.get("oauth_enc"))
        items.append(dict(id=a["id"],username=a["username"],host=a["host"],port=a["port"],
            auth_type=a["auth_type"],use_ssl=bool(a["use_ssl"]),tls_verify=bool(a["tls_verify"]),
            starttls=not(a["plain_imap"] or a["use_ssl"]),password=secret.get("password") or "",
            p12=secret.get("p12") or "",oauth=json.dumps(token) if token else ""))
    salt=os.urandom(16)
    return base64.b64encode(salt+box(password,salt).encrypt(json.dumps(items).encode())).decode()


def unpack(data,password):
    try:
        raw=base64.b64decode(data,validate=True)
        items=json.loads(box(password,raw[:16]).decrypt(raw[16:]))
        return {i["id"]:i for i in items}
    except Exception:
        raise ValueError("Password non valida o credenziali danneggiate") from None


def match(a,secrets):
    item=secrets.get(a["id"])
    if item is None or any(a[k]!=item[k] for k in ("username","host","port","auth_type","use_ssl","starttls","tls_verify")):
        raise ValueError("Account modificato")
    return item
