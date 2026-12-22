"""Opt-in updater. Use --apply only on a host you administer."""
import argparse, hashlib, json, os, platform, re, shutil, subprocess
import tarfile, tempfile, urllib.request, zipfile
from pathlib import Path

tools=Path(__file__).resolve().parent
root=tools.parent if tools.name=="tools" else tools
server=(root/"app/mailarchive/VERSION").exists()
project="mailarchiver-server" if server else "mailarchiver-light"
key=tools/"release-key.asc"
fingerprint="D4FEFC84A0C6428B9466CBE3C4ACBDC0E3675DF2"


def version(value):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",value):
        raise ValueError("Invalid version")
    return tuple(map(int,value.split(".")))


def verify(folder,artifact):
    manifest=folder/"SHA256SUMS"
    check=subprocess.check_output(["gpg","--batch","--no-options","--homedir",str(folder),
        "--no-auto-key-retrieve","--status-fd=1","--verify",str(manifest)+".asc",str(manifest)])
    if b"[GNUPG:] VALIDSIG "+fingerprint.encode()+b" " not in check:
        raise ValueError("Untrusted signer")
    digest=hashlib.sha256(artifact.read_bytes()).hexdigest()
    if digest+"  "+artifact.name not in manifest.read_text().splitlines():
        raise ValueError("Checksum mismatch")


def install(folder,artifact,v):
    if server:
        # Keep the existing project directory for .env, storage and certificates.
        with tarfile.open(artifact) as src:
            src.extractall(folder,filter="data")
        new=folder/(project+"-"+v)
        compose=(new/"docker-compose.yml").read_text()
        if "build: ./app" not in compose:
            raise ValueError("Layout changed, manual upgrade required")
        override=folder/"candidate.yml"
        override.write_text(compose.replace("build: ./app","build: "+json.dumps(str(new/"app"))))
        subprocess.run(["docker","compose","--project-directory",str(root),"-f",str(override),
                        "up","-d","--build","--wait"],cwd=root,check=True)
        for name in ("app","docker-compose.yml"):
            dest=root/name
            old=root/(name+".previous-"+v)
            dest.rename(old)
            try:
                (new/name).rename(dest)
            except Exception:
                old.rename(dest)
                raise
    else:
        binary="MailArchiver.exe" if os.name=="nt" else "MailArchiver"
        target=root/binary
        if not target.is_file() or target.is_symlink():
            raise ValueError("Use a portable installation or apt/dnf")
        name="MailArchiver/"+binary
        out=folder/binary
        if os.name=="nt":
            with zipfile.ZipFile(artifact) as z:
                out.write_bytes(z.read(name))
        else:
            with tarfile.open(artifact) as src:
                out.write_bytes(src.extractfile(name).read())
            out.chmod(0o755)
        shutil.copy2(target,root/(binary+".previous"))
        out.replace(target)
        (root/"VERSION").write_text(v+"\n")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply",action="store_true")
    parser.add_argument("--requested",type=Path,help="Apply only the release approved in the dashboard (request file)")
    args=parser.parse_args()
    request=args.requested
    if request:
        if not request.exists():
            return
        if request.name!="update.request" or request.is_symlink() or request.stat().st_size>64:
            raise ValueError("Invalid request file")
        requested=request.read_text().strip()
        version(requested)
        args.apply=True
    current=(root/("app/mailarchive/VERSION" if server else "VERSION")).read_text().strip()
    url="https://api.github.com/repos/renzodambrosi/"+project+"/releases/latest"
    with urllib.request.urlopen(url,timeout=30) as r:
        tag=json.load(r)["tag_name"]
    v=tag.removeprefix("v")
    newer=version(v)>version(current)
    print(project,current,"latest",v)
    if request and requested!=v:
        raise ValueError("Latest version changed. Confirm again in dashboard.")
    if not newer or not args.apply:
        return
    if server:
        if not (root/".env").is_file() or any((root/(x+".previous-"+v)).exists() for x in ("app","docker-compose.yml")):
            raise ValueError("Check .env and previous versions")
        name=project+"-"+v+".tar.gz"
    else:
        if platform.machine().lower() not in ("x86_64","amd64") or platform.system() not in ("Windows","Linux"):
            raise ValueError("Unsupported platform")
        name=f"MailArchiver-Light-{v}-"+("windows-x86_64.zip" if os.name=="nt" else "linux-x86_64.tar.gz")
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        folder=Path(tmp)
        for f in ("SHA256SUMS","SHA256SUMS.asc",name):
            url=f"https://github.com/renzodambrosi/{project}/releases/download/v{v}/{f}"
            with urllib.request.urlopen(url,timeout=180) as r,(folder/f).open("xb") as out:
                shutil.copyfileobj(r,out)
        subprocess.run(["gpg","--batch","--no-options","--homedir",tmp,"--import",str(key)],check=True)
        verify(folder,folder/name)
        install(folder,folder/name,v)
        if request and request.read_text().strip()==v:
            request.unlink()


if __name__=="__main__":
    main()
