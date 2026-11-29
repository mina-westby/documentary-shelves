"""Build the public documentary shelves using public catalogue metadata."""
import concurrent.futures as cf
import datetime as dt
import json
import os
import re
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
SITE = ROOT / "site"
CACHE = Path(os.environ.get("DOC_METADATA_CACHE", ROOT / ".cache"))
CACHE.mkdir(exist_ok=True, parents=True)
TODAY = dt.datetime.now(ZoneInfo("Australia/Sydney")).date()
CINEMETA = "https://v3-cinemeta.strem.io"
VAULT = "https://2f680d7c8e22-doc-vault.baby-beamup.club"
MDB = "https://mdblist.com/lists/"
ROWS = {
    "month": "New This Month", "crime": "New True Crime",
    "cold-cases": "Cold Cases & Missing Persons",
    "courtroom": "Courtroom & Wrongful Convictions",
    "scams": "Scams & Fraud", "cults": "Cults & Coercion",
    "history": "History & Politics", "science": "Science & Nature",
    "culture": "Music & Culture", "sport": "Sport", "biography": "Biography",
    "tonight": "Watch Tonight",
}
TOPICS = {
    "history": ["History & War", "Society & Politics"],
    "science": ["Science & Space", "Nature & Wildlife"],
    "culture": ["Music", "Film & TV"], "sport": ["Sports"], "biography": ["Biography"],
}
SERIES_TAGS = {"Nature & Wildlife","History & War","Biography"}
SEEDS = {
    "cold-cases": ("s:tt6792200 s:tt8259114 s:tt35629774 s:tt33163756 s:tt43681696"),
    "courtroom": ("s:tt33004920 s:tt35663090 s:tt5189670 m:tt5333812 m:tt11905848 m:tt9050898"),
    "scams": ("m:tt30317302 m:tt23246772 s:tt7889220 s:tt12923630 m:tt14992922"),
    "cults": ("s:tt40826311 s:tt7768848 s:tt20560404 m:tt4257858 m:tt39049795 s:tt10222764"),
    "biography": "m:tt47597255", "launch": "m:tt47597255 s:tt33004920",
}
# Dates of the first distributor releases for these two launch selections.
KNOWN = {"tt33004920": ("2026-11-23","United States"), "tt47597255": ("2026-11-24","United States")}
RULES = {
    "cold-cases": r"cold case|unsolved|missing (?:woman|child|person|girl|boy|teen|mother)|disappear(?:ance|ed)|vanished",
    "courtroom": r"wrongful.{0,20} convict|wrongly convict|wrongfully imprison|death row|retrial|courtroom|exonerat|murder trial|miscarriage of justice",
    "scams": r"scamm?er|\bscam\b|fraud|ponzi|swindl|con artist|conman|con man|conning|pyramid scheme",
    "cults": r"\bcults?\b|cult leader|coercive control|sect leader",
}
def get(url):
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent":"DocumentaryShelves/1.0 (personal Stremio catalogue)", "Accept":"application/json"})
            with urllib.request.urlopen(req,timeout=12) as res: return json.load(res)
        except Exception:
            if attempt == 2: raise
            time.sleep(attempt + 1)

def write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, separators=(",",":")) + "\n")

def day(s):
    try: return dt.date.fromisoformat(str(s)[:10])
    except ValueError: return None

def details(key):
    typ, ident = key
    fp = CACHE / (typ+"-"+ident+".json")
    old = json.loads(fp.read_text()) if fp.exists() else None
    if old and time.time() - fp.stat().st_mtime < (3 if not old.get("date") else 21)*86400: return old
    try:
        m = get(f"{CINEMETA}/meta/{typ}/{ident}.json")["meta"]
        released = day(m.get("released"))
        if not released and typ == "series":
            dates = [d for v in m.get("videos",[]) if v.get("season")==1 and (d:=day(v.get("released")))]
            released = min(dates, default=None)
        country = m.get("country") or ""
        if ident in KNOWN: released, country = day(KNOWN[ident][0]), country or KNOWN[ident][1]
        data = {"id":ident,"type":typ,"name":m["name"],"poster":m.get("poster") or f"https://images.metahub.space/poster/medium/{ident}/img",
                "releaseInfo":str(m.get("releaseInfo") or ""), "date": str(released or ""), "country":country,
                "genres":m.get("genres") or [], "description":m.get("description") or ""}
        write(fp, data)
        return data
    except Exception:
        return old

def rank_countries(items):
    us, world, unknown = [], [], []
    for m in items:
        country = m["country"]
        bucket = us if re.search(r'United States|\bUSA\b',country,re.I) else world if country else unknown
        bucket.append(m)
    ranked = []
    while us or world or unknown:
        ranked.extend(us[:3]); del us[:3]
        ranked.extend(world[:2]); del world[:2]
        ranked.extend(unknown[:1]); del unknown[:1]
    return ranked

def by_date(items):
    groups = defaultdict(list)
    for m in items: groups[m["date"]].append(m)
    return [m for date in sorted(groups,reverse=True) for m in rank_countries(groups[date])]

def preview(m):
    return {k:m[k] for k in ("id","type","name","poster","releaseInfo")}

