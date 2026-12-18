"""Public mail-provider discovery. No credentials, cookies, redirects or private addresses."""
import http.client
import ipaddress
import re
import socket
import ssl
from lxml import etree

HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}")


def connect(host, port):
    if not HOST.fullmatch(host) or len(host)>253:
        raise ValueError("Invalid host")
    for family, kind, proto, _, addr in socket.getaddrinfo(host,port,type=socket.SOCK_STREAM):
        ip=ipaddress.ip_address(addr[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved or getattr(ip,'ipv4_mapped',None):
            continue
        sock=socket.socket(family,kind,proto)
        sock.settimeout(3)
        try:
            sock.connect(addr)
            if port!=143:
                return ssl.create_default_context().wrap_socket(sock,server_hostname=host)
            return sock
        except OSError:
            sock.close()
    raise OSError("Unreachable provider")


def read_config(host,path):
    with connect(host,443) as sock:
        sock.sendall(f"GET {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
        with http.client.HTTPResponse(sock) as response:
            response.begin()
            if response.status!=200:
                return None
            raw=response.read(262145)
            if len(raw)>262144:
                return None
            return etree.fromstring(raw,etree.XMLParser(resolve_entities=False,no_network=True,load_dtd=False))


def autoconfig(domain,add):
    for host,path,source in (
        ("autoconfig."+domain,"/mail/config-v1.1.xml","Autoconfig"),
        (domain,"/.well-known/autoconfig/mail/config-v1.1.xml","Autoconfig"),
        ("autoconfig.thunderbird.net","/v1.1/"+domain,"Thunderbird ISPDB")):
        try:
            root=read_config(host,path)
        except (OSError,ValueError,http.client.HTTPException,etree.XMLSyntaxError):
            continue
        if root is None:
            continue
        found=False
        for item in root.iterfind(".//incomingServer[@type='imap']"):
            target=item.findtext("hostname","").replace("%EMAILDOMAIN%",domain).lower().strip()
            security={"SSL":"tls","STARTTLS":"starttls"}.get(item.findtext("socketType","").upper())
            port=item.findtext("port","")
            if security and HOST.fullmatch(target) and port.isascii() and port.isdigit() and len(port)<=5 and 0<int(port)<65536:
                kinds={"scram-sha-256":"scram","client-ip-address":None,"external":"external",
                       "password-cleartext":"password","plain":"password","password":"password"}
                methods=list(dict.fromkeys(kinds[x] for x in
                    ((v.text or "").strip().lower() for v in item.findall("authentication"))
                    if kinds.get(x)))
                add(target,int(port),security,source,item.findtext("username")=="%EMAILLOCALPART%",methods)
                found=True
        if found:
            return True
    return False


def capabilities(sock,reply):
    sock.sendall(b"A2 CAPABILITY\r\n")
    methods=[]
    for _ in range(10):
        line=reply.readline(8192).upper().split()
        if not line or line[0]==b"A2":
            break
        if line[:2]!=[b"*",b"CAPABILITY"]:
            continue
        for key,name in ((b"AUTH=SCRAM-SHA-256","scram"),(b"AUTH=EXTERNAL","external")):
            if key in line:
                methods.append(name)
        if b"LOGINDISABLED" not in line or b"AUTH=PLAIN" in line:
            methods.append("password")
    return methods


def imap_settings(host,add):
    for port,security in ((993,"tls"),(143,"starttls")):
        try:
            with connect(host,port) as sock, sock.makefile('rb') as reply:
                hello=reply.readline(8192).upper()
                if not hello.startswith(b"* OK "):
                    continue
                if port==143:
                    sock.sendall(b"A1 STARTTLS\r\n")
                    if not reply.readline(8192).upper().startswith(b"A1 OK "):
                        continue
                    with ssl.create_default_context().wrap_socket(sock,server_hostname=host) as tls:
                        with tls.makefile("rb") as secured:
                            methods=capabilities(tls,secured)
                else:
                    methods=capabilities(sock,reply)
                add(host,port,security,"IMAP",auth=methods)
        except (ValueError,OSError):
            continue
