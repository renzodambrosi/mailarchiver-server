"""Publish the tagged HEAD and its verified release files on Gitea and GitHub.

Run from the repository root with Python 3, requests and an authenticated gh.
origin must be an HTTPS Gitea URL, github the matching GitHub repository.
Without --publish or --verify this only checks the local release.
Pass --publish /path/to/notes.md to publish and --verify to check both hosts.
Do not place the Gitea token in a URL or file. Use the prompt or GITEA_TOKEN.
A failed upload can be resumed with identical files and notes. Published files
are never replaced. Each host has a separate transaction.
"""
import argparse
import getpass
import hashlib
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit

import requests


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def files_for(light, tag):
    folder = Path("build/bundles" if light else "dist") / tag
    sums = folder / "SHA256SUMS"
    files = {sums.name: sums}
    version = tag[1:]
    expected = {f"mailarchiver-server-{version}.tar.gz"}
    if light:
        expected = {f"MailArchiver-Light-{version}-linux-x86_64.tar.gz",
                    f"MailArchiver-Light-{version}-windows-x86_64.zip",
                    f"mailarchiver-light_{version}-1_amd64.deb",
                    f"mailarchiver-light-{version}-1.x86_64.rpm",
                    "libpst_0.6.76.orig.tar.gz"}
    for line in sums.read_text().splitlines():
        digest, name = line.split("  ", 1)
        require(name in expected and name not in files, f"Unexpected file: {name}")
        path = folder / name
        require(not path.is_symlink() and hashlib.sha256(path.read_bytes()).hexdigest() == digest,
                f"Checksum mismatch: {name}")
        files[name] = path
    require(set(files) == expected | {sums.name}, "Missing release files")
    signature=folder/"SHA256SUMS.asc"
    require(signature.is_file(),"Missing release signature")
    with __import__("tempfile").TemporaryDirectory() as tmp:
        subprocess.run(["gpg","--batch","--dearmor","--output",tmp+"/trusted.gpg","tools/release-key.asc"],check=True)
        subprocess.run(["gpgv","--keyring",tmp+"/trusted.gpg",str(signature),str(sums)],check=True)
    files[signature.name]=signature
    return files


def sync(session, base, tag, title, notes, files, github, publish):
    def call(method, path, **kwargs):
        response = session.request(method, base + path, timeout=180, **kwargs)
        response.raise_for_status()
        return response.json()

    # Release-by-tag endpoints may exclude drafts. Check all pages before creating.
    for page in range(1, 1000):
        batch = call("GET", "/releases", params={"page": page, "per_page" if github else "limit": 50})
        release = next((r for r in batch if r["tag_name"] == tag), None)
        if release or not batch:
            break
    if not release:
        require(publish, f"Missing release {tag}")
        release = call("POST", "/releases", json=dict(tag_name=tag, name=title, body=notes, draft=True))
    path = "/releases/" + str(release["id"])
    if publish:
        require(release["name"] == title and release["body"].replace("\r", "") == notes,
                "Existing release notes or title differ")
    existing = {a["name"]: a for a in release["assets"]}
    require(set(existing) <= set(files), "Unexpected remote files")
    for name, local in files.items():
        data = local.read_bytes()
        asset = existing.get(name)
        if not asset:
            require(publish and release["draft"], f"Missing asset: {name}")
            if github:
                url = release["upload_url"].split("{")[0]
                require(url.startswith("https://uploads.github.com/"), "Unexpected upload host")
                response = session.post(url, params={"name": name}, data=data, timeout=180,
                                        headers={"Content-Type": "application/octet-stream"})
                response.raise_for_status()
                asset = response.json()
            else:
                asset = call("POST", path + "/assets", files={"attachment": (name, data)},
                             params={"name": name})
        if github:
            require(asset["digest"] == "sha256:" + hashlib.sha256(data).hexdigest(), name)
        else:
            url = asset["browser_download_url"]
            require(urlsplit(url)[:2] == urlsplit(base)[:2], "Unexpected download host")
            response = session.get(url, timeout=180)
            response.raise_for_status()
            require(response.content == data, name)
    if release["draft"] and publish:
        release = call("PATCH", path, json={"draft": False})
    require(not release["draft"], "Release is still a draft")
    remote = call("GET", path)
    require(remote["tag_name"] == tag and not remote["draft"] and
            {a["name"]: a["size"] for a in remote["assets"]} ==
            {name: p.stat().st_size for name, p in files.items()}, "Remote inventory differs")
    print("Verified", "GitHub" if github else "Gitea", tag, len(files), "files")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--publish", type=Path, metavar="NOTES")
    mode.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    light = Path("VERSION").is_file()
    version = Path("VERSION" if light else "app/mailarchive/VERSION").read_text().strip()
    require(re.fullmatch(r"\d+\.\d+\.\d+", version), "Invalid version")
    tag = "v" + version
    project = "mailarchiver-" + ("light" if light else "server")
    title = "Mail Archiver " + ("Light " if light else "Server ") + version
    files = files_for(light, tag)
    print(tag, "local checksums OK")
    if not (args.verify or args.publish):
        return
    origin = git("remote", "get-url", "origin").removesuffix(".git")
    host, owner, name = origin.rsplit("/", 2)
    require(host.startswith("https://") and not urlsplit(origin).username and name == project,
            "Check origin")
    gh_repo = "renzodambrosi/" + project
    require(git("remote", "get-url", "github").removesuffix(".git") == "https://github.com/" + gh_repo,
            "Check github remote")
    require(not urlsplit(host).query and not urlsplit(host).fragment and
            urlsplit(host).hostname not in ("github.com", "api.github.com"), "Invalid Gitea host")
    gh = requests.Session()
    token = subprocess.check_output(["gh", "auth", "token", "--hostname", "github.com"], text=True).strip()
    gh.headers["Authorization"] = "Bearer " + token
    gitea = requests.Session()
    print("Gitea:", origin, flush=True)
    secret = os.environ.get("GITEA_TOKEN") or getpass.getpass("Gitea token: ")
    gitea.headers["Authorization"] = "token " + secret
    notes = ""
    if args.publish:
        notes = args.publish.read_text(encoding="utf-8").replace("\r", "")
        require(notes.strip() and git("branch", "--show-current") == "main" and not git("status", "--porcelain"),
                "Need nonempty notes and clean main")
        require(git("rev-parse", tag + "^{commit}") == git("rev-parse", "HEAD"), "Tag must point at HEAD")
        for remote in ("origin", "github"):
            require(git("remote", "get-url", "--push", "--all", remote) == git("remote", "get-url", remote),
                    "Unexpected push URL")
            env = dict(os.environ)
            env.pop("GITEA_TOKEN", None)
            if remote == "origin":
                env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http."+host+"/.extraHeader",
                           GIT_CONFIG_VALUE_0="Authorization: token " + secret)
            subprocess.run(["git", "push", "--atomic", remote, "main", tag], check=True, env=env)
    sync(gitea, host+"/api/v1/repos/"+owner+"/"+name, tag, title, notes, files, False, bool(args.publish))
    sync(gh, "https://api.github.com/repos/"+gh_repo, tag, title, notes, files, True, bool(args.publish))


if __name__ == "__main__":
    main()
