#!/usr/bin/env python3
"""Builds a static Nuvio/Stremio catalog addon: pick a minimum IMDb or
Rotten Tomatoes rating inside the app. Standard library only."""
import csv
import gzip
import io
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

# ---------- Settings you can change ----------
IMDB_STEPS = [6, 7, 8, 9]
RT_STEPS = [60, 70, 80, 90]
# catalog id -> (name shown in Nuvio, genre or tag, None for everything).
# Anime titles only ever go in the Anime list.
CATALOGS = {
    "all": ("All by rating", None),
    "comedy": ("Comedy by rating", "Comedy"),
    "horror": ("Horror by rating", "Horror"),
    "scifi": ("Sci-Fi by rating", "Sci-Fi"),
    "dystopian": ("Dystopian by rating", "Dystopian"),
    "family": ("Family by rating", "Family"),
    "anime": ("Anime by rating", "Anime"),
}
# Titles with fewer IMDb votes than this are left out.
MIN_VOTES = {"movie": 10000, "series": 5000}
MAX_PER_LIST = 20000  # high enough that older titles are not cut off
# Home screen row: titles from this year and last year with this IMDb rating or more.
NEW_NAME = "New and highly rated"
NEW_MIN_IMDB = 7.5
# Titles from these countries, or originally in these languages, are left out.
SKIP_COUNTRIES = {"in", "ind", "india", "bd", "bgd", "bangladesh", "np", "npl", "nepal"}
SKIP_LANGUAGES = {"hi", "ta", "te", "ml", "kn", "mr", "pa", "gu", "or", "as", "bh",
                  "bho", "hindi", "tamil", "telugu", "malayalam", "kannada",
                  "marathi", "punjabi", "gujarati",
                  "bn", "bengali", "ne", "nepali"}
# Titles MDBList has no country for are left out too, unless they have this many
# IMDb votes: nearly all of them are little-known regional films.
KEEP_UNKNOWN_VOTES = 25000
# MDBList keywords that put a title in the Dystopian list.
DYSTOPIAN_WORDS = {"dystopia", "dystopian", "dystopian future", "dystopic future",
                   "dystopian society", "dystopian world"}
# The tag is loose on titles that are not Sci-Fi, so those need one of these as well.
DYSTOPIAN_SUPPORT = {"totalitarianism", "totalitarian", "totalitarian regime",
                     "totalitarian government", "totalitarian society", "authoritarianism",
                     "authoritarian government", "government control", "government surveillance",
                     "surveillance", "mass surveillance", "surveillance state", "theocracy",
                     "near future", "futuristic", "future society", "dystopian future",
                     "dystopian society", "post apocalypse", "post apocalyptic",
                     "post apocalyptic future", "post apocalyptic world"}
# MDBList's Family label is ignored on titles with any of these genres.
NOT_FAMILY = {"Crime", "Thriller", "Romance", "Horror", "War"}
# Filmed stage shows are left out: by keyword, or by how the title starts.
STAGE_WORDS = {"filmed play", "filmed theater", "filmed theatre", "filmed musical",
               "filmed stage play", "filmed stage production", "filmed stage show",
               "filmed stage performance", "filmed opera", "filmed broadway show",
               "recorded stage performance", "stage recording"}
STAGE_TITLES = ("national theatre live", "nt live", "the metropolitan opera",
                "met opera", "royal opera house", "shakespeare's globe",
                "royal shakespeare company")
STAGE_PHRASES = (" in concert", "live on stage", "live on broadway",
                 "live from broadway", "at the royal albert hall")
# RPDB's shared free key (not a personal one). Posters show the ratings.
POSTER = ("https://api.ratingposterdb.com/t0-free-rpdb/imdb/"
          "poster-default/{id}.jpg?fallback=true")
# ---------------------------------------------

PAGE = 100
BATCH = 200
OUT = Path(os.environ.get("OUT_DIR", "site"))
IMDB_BASE = os.environ.get("IMDB_BASE", "https://datasets.imdbws.com")
MDB_BASE = os.environ.get("MDB_BASE", "https://api.mdblist.com")
MDB_KEY = os.environ.get("MDBLIST_KEY", "").strip()
PAUSE = float(os.environ.get("PAUSE", "1.1"))  # stays under MDBList's 5-minute limit
UA = "nuvio-ratings-addon/1.0"
KINDS = {"movie": "movie", "tvMovie": "movie",
         "tvSeries": "series", "tvMiniSeries": "series"}


