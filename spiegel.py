#!/usr/bin/env python3
"""Spiegel der Gesetzestexte, die Haben beobachtet (Speicherstadt/haben, Workflow "Jahreswerte pruefen").

gesetze-im-internet.de laesst die GitHub-Runner (Azure) nicht durch (Speicherstadt/haben#2329, #2338), von hier aus
antwortet die Seite. Ein Lauf
  1. liest die URLs der Normen aus scripts/jahreswerte/normen.json auf main von Haben und nimmt die
     Sozialversicherungsrechengroessen-Verordnung des laufenden und des naechsten Jahres dazu (svbezgrv_<Jahr>/),
  2. ruft jede Seite ohne Weiterleitung ab (wie Haben, abruf.ts) und legt die Bytes unveraendert unter
     <host>/<pfad> ab ("/" am Ende wird zu index.html),
  3. schreibt stand.json (Zeitpunkt, je URL Status, Content-Type, Datei oder Fehler) und
  4. committet alles in einem Commit auf main des Spiegel-Repos, ueber die Git-Data-API von GitHub (kein git im
     Image noetig). Unveraenderte Dateien bleiben unangetastet, stand.json aendert sich jeden Lauf.

Eine Seite, die nicht antwortet, behaelt ihre letzte Datei und steht mit "fehler" in stand.json; Haben wertet sie
dann als nicht erreichbar. Antwortet keine einzige Seite, committet der Lauf nichts und endet mit Fehler: Haben
merkt das am Alter von stand.json.

  python3 spiegel.py                   abrufen und pushen (GITHUB_TOKEN, SPIEGEL_REPO)
  python3 spiegel.py --nach <ordner>   abrufen und nur in den Ordner schreiben, ohne Push

Massgebliche Fassung: https://github.com/Speicherstadt/haben-normen/blob/main/spiegel.py. Eine bytegleiche Kopie
laeuft als CronJob im Kubernetes-Cluster von Thomas Baumeister (dort flux/haben-normen/spiegel.py, nicht oeffentlich).
Aenderungen zuerst im Spiegel-Repo, danach die Kopie per PR nachziehen; der Job laedt das Skript nie aus dem Repo.
Wer den Spiegel anderswo betreiben will: ein Rechner, den gesetze-im-internet.de durchlaesst, Python 3, ein eigener
Token und ein taeglicher Aufruf.

Nur Standardbibliothek. Umgebung:
  GITHUB_TOKEN   Fine-grained Token mit Contents: Read and write nur auf SPIEGEL_REPO
  SPIEGEL_REPO   z. B. Speicherstadt/haben-normen
  NORMEN_URL     Quelle der Normenliste (Vorgabe: normen.json auf main von Speicherstadt/haben)
"""

import base64
import concurrent.futures
import datetime
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

NORMEN_URL = os.environ.get(
    "NORMEN_URL", "https://raw.githubusercontent.com/Speicherstadt/haben/main/scripts/jahreswerte/normen.json"
)
HOST = "www.gesetze-im-internet.de"
USER_AGENT = "haben-normen-spiegel/1"
PARALLEL = 4
ZEITLIMIT_S = 30
PAUSE_VOR_WIEDERHOLUNG_S = 2
STAND = "stand.json"


