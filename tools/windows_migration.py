"""Interactive conversion of a user-selected Light backup on the original Windows desktop."""
import base64
import os
from pathlib import Path
import sqlite3

from nacl.secret import SecretBox


def convert(source, dest, keyfile, unprotect):
    # The input must be an offline Light backup, not the live database.
    created=[]
    try:
        box=SecretBox(os.urandom(SecretBox.KEY_SIZE))
        uri=source.resolve().as_uri()+"?mode=ro&immutable=1"
        with sqlite3.connect(uri,uri=True) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            for table in ("accounts","email_locations","emails","parts","blobs","filters","account_folders"):
                if not db.execute("SELECT 1 FROM sqlite_schema WHERE name=? AND type='table' AND sql LIKE 'CREATE TABLE%'",(table,)).fetchone():
                    raise ValueError("Invalid Light backup")
            if db.execute("SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name='accounts'").fetchone():
                raise ValueError("Unexpected account triggers")
            rows=db.execute("SELECT id,secret_enc,oauth_enc FROM accounts WHERE secret_enc IS NOT NULL OR oauth_enc IS NOT NULL").fetchall()
            if not rows:
                raise ValueError("No account credentials in backup")
            def wrap(value):
                if not value:
                    return None
                plaintext=unprotect(base64.b64decode(value,validate=True))
                return "sb1:"+base64.b64encode(box.encrypt(plaintext)).decode("ascii")
            protected=[(wrap(password),wrap(oauth),aid) for aid,password,oauth in rows]
            dest.touch(exist_ok=False)
            created.append(dest)
            out=sqlite3.connect(dest)
            try:
                db.backup(out)
                out.execute("PRAGMA trusted_schema=OFF")
                with out:
                    out.executemany("UPDATE accounts SET secret_enc=?,oauth_enc=? WHERE id=?",protected)
            finally:
                out.close()
            with keyfile.open("xb") as f:
                created.append(keyfile)
                f.write(bytes(box))
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise


def main():
    import win32crypt
    from tkinter import Tk, filedialog, messagebox
    root=Tk()
    root.withdraw()
    title="Mail Archiver Light → Server"
    name=filedialog.askopenfilename(title=title,filetypes=[("Light SQLite","*.sqlite")])
    if not name or not messagebox.askyesno(title,
        "Convertire le credenziali del backup selezionato? Conserva la chiave separatamente.\n"
        "Convert credentials in this backup? Keep the key separately."):
        return
    folder=filedialog.askdirectory(title="SQLite - output")
    location=filedialog.askdirectory(title="Credentials.key - separate location")
    if not folder or not location or Path(folder).resolve()==Path(location).resolve():
        return
    def unlock(blob):
        description,data=win32crypt.CryptUnprotectData(blob,None,None,None,1)
        if description!="MailArchiver":
            raise ValueError("Not a MailArchiver credential")
        return data
    try:
        convert(Path(name),Path(folder)/"migration.sqlite",Path(location)/"credentials.key",unlock)
    except Exception:
        messagebox.showerror(title,"Conversione fallita. Controlla profilo Windows, backup e file preesistenti.\n"
                                  "Conversion failed. Check Windows profile, backup and existing output files.")
        return
    messagebox.showinfo(title,"OK · migration.sqlite + credentials.key")


if __name__=="__main__":
    main()