def fetch(url, body=None):
    """GET/POST with retries. Never prints the URL, which may hold the key."""
    headers = {"User-Agent": UA}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, data=data, headers=headers)
            with urllib.request.urlopen(req, timeout=180) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if body is not None and e.code in (401, 403):
                sys.exit(f"Request refused (HTTP {e.code}). Check the MDBLIST_KEY secret.")
            err = f"HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            err = type(e).__name__
        if attempt < 3:
            time.sleep(PAUSE * 10 * (attempt + 1))
    sys.exit(f"Request failed after 4 tries ({err}). The previous lists stay online.")


def tsv(name):
    raw = fetch(f"{IMDB_BASE}/{name}")
    text = io.TextIOWrapper(gzip.GzipFile(fileobj=io.BytesIO(raw)), encoding="utf-8")
    return csv.DictReader(text, delimiter="\t", quoting=csv.QUOTE_NONE)


def load_titles():
    floor = min(MIN_VOTES.values())
    ratings = {}
    for r in tsv("title.ratings.tsv.gz"):
        votes = int(r["numVotes"])
        if votes >= floor:
            ratings[r["tconst"]] = (float(r["averageRating"]), votes)
    titles = []
    for r in tsv("title.basics.tsv.gz"):
        kind = KINDS.get(r["titleType"])
        if not kind or r["isAdult"] == "1" or r["tconst"] not in ratings:
            continue
        score, votes = ratings[r["tconst"]]
        if votes < MIN_VOTES[kind]:
            continue
        titles.append({
            "id": r["tconst"], "kind": kind, "name": r["primaryTitle"],
            "year": "" if r["startYear"] == "\\N" else r["startYear"],
            "genres": [] if r["genres"] == "\\N" else r["genres"].split(","),
            "imdb": score, "votes": votes, "rt": None, "tags": set(),
        })
    return titles


def ranked(titles, field):
    """Newest year first, then highest rated, then most IMDb votes."""
    return sorted(titles, key=lambda t: (-int(t["year"] or 0), -(t[field] or 0),
                                         -t["votes"], t["id"]))


def is_documentary(genres):
    """Documentaries, plus concert films (music with no story genre)."""
    names = {g.lower() for g in genres}
    return "documentary" in names or ("music" in names and names <= {"music", "biography"})


def codes(item, *keys):
    found = set()
    for key in keys:
        value = item.get(key)
        for v in value if isinstance(value, list) else [value]:
            if isinstance(v, dict):
                v = v.get("iso_3166_1") or v.get("code") or v.get("name")
            if v:
                found.add(str(v).strip().lower())
    return found


def is_skipped(item):
    return bool(codes(item, "country") & SKIP_COUNTRIES
                or codes(item, "language", "original_language") & SKIP_LANGUAGES)


def keywords(item):
    return {(k.get("name") if isinstance(k, dict) else str(k) or "").lower().replace("-", " ")
            for k in item.get("keywords") or []}


def tags_for(item, title, words):
    """Tags that decide which special lists a title goes in, or that drop it."""
    tags = set()
    japanese = (codes(item, "country") & {"jp", "jpn", "japan"}
                or codes(item, "language", "original_language") & {"ja", "japanese"})
    if "Anime" in title["genres"] or ("Animation" in title["genres"] and japanese):
        tags.add("Anime")
    if words & DYSTOPIAN_WORDS and ("Sci-Fi" in title["genres"] or words & DYSTOPIAN_SUPPORT):
        tags.add("Dystopian")
    name = title["name"].lower()
    if (words & STAGE_WORDS or name.startswith(STAGE_TITLES)
            or any(p in name for p in STAGE_PHRASES)):
        tags.add("Stage")
    return tags


