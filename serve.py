"""Das Draftboard als kleines lokales Programm.

Startet einen Server auf 127.0.0.1, zeigt das Board im Browser und nimmt
Aenderungen direkt entgegen: Speichern schreibt in draftplan.json bzw.
games.json und baut sofort neu. Kein Herunterladen, kein Verschieben, kein
Terminalbefehl.

    python serve.py                # startet und oeffnet den Browser
    python serve.py --port 8765
    python serve.py --no-open      # ohne Browser
    pythonw serve.py --app         # eigenes Fenster, ohne Konsole; endet,
                                   # wenn das Fenster drei Minuten zu ist
    python serve.py --client-fixture tests/fixtures/client-solo.json

Bequemer: "Draftboard starten.cmd" doppelklicken, oder einmal
"python app_verknuepfung.py" - dann startet ein Symbol auf dem Desktop die App.

Erreichbar ist der Server nur von diesem Rechner. Die Datei zum Weitergeben
entsteht weiterhin unter out/ - die laeuft bei den Mitspielern ohne alles.
"""

import argparse
import collections
import contextlib
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import build
import client

ROOT = pathlib.Path(__file__).parent
# Nur diese beiden Dateien darf die Seite beschreiben.
WRITABLE = {"draftplan": ROOT / "draftplan.json", "games": ROOT / "games.json",
            # Reiter "Einschätzung": geprüfte Einträge der Heuristik.
            "heuristik": ROOT / "data" / "champion-heuristik.json"}
ROLES = {"TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY", "UNKNOWN"}
# Die Regionen, die op.gg in der URL kennt. Etwas anderes fuehrt beim Scrapen
# nur dazu, dass jeder Spieler als "nicht gefunden" gemeldet wird.
REGIONS = {"euw", "eune", "na", "kr", "jp", "oce", "br", "las", "lan",
           "ru", "tr", "sg", "ph", "tw", "vn", "th", "me"}
