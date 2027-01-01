"""Temporary: what do the other log lines look like? Names, numbers and quoted text are masked before printing."""
import os, re, stat, sys
from collections import Counter
import paramiko
from logs import fetch
KEEP = {"ISLogSystem.writeLog","DailyChallengeSystem.reportChallengeProgress","NewMusic.submitIntent","NewMusic.moodInterval","SWMG.firemode","CompanionDogs.feed","TMRadio.Play","VorpallySauced.recordDiscovery","ETW.olympianRecordProgress","psr_powerbank.controlDeviceGroup","GWG_Explosives.throwOrdnance","NewMusic.reportCompletion"}
def mask(s):
    s = re.sub(r'"[^"]*"', '"S"', s); s = re.sub(r"\d+", "9", s)
    return s
try:
    L = fetch({k: 0 for k in ("cmd", "item", "map", "user", "admin", "PerkLog")})
    c = Counter()
    for l in L["cmd"]:
        m = re.search(r'\] \S+ "[^"]*" ([\w.]+) @ [-\d,]+(.*)', l)
        if m and m.group(1) in KEEP:
            c[m.group(1), bool(m.group(2).strip(" .")), len(m.group(2)) > 40] += 1
    print("TAIL", dict(c))
    # item types only, never where or who
    c = Counter(m for l in L["item"] for m in re.findall(r"\b([A-Z]\w+\.\w+)\b", l)); print("ITEMS", dict(c.most_common(60)))
    c = Counter(m for l in L["map"] for m in re.findall(r"\b(threw|destroyed|removed|added|placed|built|dismantled|picked up)\b", l)); print("MAP", dict(c))
    c = Counter(m.group(1) for l in L["PerkLog"] if (m := re.search(r"\]\[([A-Z][a-z]+(?: [A-Z][a-z]+)*)", l))); print("PERK", {k: n for k, n in c.items() if k in ("Died","Login","Level Changed","Created Player")})
    c = Counter(m.group(1) for l in L["PerkLog"] if (m := re.search(r"\]\[Level Changed\]\[(\w+)\]", l))); print("SKILLS", dict(c.most_common()))
    from logs import join_times
    names = [n.lower() for n in join_times(fetch({"connections": 0})["connections"])]
    def safe(n): return not any(p in n.lower() for p in names)
    u = Counter(); 
    for l in L["user"]:
        m = re.search(r"\b(died|killed|disconnected player|fully connected|attempting to join|removed connection)\b", l)
        if m: u[m.group(1)] += 1
    print("USERKINDS", dict(u)); d=[l for l in L["user"] if " died " in l]
    print("DIEDSHAPE", Counter(mask(re.sub(r"(?<=user ).*?(?= died)", "X", l))[:110] for l in d).most_common(4))
    print("DIED", len(d), "KILLCOUNT", sum("KillCount.died" in l for l in L["cmd"]), "PERK", sum("][Died]" in l for l in L["PerkLog"]))
    t = paramiko.Transport((os.environ["SFTP_HOST"], int(os.environ.get("SFTP_PORT") or 22)))
    t.connect(username=os.environ["SFTP_USER"], password=os.environ["SFTP_PASSWORD"])
    s = paramiko.SFTPClient.from_transport(t)
    def ls(p, d=0):
        for e in s.listdir_attr(p):
            n = re.sub(r"\d{5,}", "N", e.filename)
            if stat.S_ISDIR(e.st_mode or 0):
                if safe(n): print("DIR", n)
                if d: ls(p + "/" + e.filename, d - 1)
            elif re.fullmatch(r"[\w.-]+\.(txt|json|lua|ini|bin|db|log)", n) and safe(n) and re.search(r"stat|challeng|log|music|radio|event|dog|trait", n, re.I): print("  FILE", n, e.st_size)
    ls("/server-data/mod_storage", 1)
    kinds = Counter(re.sub(r"[\d_-]+", "", e.filename) for e in s.listdir_attr("/server-data/Logs")); print("LOGKINDS", dict(kinds))
except Exception as e:
    print(type(e).__name__); sys.exit(1)
finally:
    try: t.close()
    except Exception: pass
