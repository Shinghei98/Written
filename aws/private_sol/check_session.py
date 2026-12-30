"""Read-only check of an unopened pairing. Make no model request or source selection."""
import hashlib
from http.client import HTTPSConnection
import json
import re
import secrets
import sys
from pathlib import Path


def check(path):
    if path.is_symlink() or path.stat().st_mode&0o077:
        raise ValueError("Pairing file must be private")
    value=path.read_text().strip()
    if not re.fullmatch(r"[a-z0-9]{10}\.[A-Za-z0-9_-]{43}",value):
        raise ValueError("Invalid invitation")
    api,token=value.split(".")
    if hashlib.sha256(token.encode()).hexdigest()!=(path.parent/"prefix").read_text():
        raise ValueError("Wrong session")
    def get(token):
        conn=HTTPSConnection(api+".execute-api.us-east-1.amazonaws.com",timeout=25)
        try:
            data=json.dumps(dict(op="state",index=0,revision="",ticket="",answers=[]))
            conn.request("POST","/review",body=data,headers={
                "Authorization":"Bearer "+token,"Content-Type":"application/json"})
            response=conn.getresponse()
            return response.status,response.getheader("Cache-Control"),json.loads(response.read())
        finally:
            conn.close()
    if get(secrets.token_urlsafe(32))!=(403,"no-store",{}):
        raise ValueError("Unknown session was not refused")
    expected=json.loads((path.parent/"state.json").read_bytes())
    status,cache,r=get(token)
    if (status!=200 or cache!="no-store" or r!=dict(sources=expected["sources"],
            index=0,revision=expected["revision"],ticket="",status="available",deck=None)):
        raise ValueError("Pairing does not match unopened session")
    print("Unopened session verified, unauthorized token rejected. Stages",len(r["sources"]))


if __name__=="__main__":
    check(Path(sys.argv[1]))