class _OhneWeiterleitung(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_oeffner = urllib.request.build_opener(_OhneWeiterleitung)


def datei_fuer(url):
    """Pfad im Spiegel: <host>/<pfad>, "/" am Ende wird zu index.html"""
    teile = urllib.parse.urlsplit(url)
    pfad = teile.path.lstrip("/")
    if pfad == "" or pfad.endswith("/"):
        pfad += "index.html"
    return f"{teile.hostname}/{pfad}"


def sv_urls(jahr):
    return [f"https://{HOST}/svbezgrv_{j}/" for j in (jahr, jahr + 1)]


def urls_aus(normen_json, jahr):
    """URLs der Normen (nur gesetze-im-internet.de) und der SV-Verordnungen, ohne Doppelte, in fester Reihenfolge"""
    urls = [n["url"] for n in json.loads(normen_json)["normen"] if urllib.parse.urlsplit(n["url"]).hostname == HOST]
    return list(dict.fromkeys(urls + sv_urls(jahr)))


def _einmal(url):
    anfrage = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with _oeffner.open(anfrage, timeout=ZEITLIMIT_S) as antwort:
            return antwort.status, antwort.headers.get("Content-Type", ""), antwort.headers.get("Location"), antwort.read()
    except urllib.error.HTTPError as e:
        # 3xx (ohne Weiterleitung), 404, 5xx: eine Antwort, kein Ausfall
        return e.code, e.headers.get("Content-Type", ""), e.headers.get("Location"), e.read()


def abrufen(url):
    """Ergebnis fuer stand.json plus Inhalt; bei Netzwerkfehler oder 5xx einmal nach einer Pause wiederholt"""
    for versuch in (1, 2):
        try:
            status, typ, ort, inhalt = _einmal(url)
            if status < 500 or versuch == 2:
                eintrag = {"status": status, "content_type": typ}
                if ort:
                    eintrag["location"] = ort
                return eintrag, inhalt
        except Exception as e:  # Zeitueberschreitung, Verbindung abgelehnt, DNS
            if versuch == 2:
                return {"fehler": f"{type(e).__name__}: {e}"}, None
        time.sleep(PAUSE_VOR_WIEDERHOLUNG_S)
    raise AssertionError("unerreichbar")


def spiegeln(urls, holen=abrufen):
    """{datei: bytes} der Seiten mit 200 und den Stand je URL"""
    dateien, seiten = {}, {}
    with concurrent.futures.ThreadPoolExecutor(PARALLEL) as pool:
        for url, (eintrag, inhalt) in zip(urls, pool.map(holen, urls)):
            if eintrag.get("status") == 200:
                eintrag["datei"] = datei_fuer(url)
                eintrag["sha256"] = hashlib.sha256(inhalt).hexdigest()
                dateien[eintrag["datei"]] = inhalt
            seiten[url] = eintrag
    return dateien, seiten


def stand_json(seiten, jetzt):
    stand = {"version": 1, "abgerufen": jetzt.strftime("%Y-%m-%dT%H:%M:%SZ"), "quelle": NORMEN_URL, "seiten": seiten}
    return (json.dumps(stand, ensure_ascii=False, indent=2) + "\n").encode()


def zu_loeschen(vorhanden, urls, seiten):
    """Dateien unter dem Host, die keine URL mehr haben oder deren URL jetzt kein 200 liefert; Fehler behalten ihre"""
    behalten = {datei_fuer(u) for u in urls if "fehler" in seiten[u] or seiten[u].get("status") == 200}
    return sorted(p for p in vorhanden if p.startswith(HOST + "/") and p not in behalten)


def commit_text(seiten, geaendert, geloescht, jetzt):
    namen = {datei_fuer(u): u for u in seiten}
    fehler = [u for u, e in seiten.items() if "fehler" in e]
    kopf = f"Abruf {jetzt:%Y-%m-%d}: " + (
        f"{len(geaendert)} Seite(n) geaendert" if geaendert else "unveraendert"
    ) + (f", {len(geloescht)} entfernt" if geloescht else "") + (f", {len(fehler)} nicht erreichbar" if fehler else "")
    zeilen = [kopf, ""]
    zeilen += [f"geaendert: {namen.get(p, p)}" for p in geaendert]
    zeilen += [f"entfernt: {p}" for p in geloescht]
    zeilen += [f"nicht erreichbar: {u} ({seiten[u]['fehler']})" for u in fehler]
    return "\n".join(zeilen).rstrip() + "\n"


def git_blob_sha(inhalt):
    return hashlib.sha1(b"blob %d\0" % len(inhalt) + inhalt).hexdigest()


def _github(token):
    def api(methode, pfad, daten=None):
        anfrage = urllib.request.Request(
            f"https://api.github.com/repos/{pfad}",
            method=methode,
            data=None if daten is None else json.dumps(daten).encode(),
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": USER_AGENT,
            },
        )
        with urllib.request.urlopen(anfrage, timeout=ZEITLIMIT_S) as antwort:
            return json.load(antwort)

    return api