def tag_new_anime(titles):
    """MDBList can lag on brand-new anime, so match animated titles it has no
    country for against the names of anime it does know (two words or more)."""
    def plain(name):
        return " " + re.sub(r"[^a-z0-9]+", " ", name.lower()).strip() + " "
    names = {plain(t["name"]) for t in titles if "Anime" in t["tags"]}
    names = {n for n in names if len(n.split()) >= 2}
    for t in titles:
        if (t.get("unknown") and "Animation" in t["genres"] and "Anime" not in t["tags"]
                and any(n in plain(t["name"]) for n in names)):
            t["tags"].add("Anime")
            print(f"New anime matched by name: {t['name']}")


def rt_score(item):
    for r in item.get("ratings") or []:
        if r.get("source") == "tomatoes":
            value = r.get("value")
            if value is None:
                value = r.get("score")
            return float(value) if value is not None and 0 <= value <= 100 else None
    return None


def extra_genres(item):
    """IMDb's file stops at three genres per title, so take the rest from MDBList."""
    found = set()
    for g in item.get("genres") or []:
        text = (g.get("title") or g.get("name") or "") if isinstance(g, dict) else str(g)
        text = text.lower().replace("-", " ")
        if "sci fi" in text or "science fiction" in text:
            found.add("Sci-Fi")
        if "comedy" in text:
            found.add("Comedy")
        if "horror" in text:
            found.add("Horror")
        if text in ("family", "kids", "children"):
            found.add("Family")
        if text == "anime":
            found.add("Anime")
        if "documentary" in text:
            found.add("Documentary")
    return found


def add_rt(titles):
    for kind, media in (("movie", "movie"), ("series", "show")):
        group = {t["id"]: t for t in titles if t["kind"] == kind}
        ids = list(group)
        found = widened = 0
        skipped, known = set(), set()
        with_words = 0
        for i in range(0, len(ids), BATCH):
            url = f"{MDB_BASE}/imdb/{media}/?apikey={MDB_KEY}"
            items = json.loads(fetch(url, {"ids": ids[i:i + BATCH],
                                           "append_to_response": ["keyword"]}))
            if not isinstance(items, list):
                sys.exit("MDBList sent an unexpected reply. The previous lists stay online.")
            for item in items:
                imdb_id = (item.get("imdb_id") or item.get("imdbid")
                           or (item.get("ids") or {}).get("imdb"))
                score = rt_score(item)
                if imdb_id in group and item.get("country"):
                    known.add(imdb_id)
                if imdb_id in group and is_skipped(item):
                    skipped.add(imdb_id)
                if imdb_id in group:
                    title = group[imdb_id]
                    extra = extra_genres(item)
                    # Only trust its Family label where IMDb's list may have been cut
                    # short, or the title is animated.
                    if (NOT_FAMILY & set(title["genres"])
                            or not (len(title["genres"]) >= 3 or "Animation" in title["genres"])):
                        extra.discard("Family")
                    new = sorted(extra - set(title["genres"]))
                    title["genres"] += new
                    widened += bool(new)
                    words = keywords(item)
                    with_words += bool(words)
                    title["tags"] = tags_for(item, title, words)
                if imdb_id in group and score is not None:
                    group[imdb_id]["rt"] = score
                    found += 1
            time.sleep(PAUSE)
        print(f"{kind}: {found} of {len(ids)} titles have a Rotten Tomatoes score, "
              f"{widened} gained a genre, {len(skipped)} left out by country or language")
        if ids and not with_words:
            sys.exit("No keywords came back. The previous lists stay online.")
        if ids and not skipped:
            sys.exit("No country information came back. The previous lists stay online.")
        if ids and len(known) < len(ids) / 2:
            sys.exit("Most titles came back without a country. The previous lists stay online.")
        unknown = {i for i in ids if i not in known | skipped
                   and group[i]["votes"] < KEEP_UNKNOWN_VOTES}
        print(f"{kind}: {len(unknown)} little-known titles without a country left out")
        for i in ids:
            group[i]["unknown"] = i not in known
        for t in titles:
            if t["id"] in skipped or t["id"] in unknown:
                t["skip"] = True
        if ids and not found:
            sys.exit("No Rotten Tomatoes scores came back. The previous lists stay online.")


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                    encoding="utf-8")


