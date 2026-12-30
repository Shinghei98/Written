"""Transfer operator artifacts with temporary scoped S3 URLs. Never print URLs."""
import hashlib
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[2]/"out/private-sol-release"


def transfer(item):
    url = urlsplit(item["url"])
    path = ROOT / item["local"]
    key = item["key"]
    method = item["http_method"]
    host = item["bucket"] + ".s3.us-east-1.amazonaws.com"
    if not (url.scheme == "https" and url.netloc == host and url.path == "/"+key
            and re.fullmatch("written-private-sol-storage-vault-[a-z0-9]+",item["bucket"])
            and path.resolve().is_relative_to(ROOT) and not path.is_symlink()
            and method in {"GET","PUT"} and url.query):
        raise ValueError("Unexpected transfer scope")
    data = None
    if method=="PUT":
        data=path.read_bytes()
        if path.name=="credential.bin":
            ok=key=="setup/credential.bin" and len(data)==512
        elif path.name=="worker.zip":
            ok=key=="code/worker-"+hashlib.sha256(data).hexdigest()+".zip"
        elif path.name in ("input.json","state.json"):
            ok=key=="session/"+(path.parent/"prefix").read_text()+"/"+path.name
        else:
            ok=False
        if not ok:
            raise ValueError("Invalid upload binding")
    connection=HTTPSConnection(host, timeout=100)
    try:
        connection.request(method,url.path+"?"+url.query,body=data,
                           headers={"If-None-Match":"*"} if method=="PUT" else {})
        response=connection.getresponse()
        if response.status!=200:
            raise RuntimeError("S3 status "+str(response.status))
        if method=="GET":
            with path.open("xb") as handle:
                handle.write(response.read())
        else:
            if response.getheader("ETag","").strip('"')!=hashlib.md5(data,usedforsecurity=False).hexdigest():
                raise RuntimeError("Object transfer mismatch")
        print(method, path.name, path.stat().st_size, flush=True)
    finally:
        connection.close()


if __name__=="__main__":
    os.umask(0o077)
    file=ROOT/sys.argv[1]
    if file.stat().st_mode & 0o077 or not file.resolve().is_relative_to(ROOT):
        raise ValueError("Expected private file")
    for item in json.loads(file.read_bytes()):
        transfer(item)
