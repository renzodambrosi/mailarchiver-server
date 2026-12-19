"""Install encrypted PKCS#12 attachments from a Server SQLite export into offline Light."""
import argparse
import base64
from pathlib import Path
import sqlite3
import tempfile
from contextlib import closing

from nacl.secret import SecretBox


def install(database,keyfile):
    box=SecretBox(keyfile.read_bytes())
    created=[]
    try:
        with closing(sqlite3.connect(database.resolve().as_uri()+"?mode=rw",uri=True)) as db,db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name='accounts'").fetchone():
                raise ValueError("Unexpected account triggers")
            rows=db.execute("""SELECT id,certificate_enc FROM accounts
                WHERE auth_type='external' AND certificate_enc IS NOT NULL AND COALESCE(cert_path,'')=''""").fetchall()
            for aid,value in rows:
                if not value.startswith('sb1:'):
                    raise ValueError("Unexpected certificate encoding")
                data=base64.b64decode(box.decrypt(base64.b64decode(value[4:],validate=True)),validate=True)
                if not data:
                    raise ValueError("Empty certificate")
                with tempfile.NamedTemporaryFile(dir=database.resolve().parent,prefix='client-',suffix='.p12',delete=False) as out:
                    created.append(Path(out.name))
                    out.write(data)
                db.execute("UPDATE accounts SET cert_path=?,enabled=0 WHERE id=?",(out.name,aid))
        return len(created)
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("database",type=Path)
    cli.add_argument("keyfile",type=Path)
    args=cli.parse_args()
    print("PKCS#12:",install(args.database,args.keyfile))