def write_list(kind, cat, option, titles):
    metas = [{
        "id": t["id"], "type": kind, "name": t["name"], "releaseInfo": t["year"],
        "poster": POSTER.format(id=t["id"]),
        "genres": t["genres"],
    } for t in titles[:MAX_PER_LIST]]
    base = OUT / "catalog" / kind
    # The apps ask for the next page at "titles received so far",
    # so the list ends with an empty page at exactly that number.
    starts = list(range(0, len(metas), PAGE)) + [len(metas)]
    for skip in dict.fromkeys(starts):
        args = ([f"genre={option}"] if option else []) + ([f"skip={skip}"] if skip else [])
        name = base / cat / ("&".join(args) + ".json") if args else base / f"{cat}.json"
        write(name, {"metas": metas[skip:skip + PAGE]})


def main():
    titles = load_titles()
    print(f"{len(titles)} titles loaded from IMDb")
    if not titles:
        sys.exit("IMDb returned no titles.")
    options = [(f"IMDb {s:g}+", "imdb", s) for s in reversed(IMDB_STEPS)]
    if MDB_KEY:
        add_rt(titles)
        tag_new_anime(titles)
        titles = [t for t in titles if not t.get("skip")]
        options += [(f"RT {s:g}+", "rt", s) for s in reversed(RT_STEPS)]
    else:
        print("::warning::MDBLIST_KEY is not set, so only IMDb choices were built.")

    stage = [t for t in titles if "Stage" in t["tags"]]
    print(f"{len(stage)} filmed stage shows left out: "
          + ", ".join(t["name"] for t in stage[:60]))
    titles = [t for t in titles if "Stage" not in t["tags"]]
    before = len(titles)
    titles = [t for t in titles if not is_documentary(t["genres"])]
    print(f"{before - len(titles)} documentaries and concert films left out")

    shutil.rmtree(OUT, ignore_errors=True)
    catalogs = []
    this_year = datetime.now(timezone.utc).year
    for kind in ("movie", "series"):
        fresh = [t for t in titles if t["kind"] == kind and "Anime" not in t["tags"]
                 and t["imdb"] >= NEW_MIN_IMDB
                 and int(t["year"] or 0) >= this_year - 1]
        write_list(kind, "new", None, ranked(fresh, "imdb"))
        print(f"{kind}: {len(fresh)} titles in the home row")
        catalogs.append({
            "type": kind, "id": "new", "name": NEW_NAME,
            "extra": [{"name": "skip", "isRequired": False}],
            "extraSupported": ["skip"], "pageSize": PAGE, "showInHome": True,
        })
        for cat, (name, genre) in CATALOGS.items():
            pool = [t for t in titles if t["kind"] == kind
                    and ("Anime" in t["tags"]) == (genre == "Anime")
                    and (genre in (None, "Anime") or genre in t["genres"]
                         or genre in t["tags"])]
            print(f"{kind}: {len(pool)} titles in {name}")
            write_list(kind, cat, None, ranked(pool, "imdb"))
            for label, field, minimum in options:
                write_list(kind, cat, label,
                           ranked([t for t in pool if t[field] is not None
                                   and t[field] >= minimum], field))
            names = [o[0] for o in options]
            catalogs.append({
                "type": kind, "id": cat, "name": name,
                "extra": [{"name": "genre", "options": names, "isRequired": False},
                          {"name": "skip", "isRequired": False}],
                "genres": names, "extraSupported": ["genre", "skip"],
                "pageSize": PAGE, "showInHome": False,
            })
    write(OUT / "manifest.json", {
        "id": "community.nuvio.ratings", "version": "1.5.1", "name": "Pick by Rating",
        "description": "Choose a minimum IMDb or Rotten Tomatoes rating in Discover.",
        "resources": ["catalog"], "types": ["movie", "series"],
        "idPrefixes": ["tt"], "catalogs": catalogs,
    })
    (OUT / ".nojekyll").touch()
    (OUT / "robots.txt").write_text("User-agent: *\nDisallow: /\n")
    (OUT / "index.html").write_text(
        "<!doctype html><meta charset=utf-8><meta name=robots content=noindex>"
        "<title>Pick by Rating</title><p>Add this address in Nuvio under Addons:</p>"
        "<p><code id=u></code></p><script>document.getElementById('u').textContent="
        "new URL('manifest.json',location.href).href</script>", encoding="utf-8")
    files = [p for p in OUT.rglob("*") if p.is_file()]
    print(f"{len(files)} files, {sum(p.stat().st_size for p in files) / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
