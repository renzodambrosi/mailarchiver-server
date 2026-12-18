"""Run from the root with a clean index after staging release sources."""
from pathlib import Path
import gzip, hashlib, re, subprocess, sys

version_file=Path("app/mailarchive/VERSION")
v=version_file.read_text().strip()
assert re.fullmatch(r"\d+\.\d+\.\d+",v)
if len(sys.argv)>1:
    i=["major","minor","patch"].index(sys.argv[1])
    n=list(map(int,v.split(".")))
    n[i]+=1
    n[i+1:]=[0]*(2-i)
    new=".".join(map(str,n))
    compose=Path("docker-compose.yml")
    old="mailarchiver-server:"+v
    assert old in compose.read_text()
    compose.write_text(compose.read_text().replace(old,"mailarchiver-server:"+new).replace("mailarchiver-renderer:"+v,"mailarchiver-renderer:"+new))
    version_file.write_text(new+"\n")
    print(new)
    sys.exit()

def git(*args):
    return subprocess.check_output(["git",*args])

if git("tag","-l","v"+v) or git("diff","--name-only"):
    sys.exit("Version already tagged or unstaged changes")
dest=Path("dist/v"+v)
dest.mkdir(parents=True,exist_ok=False)
name="mailarchiver-server-"+v
tree=git("write-tree").decode().strip()
data=git("archive","--prefix="+name+"/",tree,".",":(exclude)dist")
out=dest/(name+".tar.gz")
out.write_bytes(gzip.compress(data,mtime=0))
(dest/"SHA256SUMS").write_text(hashlib.sha256(out.read_bytes()).hexdigest()+"  "+out.name+"\n")
