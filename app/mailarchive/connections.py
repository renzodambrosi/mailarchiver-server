"""IMAP configuration discovery without transmitting credentials."""
import base64
import os
import re
import ssl
import tempfile
from pathlib import Path
import dns.resolver
from . import discovery
from .diagnostics import tr
from fastapi import APIRouter, HTTPException
from scramp import ScramClient
from cryptography.hazmat.primitives.serialization import pkcs12,Encoding,PrivateFormat,NoEncryption

router=APIRouter()
PRESETS={
    "gmail.com":"imap.gmail.com","googlemail.com":"imap.gmail.com",
    "hotmail.com":"outlook.office365.com","live.com":"outlook.office365.com",
    "outlook.com":"outlook.office365.com","icloud.com":"imap.mail.me.com",
    "yahoo.com":"imap.mail.yahoo.com","yahoo.it":"imap.mail.yahoo.com",
}


@router.post("/api/accounts/discover")
def discover(data:dict):
    host=str(data.get("host") or "").strip().lower()
    try:
        domain=(host or str(data.get("domain") or "").lower().strip()).encode("idna").decode()
    except UnicodeError:
        domain=""
    if not discovery.HOST.fullmatch(domain) or len(domain)>253:
        raise HTTPException(400,"Indica un dominio valido")
    results=[]
    def add(host,port=993,security="tls",source="Provider",localpart=False,auth=None):
        if not any(r["host"]==host and r["port"]==port for r in results):
            results.append(dict(host=host,port=port,security=security,source=tr(source),localpart=localpart,
                                auth=["oauth2_ms"] if host=="outlook.office365.com" else auth or ["password"]))
    if host:
        discovery.imap_settings(domain,add)
        return results
    if domain in PRESETS:
        add(PRESETS[domain])
    elif not discovery.autoconfig(domain,add):
        for service,security in (("_imaps","tls"),("_imap","starttls")):
            try:
                records=dns.resolver.resolve(service+"._tcp."+domain+".","SRV",lifetime=3)
                for record in sorted(records,key=lambda item:item.priority):
                    host=str(record.target).rstrip(".")
                    if host and record.port:
                        add(host,record.port,security,"DNS SRV")
            except dns.exception.DNSException:
                continue
        if not results:
            try:
                for mx in dns.resolver.resolve(domain+".","MX",lifetime=3):
                    name=str(mx.exchange).lower().rstrip(".")
                    if name.endswith(".protection.outlook.com"):
                        add("outlook.office365.com",source="MX Microsoft")
                    elif name.endswith((".google.com",".googlemail.com")):
                        add("imap.gmail.com",source="MX Google")
            except dns.exception.DNSException:
                pass
    if not results:
        for name in ("imap.","mail."):
            discovery.imap_settings(name+domain,add)
            if results:
                break
    if not results:
        add("imap."+domain,source="Da verificare")
        add("imap."+domain,143,"starttls","Da verificare")
    return results


def validate(req):
    security=req.security or ("tls" if req.use_ssl else "starttls")
    if security not in ("tls","none","starttls") or req.auth_type not in ("password","scram","external","oauth2_ms"):
        raise HTTPException(400,"Modalità non valida")
    if security=="none" and (os.getenv("ALLOW_INSECURE_IMAP")!="true" or req.auth_type not in ("password","scram")):
        raise HTTPException(400,"Connessioni senza TLS disabilitate")
    if req.auth_type in ("external","oauth2_ms") and not req.tls_verify:
        raise HTTPException(400,"Verifica TLS obbligatoria")
    if req.auth_type=="oauth2_ms" and req.provider!="office365":
        raise HTTPException(400,"Seleziona Microsoft 365")
    req.use_ssl=security=="tls"
    if not req.port:
        req.port=993 if req.use_ssl else 143
    if not 1<=req.port<=65535:
        raise HTTPException(400,"Porta non valida")
    return security


def load_certificate(ctx,secret):
    if not secret.get("p12"):
        raise ValueError("Seleziona il certificato PKCS#12")
    key,cert,chain=pkcs12.load_key_and_certificates(base64.b64decode(secret["p12"],validate=True),
                                                   (secret.get("password") or "").encode() or None)
    if not key or not cert:
        raise ValueError("Certificato incompleto")
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/"client.pem"
        path.write_bytes(key.private_bytes(Encoding.PEM,PrivateFormat.PKCS8,NoEncryption())+
                         b"".join(c.public_bytes(Encoding.PEM) for c in [cert,*(chain or [])]))
        ctx.load_cert_chain(str(path))


def scram(server,user,password):
    client=ScramClient(["SCRAM-SHA-256"],user,password)
    stage=0
    def response(challenge):
        nonlocal stage
        stage+=1
        if stage==1:
            return client.get_client_first().encode()
        if stage==2:
            client.set_server_first(challenge.decode())
            return client.get_client_final().encode()
        if stage!=3:
            raise ValueError("Scambio SCRAM inatteso")
        client.set_server_final(challenge.decode())
        return b""
    server.authenticate("SCRAM-SHA-256",response)
    if stage!=3:
        raise ValueError("Conferma SCRAM assente")
