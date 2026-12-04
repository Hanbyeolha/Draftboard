"""Champ Select aus dem laufenden League-Client mitlesen (Nutzer, 04.12.2026).

Nur lesend: das Board hovert, lockt und klickt nie im Client. Gelesen wird
die lokale Client-Schnittstelle (LCU) auf 127.0.0.1 - dieselbe, die DPM,
Porofessor und Blitz nutzen. Sie ist inoffiziell; aendert ein Patch die
Felder, meldet /api/client "nicht verbunden" und das Board bleibt per Hand
bedienbar.

Port und Zugangsschluessel stehen in der Kommandozeile von
LeagueClientUx.exe. Der Schluessel bleibt in diesem Prozess: nie geloggt,
nie an den Browser, nie auf die Platte (das Repo ist oeffentlich).
"""

import json
import pathlib
import re
import subprocess
import threading
import time

# Positionen des Clients -> Rollen des Boards.
POSITION = {"top": "TOP", "jungle": "JUNGLE", "middle": "MIDDLE",
            "bottom": "BOTTOM", "utility": "UTILITY"}
SUCHE_ALLE = 5.0                     # Sekunden zwischen zwei Prozesssuchen


def _name(namen, champ_id):
    return namen.get(int(champ_id)) if champ_id else None


def lesen(gameflow, session, namen):
    """Den rohen Client-Stand in das schlanke Format des Boards bringen.

    gameflow: /lol-gameflow/v1/session, session: /lol-champ-select/v1/session
    (None ausserhalb des Champ Select), namen: {championId: Name}.
    Es steht nur drin, was der Client selbst zeigt: unaufgedeckte Gegner
    fehlen, eigene Picks zaehlen erst, wenn sie gelockt sind."""
    phase = (gameflow or {}).get("phase") or "None"
    if not session or phase != "ChampSelect":
        return {"verbunden": True, "phase": phase}
    daten = (gameflow or {}).get("gameData") or {}
    custom = bool(daten.get("isCustomGame") or session.get("isCustomGame"))
    mein_team = session.get("myTeam") or []
    meine = {z.get("cellId") for z in mein_team}

    bans = {"eigen": [], "gegner": []}
    gelockt = {}                      # cellId -> Name, aus abgeschlossenen Picks
    gegner = []
    for runde in session.get("actions") or []:
        for a in runde:
            champ = _name(namen, a.get("championId"))
            if not a.get("completed") or not champ:
                continue
            eigen = a["isAllyAction"] if "isAllyAction" in a else a.get("actorCellId") in meine
            if a.get("type") == "ban":
                bans["eigen" if eigen else "gegner"].append(champ)
            elif a.get("type") == "pick":
                if eigen:
                    gelockt[a.get("actorCellId")] = champ
                else:
                    gegner.append(champ)

    eigen = []
    for z in mein_team:
        zelle = z.get("cellId")
        riot = z["gameName"] + "#" + z["tagLine"] if z.get("gameName") and z.get("tagLine") else None
        hover = _name(namen, z.get("championPickIntent")) or _name(namen, z.get("championId"))
        eigen.append({"zelle": zelle, "champ": gelockt.get(zelle),
                      "hover": None if zelle in gelockt else hover,
                      "rolle": POSITION.get((z.get("assignedPosition") or "").lower()),
                      "riotId": riot})
    # Ohne Aktionsliste (manche Modi): die aufgedeckten Gegner aus theirTeam.
    if not gegner:
        gegner = [n for n in (_name(namen, z.get("championId")) for z in session.get("theirTeam") or []) if n]
    team_nr = mein_team[0].get("team") if mein_team else 1
    return {"verbunden": True, "phase": "ChampSelect",
            "modus": "team" if custom else "solo",
            "seite": "red" if team_nr == 2 else "blue",
            "ich": session.get("localPlayerCellId"),
            "eigen": eigen, "gegner": gegner, "bans": bans}


class Client:
    """Haelt die Verbindung; jede Abfrage ist ein frischer, kurzer Abruf."""

    def __init__(self, fixture=None):
        self._fixture = pathlib.Path(fixture) if fixture else None
        self._zugang = None           # (port, schluessel) - nur hier
        self._namen = {}
        self._gesucht = 0.0
        self._lock = threading.Lock()
        self._http = None

    def _suchen(self):
        if time.monotonic() - self._gesucht < SUCHE_ALLE:
            return None
        self._gesucht = time.monotonic()
        try:
            zeile = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "(Get-CimInstance Win32_Process -Filter \"name='LeagueClientUx.exe'\").CommandLine"],
                capture_output=True, text=True, timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout or ""
        except (OSError, subprocess.SubprocessError):
            return None
        port = re.search(r"--app-port=(\d+)", zeile)
        schluessel = re.search(r"--remoting-auth-token=([\w-]+)", zeile)
        return (int(port.group(1)), schluessel.group(1)) if port and schluessel else None

    def _hole(self, pfad):
        import requests
        import urllib3
        if self._http is None:
            # Selbst signiertes Zertifikat des Clients, nur auf 127.0.0.1.
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
            self._http = requests.Session()
            self._http.verify = False
        port, schluessel = self._zugang
        r = self._http.get(f"https://127.0.0.1:{port}{pfad}", auth=("riot", schluessel), timeout=3)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()

    def stand(self):
        if self._fixture:
            roh = json.loads(self._fixture.read_text(encoding="utf-8"))
            return lesen(roh.get("gameflow"), roh.get("session"),
                         {int(k): v for k, v in (roh.get("namen") or {}).items()})
        with self._lock:
            if self._zugang is None:
                self._zugang = self._suchen()
                self._namen = {}
                if self._zugang is None:
                    return {"verbunden": False}
            try:
                if not self._namen:
                    self._namen = {int(c["id"]): c["name"]
                                   for c in self._hole("/lol-game-data/assets/v1/champion-summary.json") or []
                                   if int(c.get("id", -1)) > 0}
                gameflow = self._hole("/lol-gameflow/v1/session")
                session = (self._hole("/lol-champ-select/v1/session")
                           if (gameflow or {}).get("phase") == "ChampSelect" else None)
            except Exception as exc:  # Client zu, Neustart, Patch: beim naechsten Mal neu suchen
                self._zugang = None
                # Nur der Typ, nie die Meldung - die koennte Port oder Kopfzeilen tragen.
                return {"verbunden": False, "fehler": type(exc).__name__}
            return lesen(gameflow, session, self._namen)