def premieres():
    # Only series debuts qualify. A new episode of an old show is not a premiere.
    shows = {}
    start = TODAY.replace(day=1)
    days = [start + dt.timedelta(days=i) for i in range((TODAY-start).days+1)]
    urls = [(str(d),f"https://api.tvmaze.com/{route}{d}") for d in days
            for route in ("schedule/web?date=", "schedule?country=US&date=")]
    errors = 0
    with cf.ThreadPoolExecutor(2) as pool:
        jobs = [(d,pool.submit(get,url)) for d,url in urls]
        for d,f in jobs:
            try: episodes = f.result()
            except Exception:
                errors += 1
                continue
            for ep in episodes:
                show = ep.get("show") or ep.get("_embedded",{}).get("show") or {}
                ident = (show.get("externals") or {}).get("imdb") or ""
                if show.get("type")=="Documentary" and show.get("premiered")==d and re.fullmatch(r"tt[0-9]+",ident):
                    country = ((show.get("network") or show.get("webChannel") or {}).get("country") or {}).get("name","")
                    shows[("series", ident)] = (d,country,show.get("genres") or [])
    if errors > len(urls)//3: raise RuntimeError("Premiere schedule incomplete")
    return shows

def main():
    sources = {}
    for typ,slug in [("movie","latest-documentary-movies"),("series","latest-documentary-tv-shows")]:
        sources["new-"+typ] = (MDB+"snoak/"+slug+"/json",typ,None)
    sources["crime-list"] = (MDB+"an-kah/best-true-crime-documentaries/json","movie",None)
    sources["crime-series"] = (VAULT+"/catalog/series/doc-vault-true-crime-series.json","series",None)
    for row, tags in TOPICS.items():
        for tag in tags:
            for typ, cat in [("movie","doc-vault-films"),("series","doc-vault-series")]:
                if typ=="series" and tag not in SERIES_TAGS: continue
                url = f"{VAULT}/catalog/{typ}/{cat}/genre="+urllib.parse.quote(tag,safe="")+".json"
                sources[row+tag+typ] = (url,typ,row)
    groups = defaultdict(list)
    with cf.ThreadPoolExecutor(4) as pool:
        jobs = {name:pool.submit(get,url) for name,(url,_,_) in sources.items()}
        for name,future in jobs.items():
            _,typ,row = sources[name]
            try: data = future.result()
            except Exception as err: raise RuntimeError(f"Required source unavailable: {name}") from err
            items = data.get("metas",[]) if isinstance(data,dict) else data
            if not items: raise RuntimeError(f"Empty source: {name}")
            for item in items[:(90 if name.startswith("new") else 55 if row else 70)]:
                ident = item.get("imdb_id") or item.get("id")
                if re.fullmatch(r'tt\d+',str(ident)):
                    groups[row or ("new" if name.startswith("new") else "known-crime")].append((typ,ident))
    schedule = premieres()
    groups["new"].extend(schedule)
    for row, ids in SEEDS.items():
        groups[row] = [(("series" if t=="s" else "movie"),i) for t,i in (s.split(":") for s in ids.split())] + groups[row]
    keys = list(dict.fromkeys(k for seq in groups.values() for k in seq))
    with cf.ThreadPoolExecutor(6) as pool: records = dict(zip(keys,pool.map(details,keys)))
    if sum(bool(v) for v in records.values()) < .82 * len(keys):
        raise RuntimeError("Metadata coverage too low for publication")
    for key,(date,country,genres) in schedule.items():
        m = records.get(key)
        if m:
            m["date"] = min(m["date"],date) if m["date"] else date
            m["country"] = m["country"] or country
            m["genres"] = list(dict.fromkeys(m["genres"] + ["Documentary"] + genres))
    def select(keys):
        return [m for k in dict.fromkeys(keys) if (m:=records.get(k)) and
                ("Documentary" in m["genres"] or m["id"] in KNOWN) and
                (not m["date"] or m["date"]<=TODAY.isoformat())]
    all_doc = select(keys)
    recents = select(groups["launch"] + groups["new"] + groups["known-crime"])
    crime_ids = set(groups["known-crime"])
    def is_crime(m):
        return ("Crime" in m["genres"] or (m["type"],m["id"]) in crime_ids or
                re.search(r'murder|serial killer|homicide|true crime|fraudster',m["name"],re.I))
    crime_pool = [m for m in all_doc if is_crime(m)]
    result = {"month":by_date([m for m in recents if m["date"].startswith(TODAY.strftime("%Y-%m"))]),
              "crime":by_date([m for m in crime_pool if m["date"] >= str(TODAY-dt.timedelta(days=180))])}
    for row, pattern in RULES.items():
        matched = [(m["type"],m["id"]) for m in crime_pool if re.search(pattern,m["name"]+" "+m["description"],re.I)]
        result[row] = rank_countries(select(groups[row]+matched))
    for row in TOPICS: result[row] = rank_countries(select(groups[row]))
    if TODAY <= dt.date(2026,12,6):
        result["tonight"] = select(groups["launch"])
    else:
        picks = []
        for typ in ("movie","series"):
            candidates = [m for m in by_date(recents) if m["type"]==typ and m["date"] and m["date"]>=str(TODAY-dt.timedelta(days=180))]
            if not candidates: candidates = [m for m in rank_countries(all_doc) if m["type"]==typ]
            if candidates: picks.append(candidates[(TODAY.toordinal()//7)%min(len(candidates),6)])
        result["tonight"] = picks
    if {m["type"] for m in result["tonight"]} != {"movie","series"}: raise RuntimeError("Watch Tonight needs both formats")
    for row, items in result.items():
        if row!="month" and not items: raise RuntimeError("Missing shelf "+row)
        write(SITE/"catalog"/"all"/(row+".json"),{"metas":[preview(m) for m in items[:70]]})
        print(ROWS[row],len(items),([m["name"] for m in items[:2]]))
    manifest = {"id":"community.documentary.shelves.discovery","version":"1.0.0","name":"Documentary Shelves",
                "description":"New documentary films and series, true crime by theme, worldwide subject collections and two picks for tonight.",
                "resources":["catalog"],"types":["all"],"catalogs":[{"id":k,"type":"all","name":v} for k,v in ROWS.items()]}
    write(SITE/"manifest.json", manifest)
if __name__ == "__main__": main()