# auto_scrape.py holt Solo/Flex sonst nur fuer die laufende Season. Alle
# Rohdateien muessen aber denselben Umfang haben - sonst ueberschreibt ein
# Lauf die aelteren Seasons der anderen Dateien beim Zusammenfuehren.
QUEUE_SEASONS = "33,31,29"
MAX_BODY = 4 * 1024 * 1024
# App-Modus: ohne Anfrage so lange, dann ist das Fenster zu. Das Board fragt
# jede Sekunde (ui/live/client.js); ein minimiertes Fenster drosselt
# der Browser auf einmal pro Minute - daher drei Minuten Luft.
APP_RUHE = 180
EDGE = [pathlib.Path(os.environ.get(v, "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
CLIENT = client.Client()
letzte_anfrage = time.monotonic()
NL = chr(10)

def spiele_zahl():
    """Wie viele Partien gerade in games.json stehen - fuer das Vorher/Nachher
    nach einem Lauf, damit die Seite nicht raten muss."""
    pfad = ROOT / "games.json"
    if not pfad.exists():
        return 0
    try:
        return len(json.loads(pfad.read_text(encoding="utf-8")))
    except ValueError:
        return 0


def mannschaften_zahl():
    """Wie viele Mannschaften in teams.json stehen - fuer das Vorher/Nachher,
    wenn der Ligalauf neue uebernommen hat."""
    pfad = ROOT / "teams.json"
    if not pfad.exists():
        return 0
    try:
        return len(json.loads(pfad.read_text(encoding="utf-8")))
    except ValueError:
        return 0


def liga_status():
    """Kommen wir an neue Partien - und fehlen welche?

    Zwei Fragen, zwei Quellen: die oeffentliche Uebersicht sagt ohne Anmeldung,
    wie viele Partien die Liga fuehrt; der gesicherte Stand sagt, wie viele
    davon mit Picks und Bans hier liegen. Die Anmeldung selbst wird mit einem
    einzelnen Aufruf geprueft - abgelaufene Zugaenge fallen sonst erst auf,
    wenn Spiele fehlen."""
    import urllib.error
    import urllib.request

    import liga as ligamodul

    stand = {"erreichbar": False, "token": False, "tokenGueltig": None,
             "ligaPartien": None, "gesichert": 0, "geholtAm": None}

    cache = ROOT / "data" / "liga" / "partien-roh.json"
    if cache.exists():
        try:
            stand["gesichert"] = len(json.loads(cache.read_text(encoding="utf-8")))
        except ValueError:
            pass
    uebersicht = ROOT / "data" / "liga" / "gesamt.json"
    if uebersicht.exists():
        try:
            stand["geholtAm"] = json.loads(
                uebersicht.read_text(encoding="utf-8")).get("geholtAm")
        except ValueError:
            pass

    try:
        zahlen = ligamodul.hole("/").get("uebersicht") or {}
        stand["ligaPartien"] = zahlen.get("partien")
        stand["erreichbar"] = True
    except Exception:
        return stand

    kopf = ligamodul.zugang()
    stand["token"] = bool(kopf)
    # Der access_token lebt nur Minuten - erst erneuern, sonst meldet die
    # Anzeige einen abgelaufenen Zugang, der in Wahrheit noch traegt.
    kopf = ligamodul.erneuern(kopf)
    if not kopf:
        return stand
    try:
        anfrage = urllib.request.Request(
            ligamodul.API + ligamodul.SPIELE_PFAD + "?seite=1",
            headers={"User-Agent": "Draftboard/1.0", **kopf})
        with urllib.request.urlopen(anfrage, timeout=20):
            stand["tokenGueltig"] = True
    except urllib.error.HTTPError as fehler:
        stand["tokenGueltig"] = fehler.code not in (401, 403)
    except (urllib.error.URLError, OSError, ValueError):
        stand["tokenGueltig"] = None
    return stand


# Ausgabe des laufenden Scrapes, damit die Seite den Fortschritt zeigen kann.
scrape_lock = threading.Lock()
# Kindprozesse schreiben UTF-8 in die Pipe; Windows nahm sonst cp1252 und
# brach beim ersten "ı" im Spielernamen ab (09.11.2026).
KIND_ENV = {**os.environ, "PYTHONIOENCODING": "utf-8"}

scrape_state = {"running": False, "lines": collections.deque(maxlen=400), "done": None,
                "gesamt": None, "fertig": 0, "team": None, "zuletzt": None, "bauen": False}
# Zeilen der beiden Skripte, an denen der Fortschritt haengt.
TEAM_KOPF = re.compile(r"^(?:=== )?(.+?) \((\d+) Spieler\)(?: ===)?$")
VOLL_SPIELER = re.compile(r"^\[\d+/\d+\] (.+)$")


def zaehle_zeile(line, schnell):
    """Eine Ausgabezeile in den Fortschritt einrechnen (unter scrape_lock)."""
    if scrape_state["bauen"]:
        return
    # Danach kommt nur noch die Ausgabe von build.py - auch eingerueckt.
    if line.startswith(("Baue neu", "Fertig in")):
        scrape_state["bauen"] = True
        return
    kopf = TEAM_KOPF.match(line)
    if kopf:
        scrape_state["team"] = kopf.group(1)
        return
    voll = VOLL_SPIELER.match(line)
    # schnell_scrape schreibt je Spieler genau eine eingerueckte Zeile
    # (Treffer oder "! Fehler"), dazu je Team eine "->"-Zeile.
    if voll or (schnell and line.startswith("  ") and not line.startswith("  ->")):
        scrape_state["fertig"] += 1
        scrape_state["zuletzt"] = " ".join((voll.group(1) if voll else line).split())


def scrape_gesamt(teams, extra):
    """Wie viele Profile der Lauf holen wird - None, wenn das vorher offen ist."""
    nur = [extra[i + 1] for i, a in enumerate(extra) if a == "--only" and i + 1 < len(extra)]
    if nur:
        return len(nur)
    if "--fehlende" in extra:
        return None
    wahl = {t.lower() for t in teams}
    try:
        return sum(len(t.get("players") or []) for t in read_roster()
                   if not wahl or t["team"].lower() in wahl)
    except (OSError, ValueError, KeyError):
        return None


def draftgap_stand():
    """Patch und Datum der abgelegten DraftGap-Daten. Gelesen wird nur der
    Anfang jeder Datei - version und date stehen dort zuerst, und 30-days
    ganz zu laden kostete Sekunden."""
    stand = {}
    for name in ("current-patch", "30-days"):
        pfad = ROOT / "data" / "draftgap" / f"{name}.json"
        try:
            with open(pfad, encoding="utf-8") as f:
                kopf = f.read(400)
        except OSError:
            stand[name] = None
            continue
        v = re.search(r'"version"\s*:\s*"([^"]*)"', kopf)
        d = re.search(r'"date"\s*:\s*"([^"]{10})', kopf)
        stand[name] = {"version": v.group(1) if v else None,
                       "date": d.group(1) if d else None}
    return stand


def rebuild():
    """build.py aufrufen und seine Ausgabe einsammeln.

    pages=True schreibt zusaetzlich index.html im Hauptordner - die Datei, die
    GitHub Pages ausliefert. So kann der veroeffentlichte Stand nicht hinter dem
    lokalen zurueckbleiben; zum Hochladen fehlt dann nur noch der Push."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        build.build(embed=True, pages=True)
    return out.getvalue().splitlines()


def built_file():
    """Die zuletzt gebaute Weitergabe-Datei finden."""
    files = sorted((ROOT / "out").glob("*-Draftboard.html"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def write_data(path, text):
    """Datendatei schreiben. Enthaelt der Text schon Wagenruecklaeufe (etwa
    aus dem Browser oder einer vorher gelesenen Datei), setzt Python unter
    Windows im Textmodus noch einen davor - aus jedem Speichern wuerde CR CR LF.
    Deshalb erst alle CR entfernen; geschrieben wird dann genau ein CRLF je
    Zeile, wie in den uebrigen Dateien."""
    pathlib.Path(path).write_text(str(text).replace(chr(13), ""), encoding="utf-8")


def read_roster():
    return json.loads((ROOT / "teams.json").read_text(encoding="utf-8"))


def write_roster(roster):
    """teams.json schreiben, den vorherigen Stand als .bak daneben legen."""
    path = ROOT / "teams.json"
    write_data(path.with_suffix(".json.bak"), path.read_text(encoding="utf-8"))
    write_data(path, json.dumps(roster, ensure_ascii=False, indent=2) + NL)


def add_team(data):
    """Ein neues, leeres Team in teams.json anlegen.

    Ohne Spieler taucht es im Board noch nicht auf - dafuer aber in der
    Teamauswahl des Spielerformulars, damit man es fuellen kann."""
    name = str(data.get("team") or "").strip()
    region = str(data.get("region") or "euw").strip().lower() or "euw"
    if not name:
        raise ValueError("Der Teamname fehlt.")
    if region not in REGIONS:
        raise ValueError("Unbekannte Region: " + region + " (möglich: "
                         + ", ".join(sorted(REGIONS)) + ")")
    roster = read_roster()
    if any(t["team"].lower() == name.lower() for t in roster):
        raise ValueError(f"Das Team {name} gibt es schon.")
    roster.append({"team": name, "region": region, "players": []})
    write_roster(roster)
    return name


def raw_file_for(team_name):
    """Die juengste Rohdatei dieses Teams."""
    found = None
    for path in sorted((ROOT / "data" / "raw").glob("*.json")):
        blob = json.loads(path.read_text(encoding="utf-8"))
        drin = {p["meta"]["team"] for p in blob.get("players", {}).values()}
        if drin == {team_name}:
            found = path
    return found


def patch_raw(team_name, label, aenderung=None, loeschen=False):
    """Rolle, Bank, Name und Riot-ID stehen auch in der Rohdatei - build.py
    liest sie von dort. Ohne diesen Eingriff wuerde eine Aenderung erst nach
    dem naechsten Scrape sichtbar."""
    path = raw_file_for(team_name)
    if path is None:
        return False
    blob = json.loads(path.read_text(encoding="utf-8"))
    key = next((k for k, p in blob.get("players", {}).items()
                if p["meta"].get("label") == label), None)
    if key is None:
        return False
    if loeschen:
        blob["players"].pop(key, None)
        blob.get("queues", {}).pop(key, None)
    else:
        blob["players"][key]["meta"].update(aenderung or {})
        neu = (aenderung or {}).get("label")
        if neu and neu != key:
            blob["players"][neu] = blob["players"].pop(key)
            if key in blob.get("queues", {}):
                blob["queues"][neu] = blob["queues"].pop(key)
    write_data(path, json.dumps(blob, ensure_ascii=False))
    return True


def patch_plan(team_name, label, neues_label=None):
    """Der Draftplan haengt am Label - beim Umbenennen mitziehen, beim
    Loeschen mit entfernen."""
    path = ROOT / "draftplan.json"
    if not path.exists():
        return
    plan = json.loads(path.read_text(encoding="utf-8"))
    for eintrag in plan:
        if eintrag.get("team") != team_name:
            continue
        spieler = eintrag.get("players") or {}
        if label not in spieler:
            continue
        if neues_label:
            spieler[neues_label] = spieler.pop(label)
        else:
            spieler.pop(label)
    write_data(path, plan_text(plan))


def plan_text(plan):
    """draftplan.json in derselben Form, die die Seite schreibt: eine Zeile je
    Spieler. json.dumps mit indent wuerde jede Liste aufklappen und die Datei
    fuer das Bearbeiten von Hand unbrauchbar machen."""
    bloecke = []
    for eintrag in plan:
        spieler = eintrag.get("players") or {}
        schluessel = [json.dumps(k, ensure_ascii=False) for k in spieler]
        breite = max((len(k) for k in schluessel), default=0)
        zeilen = ["      " + k + ":" + " " * (breite - len(k) + 1)
                  + json.dumps(v, ensure_ascii=False, separators=(",", ":"))
                  for k, v in zip(schluessel, spieler.values())]
        bloecke.append("  {\n    \"team\": "
                       + json.dumps(eintrag.get("team"), ensure_ascii=False)
                       + ",\n    \"players\": {\n" + ",\n".join(zeilen)
                       + "\n    }\n  }")
    return "[\n" + ",\n".join(bloecke) + "\n]\n"


def edit_player(data):
    """Einen vorhandenen Spieler aendern. Gibt (Team, Label, riotIdNeu) zurueck."""
    team_name = str(data.get("team") or "").strip()
    alt = str(data.get("label") or "").strip()
    roster = read_roster()
    team = next((t for t in roster if t["team"] == team_name), None)
    if team is None:
        raise ValueError("Unbekanntes Team: " + team_name)
    spieler = next((p for p in team["players"] if p["label"] == alt), None)
    if spieler is None:
        raise ValueError(f"{alt} steht nicht in {team_name}.")

    neu = str(data.get("newLabel") or alt).strip() or alt
    riot_id = str(data.get("riotId") or spieler["riotId"]).strip()
    role = str(data.get("role") or spieler.get("role", "UNKNOWN")).strip().upper()
    bench = bool(data.get("bench"))

    if "#" not in riot_id or not riot_id.partition("#")[0].strip() \
            or not riot_id.partition("#")[2].strip():
        raise ValueError("Die Riot-ID muss die Form Name#TAG haben.")
    if role not in ROLES:
        raise ValueError("Unbekannte Rolle: " + role)
    for anderer in team["players"]:
        if anderer is spieler:
            continue
        if anderer["label"].lower() == neu.lower():
            raise ValueError(f"{neu} steht schon in {team_name}.")
        if anderer["riotId"].lower() == riot_id.lower():
            raise ValueError(f"{riot_id} steht schon als {anderer['label']} drin.")

    riot_geaendert = riot_id.lower() != spieler["riotId"].lower()
    spieler["label"] = neu
    spieler["riotId"] = riot_id
    spieler["role"] = role
    if bench:
        spieler["bench"] = True
    else:
        spieler.pop("bench", None)
    write_roster(roster)

    patch_raw(team_name, alt, {"label": neu, "riotId": riot_id,
                               "role": role, "bench": bench})
    if neu != alt:
        patch_plan(team_name, alt, neu)
    return team_name, neu, riot_geaendert


def delete_player(data):
    """Einen Spieler aus Roster, Rohdaten und Draftplan entfernen.
    Eingetragene Turnierspiele bleiben - die sind Geschichte."""
    team_name = str(data.get("team") or "").strip()
    label = str(data.get("label") or "").strip()
    roster = read_roster()
    team = next((t for t in roster if t["team"] == team_name), None)
    if team is None:
        raise ValueError("Unbekanntes Team: " + team_name)
    vorher = len(team["players"])
    team["players"] = [p for p in team["players"] if p["label"] != label]
    if len(team["players"]) == vorher:
        raise ValueError(f"{label} steht nicht in {team_name}.")
    write_roster(roster)
    patch_raw(team_name, label, loeschen=True)
    patch_plan(team_name, label)
    return team_name, label


def add_players(data):
    """Mehrere Spieler auf einmal eintragen. Gibt (Team, [Labels]) zurueck.

    Alles oder nichts: ist eine Zeile fehlerhaft, wird keine geschrieben -
    sonst stuende ein halb importiertes Team da, und beim erneuten Versuch
    wuerden die schon angelegten als Doppelte abgelehnt."""
    team_name = str(data.get("team") or "").strip()
    eintraege = data.get("players") or []
    if not eintraege:
        raise ValueError("Keine Spieler angegeben.")
    roster = read_roster()
    team = next((t for t in roster if t["team"] == team_name), None)
    if team is None:
        raise ValueError("Unbekanntes Team: " + team_name)

    labels = {p["label"].lower(): p["label"] for p in team["players"]}
    ids = {p["riotId"].lower(): p["label"] for p in team["players"]}
    neu, fehler = [], []
    for nummer, e in enumerate(eintraege, 1):
        riot_id = str(e.get("riotId") or "").strip()
        name_part, _, tag = riot_id.partition("#")
        label = str(e.get("label") or "").strip() or name_part.strip()
        role = str(e.get("role") or "UNKNOWN").strip().upper()
        if not name_part.strip() or not tag.strip():
            fehler.append(f"Zeile {nummer}: keine gültige Riot-ID ({riot_id or 'leer'})")
            continue
        if role not in ROLES:
            fehler.append(f"Zeile {nummer}: unbekannte Rolle {role}")
            continue
        if label.lower() in labels:
            fehler.append(f"Zeile {nummer}: {label} steht schon drin")
            continue
        if riot_id.lower() in ids:
            fehler.append(f"Zeile {nummer}: {riot_id} steht schon als "
                          f"{ids[riot_id.lower()]} drin")
            continue
        # Auch Doppelte innerhalb derselben Liste abfangen.
        labels[label.lower()] = label
        ids[riot_id.lower()] = label
        eintrag = {"label": label, "riotId": riot_id, "role": role}
        if e.get("bench"):
            eintrag["bench"] = True
        neu.append(eintrag)

    if fehler:
        raise ValueError("Nichts angelegt - " + "; ".join(fehler))
    team["players"].extend(neu)
    write_roster(roster)
    return team_name, [e["label"] for e in neu]


def add_player(data):
    """Einen Spieler in teams.json eintragen. Gibt (Team, Label) zurueck."""
    team_name = str(data.get("team") or "").strip()
    label = str(data.get("label") or "").strip()
    riot_id = str(data.get("riotId") or "").strip()
    role = str(data.get("role") or "UNKNOWN").strip().upper()

    if not riot_id or "#" not in riot_id:
        raise ValueError("Die Riot-ID muss die Form Name#TAG haben.")
    name_part, _, tag = riot_id.partition("#")
    if not name_part.strip() or not tag.strip():
        raise ValueError("Die Riot-ID muss die Form Name#TAG haben.")
    label = label or name_part.strip()
    if role not in ROLES:
        raise ValueError("Unbekannte Rolle: " + role)

    roster = read_roster()
    team = next((t for t in roster if t["team"] == team_name), None)
    if team is None:
        raise ValueError("Unbekanntes Team: " + team_name)
    for player in team["players"]:
        if player["label"].lower() == label.lower():
            raise ValueError(f"{label} steht schon in {team_name}.")
        if player["riotId"].lower() == riot_id.lower():
            raise ValueError(f"{riot_id} steht schon als {player['label']} drin.")

    entry = {"label": label, "riotId": riot_id, "role": role}
    if data.get("bench"):
        entry["bench"] = True
    team["players"].append(entry)
    write_roster(roster)
    return team_name, label


def run_scrape(teams, extra=(), schnell=False):
    """Den Scrape als eigenen Prozess starten und mitlesen.

    schnell=True nimmt schnell_scrape.py: reiner HTTP-Abruf, rund eine
    Sekunde je Spieler statt sechzig, dafuer nur Ranked der laufenden
    Season. --queue-seasons kennt das Skript nicht."""
    if schnell:
        cmd = ([sys.executable, "-u", str(ROOT / "schnell_scrape.py")]
               + list(teams) + list(extra))
    else:
        cmd = ([sys.executable, "-u", str(ROOT / "auto_scrape.py")]
               + list(teams) + ["--queue-seasons", QUEUE_SEASONS] + list(extra))
    with scrape_lock:
        scrape_state["running"] = True
        scrape_state["done"] = None
        scrape_state["lines"].clear()
        scrape_state["lines"].append("Start: " + " ".join(cmd[2:]))
        scrape_state.update(gesamt=scrape_gesamt(list(teams), list(extra)), fertig=0,
                            team=None, zuletzt=None, bauen=False)

    def worker():
        code = -1
        try:
            proc = subprocess.Popen(cmd, cwd=ROOT, env=KIND_ENV, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True,
                                    encoding="utf-8", errors="replace")
            for line in proc.stdout:
                line = line.rstrip()
                if line:
                    with scrape_lock:
                        scrape_state["lines"].append(line)
                        zaehle_zeile(line, schnell)
            code = proc.wait()
        except OSError as exc:
            with scrape_lock:
                scrape_state["lines"].append("Fehler: " + str(exc))
        finally:
            with scrape_lock:
                scrape_state["running"] = False
                scrape_state["done"] = code
                scrape_state["lines"].append(
                    "Fertig." if code == 0 else f"Abgebrochen (Code {code}).")

    threading.Thread(target=worker, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    server_version = "Draftboard"

    def log_message(self, fmt, *args):
        pass                                   # kein Zugriffsprotokoll noetig

    # ------------------------------------------------------------- Antworten

    def send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_page(self):
        target = built_file()
        if target is None:
            rebuild()
            target = built_file()
        if target is None:
            self.send_json({"error": "Es liegt keine gebaute Datei in out/."}, 500)
            return
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            return None
        return self.rfile.read(length).decode("utf-8")

    # ----------------------------------------------------------------- Routen

    def do_GET(self):
        global letzte_anfrage
        letzte_anfrage = time.monotonic()
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            self.send_page()
        elif path == "/api/status":
            target = built_file()
            # Die Seite prueft daran, ob der laufende Server ihre Wege kennt.
            self.send_json({"server": True, "project": str(ROOT),
                            "file": target.name if target else None,
                            "features": ["save", "share", "reveal", "scrape",
                                         "player", "players", "team", "edit",
                                         "liga", "ligastatus", "schnell",
                                         "draftgap", "client"]})
        elif path == "/api/client":
            # Champ Select aus dem League-Client - nur lesend, ohne Schluessel.
            self.send_json(CLIENT.stand())
        elif path == "/api/liga/status":
            self.send_json(liga_status())
        elif path == "/api/teams":
            # Auch Teams ohne Spieler - die stehen noch in keinem Board.
            self.send_json({"teams": [
                {"team": t["team"], "region": t.get("region", "euw"),
                 "players": [{"label": p["label"], "riotId": p["riotId"],
                              "role": p.get("role", "UNKNOWN"),
                              "bench": bool(p.get("bench"))}
                             for p in (t.get("players") or [])]}
                for t in read_roster()]})
        elif path == "/api/scrape":
            with scrape_lock:
                self.send_json({"running": scrape_state["running"],
                                "done": scrape_state["done"],
                                "lines": list(scrape_state["lines"])[-40:],
                                **{k: scrape_state[k] for k in
                                   ("gesamt", "fertig", "team", "zuletzt", "bauen")}})
        else:
            self.send_json({"error": "unbekannt"}, 404)

    def do_POST(self):
        global letzte_anfrage
        letzte_anfrage = time.monotonic()
        path = self.path.split("?")[0]
        if path.startswith("/api/save/"):
            self.save(path.rsplit("/", 1)[-1])
        elif path == "/api/share":
            log = rebuild()
            target = built_file()
            page = ROOT / "index.html"
            self.send_json({"ok": True, "log": log,
                            "path": str(target) if target else None,
                            "size": target.stat().st_size if target else 0,
                            "page": str(page) if page.exists() else None,
                            "pageSize": page.stat().st_size if page.exists() else 0})
        elif path == "/api/reveal":
            target = built_file()
            if target:
                # Explorer oeffnen und die Datei markieren - nur Windows.
                subprocess.Popen(["explorer", "/select,", str(target)])
            self.send_json({"ok": bool(target)})
        elif path == "/api/draftgap":
            # Patchstaerke, Matchups und Synergien frisch von DraftGap und
            # neu bauen. Rund 55 MB - dauert, braucht aber keinen Browser.
            vorher = draftgap_stand()
            out = io.StringIO()
            ok = True
            try:
                with contextlib.redirect_stdout(out):
                    build.build(embed=True, pages=True, draftgap_neu=True)
            except Exception as exc:           # noqa: BLE001 - Bau darf melden
                ok = False
                out.write("Fehler: " + str(exc) + "\n")
            log = out.getvalue().splitlines()
            self.send_json({"ok": ok, "log": log, "vorher": vorher,
                            "nachher": draftgap_stand(),
                            "nichtNeu": any("nicht neu geholt" in z for z in log)})
        elif path == "/api/liga":
            # Dauert Sekunden, kein Browser noetig - daher direkt statt als Lauf.
            # Reihenfolge: erst die Partien (das frischt auch die Riot-IDs und
            # das Mannschaftsverzeichnis auf), dann neue Mannschaften
            # uebernehmen, dann die Zahlen je Mannschaft - so bekommt eine
            # neu dazugekommene Mannschaft ihre Ligadaten im selben Lauf.
            laeufe = []
            if (ROOT / "liga-token.txt").exists():
                laeufe.append([sys.executable, str(ROOT / "liga.py"), "--spiele"])
            laeufe.append([sys.executable, str(ROOT / "liga.py"),
                           "--mannschaften", "--eintragen"])
            # Namenswechsel: fuehrt die Liga einen Spieler unter neuer
            # Riot-ID, stellt teams.json gleich um - sonst findet das
            # naechste Profilholen ihn nicht mehr (namenswechsel.py).
            laeufe.append([sys.executable, str(ROOT / "liga.py"), "--riotids"])
            # Fehlende Spieler eintragen (19.10.2026): wer in der Liga - auch
            # nur aus den Partien - mit Riot-ID bekannt ist, aber nicht im
            # Kader steht, kommt dazu. Nur neue Spieler; Rollen und Bank
            # bestehender bleiben unangetastet (liga.py --neue).
            laeufe.append([sys.executable, str(ROOT / "liga.py"), "--neue"])
            laeufe.append([sys.executable, str(ROOT / "liga.py")])
            vorher = spiele_zahl()
            teams_vorher = mannschaften_zahl()
            log, fehlgeschlagen = [], False
            for befehl in laeufe:
                proc = subprocess.run(befehl, cwd=ROOT, env=KIND_ENV, capture_output=True,
                                      text=True, encoding="utf-8",
                                      errors="replace", timeout=600)
                log += (proc.stdout or "").splitlines()
                log += (proc.stderr or "").splitlines()
                fehlgeschlagen = fehlgeschlagen or proc.returncode != 0
            proc = type("X", (), {"returncode": 1 if fehlgeschlagen else 0})()
            if not fehlgeschlagen:
                log += rebuild()
            self.send_json({"ok": proc.returncode == 0, "log": log,
                            "vorher": vorher, "nachher": spiele_zahl(),
                            "teamsVorher": teams_vorher,
                            "teamsNachher": mannschaften_zahl(),
                            "error": None if proc.returncode == 0
                                     else "liga.py meldete einen Fehler"})
        elif path == "/api/team":
            try:
                name = add_team(json.loads(self.read_body() or "{}"))
            except (ValueError, KeyError) as exc:
                self.send_json({"ok": False, "error": str(exc)}, 400)
                return
            self.send_json({"ok": True, "team": name})
        elif path == "/api/players":
            with scrape_lock:
                busy = scrape_state["running"]
            if busy:
                self.send_json({"ok": False, "error": "Es läuft schon ein Scrape."}, 409)
                return
            try:
                team_name, labels = add_players(json.loads(self.read_body() or "{}"))
            except (ValueError, KeyError) as exc:
                self.send_json({"ok": False, "error": str(exc)}, 400)
                return
            # Ein Lauf fuer alle Neuen - die uebrigen bleiben aus der Datei.
            extra = [x for label in labels for x in ("--only", label)]
            run_scrape([team_name], extra)
            self.send_json({"ok": True, "team": team_name, "labels": labels})
        elif path == "/api/player/edit":
            try:
                team, label, neu_gescrapt = edit_player(
                    json.loads(self.read_body() or "{}"))
            except (ValueError, KeyError) as exc:
                self.send_json({"ok": False, "error": str(exc)}, 400)
                return
            rebuild()
            self.send_json({"ok": True, "team": team, "label": label,
                            "riotChanged": neu_gescrapt})
        elif path == "/api/player/delete":
            try:
                team, label = delete_player(json.loads(self.read_body() or "{}"))
            except (ValueError, KeyError) as exc:
                self.send_json({"ok": False, "error": str(exc)}, 400)
                return
            rebuild()
            self.send_json({"ok": True, "team": team, "label": label})
        elif path == "/api/player":
            with scrape_lock:
                busy = scrape_state["running"]
            if busy:
                self.send_json({"ok": False, "error": "Es läuft schon ein Scrape."}, 409)
                return
            try:
                data = json.loads(self.read_body() or "{}")
                team_name, label = add_player(data)
            except (ValueError, KeyError) as exc:
                self.send_json({"ok": False, "error": str(exc)}, 400)
                return
            # Nur den Neuen holen - die uebrigen bleiben aus der vorhandenen Datei.
            run_scrape([team_name], ["--only", label])
            self.send_json({"ok": True, "team": team_name, "label": label})
        elif path == "/api/scrape":
            with scrape_lock:
                busy = scrape_state["running"]
            if busy:
                self.send_json({"ok": False, "error": "Es läuft schon ein Scrape."}, 409)
                return
            body = self.read_body() or ""
            teams, extra, schnell = [], [], False
            if body.strip():
                try:
                    wunsch = json.loads(body)
                    teams = [str(t) for t in (wunsch.get("teams") or [])]
                    # only = einzelne Spieler nachziehen, etwa nach einer
                    # Umbenennung oder weil sie gerade erst angelegt wurden;
                    # der Rest der Datei bleibt stehen. Einer oder mehrere.
                    nur = wunsch.get("only")
                    if isinstance(nur, str):
                        nur = [nur]
                    for name in (nur or []):
                        extra += ["--only", str(name)]
                    schnell = bool(wunsch.get("schnell"))
                    if schnell:
                        # schnell_scrape.py kennt --only nicht; es holt
                        # wahlweise alle oder nur die ohne Daten.
                        extra = ["--fehlende"] if wunsch.get("fehlende") else []
                except ValueError:
                    teams, extra = [], []
            run_scrape(teams, extra, schnell=schnell)
            self.send_json({"ok": True})
        else:
            self.send_json({"error": "unbekannt"}, 404)

    def save(self, name):
        target = WRITABLE.get(name)
        if target is None:
            self.send_json({"error": "Diese Datei darf nicht geschrieben werden."}, 403)
            return
        body = self.read_body()
        if body is None:
            self.send_json({"error": "Leerer oder zu großer Inhalt."}, 400)
            return
        try:
            json.loads(body)                   # nur gueltiges JSON in die Datei
        except ValueError as exc:
            self.send_json({"error": "Kein gültiges JSON: " + str(exc)}, 400)
            return
        # Sicherheitsnetz: der vorherige Stand bleibt als .bak liegen.
        if target.exists():
            write_data(target.with_suffix(".json.bak"),
                       target.read_text(encoding="utf-8"))
        write_data(target, body)
        try:
            log = rebuild()
        except Exception as exc:               # noqa: BLE001 - Bau darf melden
            self.send_json({"error": "Gespeichert, aber der Bau schlug fehl: "
                                     + str(exc)}, 500)
            return
        self.send_json({"ok": True, "file": target.name, "log": log})


def oeffnen(url, app):
    """Im App-Modus als eigenes Edge-Fenster ohne Adressleiste, sonst im Browser."""
    edge = next((e for e in EDGE if e.is_file()), None) if app else None
    if edge:
        subprocess.Popen([str(edge), "--app=" + url])
    else:
        webbrowser.open(url)


def wache(server):
    """App-Modus: kommt APP_RUHE Sekunden nichts und laeuft kein Scrape, ist
    das Fenster zu - dann endet der Server."""
    while True:
        time.sleep(10)
        with scrape_lock:
            laeuft = scrape_state["running"]
        if not laeuft and time.monotonic() - letzte_anfrage > APP_RUHE:
            print("Fenster geschlossen - Draftboard beendet.", flush=True)
            server.shutdown()
            return


def main():
    parser = argparse.ArgumentParser(description="Draftboard als lokales Programm")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true",
                        help="Browser nicht automatisch öffnen")
    parser.add_argument("--app", action="store_true",
                        help="eigenes Fenster (Edge-App) und Ende, wenn es geschlossen ist")
    parser.add_argument("--client-fixture",
                        help="Champ Select aus dieser Datei statt aus dem Client (Tests)")
    args = parser.parse_args()
    global CLIENT
    if args.client_fixture:
        CLIENT = client.Client(args.client_fixture)

    # pythonw (Verknuepfung ohne Konsole) hat keine Ausgabe - dann ins Log.
    if sys.stdout is None:
        (ROOT / "out").mkdir(exist_ok=True)
        sys.stdout = sys.stderr = open(ROOT / "out" / "server.log", "w", encoding="utf-8",
                                       errors="replace", buffering=1)
    # Spielernamen wie "Aürüm" oder "ı" brachen die Ausgabe ab, wenn die
    # Konsole kein UTF-8 kann (09.11.2026) - dann lieber ein Fragezeichen.
    sys.stdout.reconfigure(errors="replace")
    print("Baue das Board ...", flush=True)
    for line in rebuild():
        print(line, flush=True)

    url = f"http://127.0.0.1:{args.port}/"
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"\nDraftboard laeuft: {url}")
    print("Dieses Fenster offen lassen. Beenden mit Strg+C.\n", flush=True)
    if not args.no_open:
        threading.Timer(0.5, lambda: oeffnen(url, args.app)).start()
    if args.app:
        threading.Thread(target=wache, args=(server,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nBeendet.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
