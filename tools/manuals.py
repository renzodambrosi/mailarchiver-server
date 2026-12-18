"""Generate both RTF guides from the Markdown manuals, using the Python standard library."""
from pathlib import Path
import re

def escape(text):
    return "".join("\\"+c if c in "\\{}" else c if ord(c)<128 else
                   "\\u%d?"%(ord(c) if ord(c)<32768 else ord(c)-65536) for c in text)

for source,dest in [("README.md","Manuale.it.rtf"),("README.en.md","Manual.en.rtf")]:
    lines=[r"{\rtf1\ansi\uc1\deff0{\fonttbl{\f0 Arial;}{\f1 Courier New;}}\margl1200\margr1200"]
    code=False
    for line in Path(source).read_text().splitlines():
        if line.startswith(chr(96)*3):
            code=not code
            continue
        if not line.strip() or line.startswith("["):
            continue
        title=line.startswith("#")
        text=re.sub(r"\[(.*?)\]\((.*?)\)",r"\1 (\2)",line.lstrip("# ").replace("**","").replace(chr(96),""))
        style=(r"\keepn\sb200\b\cf0\fs"+("36" if line.startswith("# ") else "27")) if title else r"\f1\fs18" if code else r"\fs22"
        lines.append(r"{\pard\sa100"+style+" "+escape(text)+r"\par}")
    Path(dest).write_text("\n".join(lines)+"}",encoding="ascii")
