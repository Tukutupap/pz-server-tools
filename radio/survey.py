"""Temporary: which kinds of actions do the logs hold? Prints action names and totals only, no player data."""
import io, os, re, sys
from collections import Counter
import paramiko
from logs import fetch
try:
    L = fetch({k: 0 for k in ("cmd", "ClientActionLog", "item", "map", "user")})
    c = Counter(m.group(1) for l in L["cmd"] if (m := re.search(r'\] \S+ "[^"]*" ([A-Za-z0-9_.]+) @', l)))
    print("CMD", len(c)); print(" ".join(f"{k}={n}" for k, n in c.most_common()))
    c = Counter(m.group(1) for l in L["ClientActionLog"] if (m := re.search(r"\] \[\w+\]\[(\w+)\]", l)))
    print("ACTIONS", dict(c))
    c = Counter(m.group(1) for l in L["item"] if (m := re.search(r'" (\w+) [-+]?\d', l)))
    print("ITEM", dict(c.most_common(40)))
    words = re.compile(r"alcohol|beer|whisk|wine|vodka|cigar|joint|weed|cannab|smok|drunk|stoned|drink|eat", re.I)
    for k in L:
        print("WORDS", k, len(L[k]), dict(Counter(w.lower() for l in L[k] for w in words.findall(re.sub(r'"[^"]*"', "", l)))))
    t = paramiko.Transport((os.environ["SFTP_HOST"], int(os.environ.get("SFTP_PORT") or 22)))
    t.connect(username=os.environ["SFTP_USER"], password=os.environ["SFTP_PASSWORD"])
    s = paramiko.SFTPClient.from_transport(t)
    b = io.BytesIO(); s.getfo("/server-data/Server/pzserver.ini", b); t.close()
    for l in b.getvalue().decode("utf-8", "replace").splitlines():
        if re.match(r"(ClientCommandFilter|ClientActionLogs|PerkLogs)=", l):
            print("INI", l)
except Exception as e:
    sys.exit(f"::error::{type(e).__name__}")