def pushen(api, repo, dateien, seiten, urls, jetzt):
    """Ein Commit auf main mit allen geaenderten Dateien und stand.json; gibt die Commit-Nachricht zurueck"""
    kopf = api("GET", f"{repo}/git/ref/heads/main")["object"]["sha"]
    baum = api("GET", f"{repo}/git/commits/{kopf}")["tree"]["sha"]
    vorhanden = {e["path"]: e["sha"] for e in api("GET", f"{repo}/git/trees/{baum}?recursive=1")["tree"] if e["type"] == "blob"}
    geaendert = sorted(p for p, inhalt in dateien.items() if vorhanden.get(p) != git_blob_sha(inhalt))
    geloescht = zu_loeschen(vorhanden, urls, seiten)
    neu = {p: dateien[p] for p in geaendert}
    neu[STAND] = stand_json(seiten, jetzt)
    eintraege = [
        {
            "path": p,
            "mode": "100644",
            "type": "blob",
            "sha": api("POST", f"{repo}/git/blobs", {"content": base64.b64encode(inhalt).decode(), "encoding": "base64"})["sha"],
        }
        for p, inhalt in neu.items()
    ] + [{"path": p, "mode": "100644", "type": "blob", "sha": None} for p in geloescht]
    neuer_baum = api("POST", f"{repo}/git/trees", {"base_tree": baum, "tree": eintraege})["sha"]
    nachricht = commit_text(seiten, geaendert, geloescht, jetzt)
    commit = api("POST", f"{repo}/git/commits", {"message": nachricht, "tree": neuer_baum, "parents": [kopf]})["sha"]
    # ohne force: ist main inzwischen weiter, scheitert der Lauf, statt fremde Commits zu ueberschreiben
    api("PATCH", f"{repo}/git/refs/heads/main", {"sha": commit, "force": False})
    return nachricht


def schreiben(ordner, dateien, seiten, jetzt):
    for pfad, inhalt in {**dateien, STAND: stand_json(seiten, jetzt)}.items():
        ziel = os.path.join(ordner, pfad)
        os.makedirs(os.path.dirname(ziel), exist_ok=True)
        with open(ziel, "wb") as f:
            f.write(inhalt)


def main(argv):
    nach = argv[argv.index("--nach") + 1] if "--nach" in argv else None
    jetzt = datetime.datetime.now(datetime.timezone.utc)
    with urllib.request.urlopen(urllib.request.Request(NORMEN_URL, headers={"User-Agent": USER_AGENT}), timeout=ZEITLIMIT_S) as r:
        urls = urls_aus(r.read(), jetzt.year)
    dateien, seiten = spiegeln(urls)
    fehler = [u for u, e in seiten.items() if "fehler" in e]
    for u in fehler:
        print(f"nicht erreichbar: {u} ({seiten[u]['fehler']})", file=sys.stderr)
    print(f"{len(urls)} Seiten, {len(dateien)} mit 200, {len(fehler)} nicht erreichbar")
    if len(fehler) == len(urls):
        print("keine Seite erreichbar, nichts geschrieben", file=sys.stderr)
        return 1
    if nach:
        schreiben(nach, dateien, seiten, jetzt)
        print(f"nach {nach} geschrieben")
        return 0
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("SPIEGEL_REPO")
    if not token or not repo:
        print("GITHUB_TOKEN und SPIEGEL_REPO fehlen; ohne Push: --nach <ordner>", file=sys.stderr)
        return 2
    print(pushen(_github(token), repo, dateien, seiten, urls, jetzt), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
