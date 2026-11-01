"""Holt die Turnierzahlen von leagueofregions.com.

Die Liga fuehrt dort Buch ueber die gespielten Partien - anders als op.gg also
echte Turnierdaten statt Soloqueue. Oeffentlich und ohne Anmeldung erreichbar
sind die Statistiken je Mannschaft: Championpool, Bans, Gegnerbilanz, Kader.

    python liga.py              # alle zugeordneten Teams holen
    python liga.py "AFC1"       # nur eines
    python liga.py --liste      # nur zeigen, welche Mannschaften es dort gibt

Geholt wird ohne Modusfilter: Freundschaftsspiele und Ligaspiele zusammen.
Geschrieben wird nach data/liga/<team>.json; build.py macht daraus die Queue
"Turnier" neben Ranked, Solo und Flex.

Die einzelnen Partien mit Picks und Bans liegen hinter /api/spiele/ und
verlangen ein Bearer-Token, also einen Login. Dieses Skript kommt bewusst ohne
Zugangsdaten aus.
"""

import argparse
import http.cookies
import datetime
import json
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request

# Auch mit python -I (Skriptordner dann nicht im Pfad) die Nachbardatei finden.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import namenswechsel as nw  # noqa: E402

ROOT = pathlib.Path(__file__).parent
ZIEL = ROOT / "data" / "liga"
API = "https://leagueofregions.com/api"
BASIS = API + "/statistik"
# Ohne Filter kommt alles: Freundschaftsspiele und Ligaspiele. Frueher stand
# hier "friendly" - sobald die Liga richtig losgeht, haetten dann ausgerechnet
# die Ligaspiele gefehlt.
NUR_LIGA = "?modi=liga"                # nur zum Aufteilen der Zahlen
ROEMISCH = {1: "I", 2: "II", 3: "III", 4: "IV"}
PAUSE = 0.35                           # Sekunden zwischen den Abrufen
TOKEN_DATEI = ROOT / "liga-token.txt"  # steht in .gitignore
SPIELE_PFAD = "/spiele/alle/"          # unterhalb von /api/, nicht /api/statistik/


def hole(pfad, versuche=3):
    """Einen Abruf machen - hoeflich, mit Pause und Nachsicht bei 429.

    Fuer jeden Spieler ist ein eigener Abruf noetig; ohne Bremse antwortet die
    Liga irgendwann mit "Too Many Requests"."""
    anfrage = urllib.request.Request(BASIS + pfad,
                                     headers={"User-Agent": "Draftboard/1.0"})
    for versuch in range(versuche):
        try:
            time.sleep(PAUSE)
            with urllib.request.urlopen(anfrage, timeout=30) as antwort:
                return json.loads(antwort.read().decode("utf-8"))
        except urllib.error.HTTPError as fehler:
            if fehler.code != 429 or versuch == versuche - 1:
                raise
            warten = int(fehler.headers.get("Retry-After") or 0) or 5 * (versuch + 1)
            print(f"      (Liga bremst, warte {warten}s)", flush=True)
            time.sleep(warten)
    raise urllib.error.URLError("zu viele Versuche")


def zugang():
    """Die Anmeldung aus liga-token.txt als fertige Kopfzeilen.

    Die Seite schickt ihre Schluessel als Cookie (access_token=...), aeltere
    Wege nutzen "Authorization: Bearer ...". Beides wird angenommen, damit es
    egal ist, was man aus dem Netzwerk-Reiter kopiert hat. Die Datei steht in
    .gitignore und landet nie im oeffentlichen Repo."""
    if not TOKEN_DATEI.exists():
        return None
    wert = " ".join(TOKEN_DATEI.read_text(encoding="utf-8").split())
    if not wert:
        return None
    if "access_token=" in wert or "refresh_token=" in wert:
        return {"Cookie": wert}
    if wert.lower().startswith("cookie:"):
        return {"Cookie": wert.split(":", 1)[1].strip()}
    return {"Authorization": "Bearer " + wert.split()[-1]}


def erneuern(kopf):
    """Den Zugang auffrischen, bevor damit gearbeitet wird.

    Der access_token der Liga lebt nur Minuten - eine Stunde nach dem Kopieren
    war die Datei bisher wertlos. Daneben steht ein refresh_token, der laenger
    haelt; damit gibt POST /auth/token/refresh/ ein frisches Paar aus. Die
    neuen Werte kommen zurueck in liga-token.txt, sonst laeuft auch der
    refresh_token irgendwann ab, weil die Liga ihn bei jedem Mal austauscht."""
    if not kopf or "Cookie" not in kopf:
        return kopf
    try:
        anfrage = urllib.request.Request(
            API + "/auth/token/refresh/", method="POST", data=b"",
            headers={"User-Agent": "Draftboard/1.0",
                     "Content-Type": "application/json", **kopf})
        with urllib.request.urlopen(anfrage, timeout=30) as antwort:
            gesetzt = antwort.headers.get_all("Set-Cookie") or []
    except (urllib.error.HTTPError, urllib.error.URLError, OSError, ValueError):
        return kopf

    frisch = {}
    for zeile in gesetzt:
        keks = http.cookies.SimpleCookie()
        keks.load(zeile)
        for name, wert in keks.items():
            frisch[name] = wert.value
    if not frisch:
        return kopf

    # Was sonst noch in der Zeile stand, bleibt stehen - die Liga schickt nur
    # die beiden Schluessel zurueck, nicht den ganzen Cookie.
    alt = {}
    for teil in kopf["Cookie"].split(";"):
        name, _, wert = teil.strip().partition("=")
        if name:
            alt[name] = wert
    alt.update(frisch)
    neu = "; ".join(f"{k}={v}" for k, v in alt.items())
    try:
        TOKEN_DATEI.write_text(neu + chr(10), encoding="utf-8")
    except OSError:
        pass
    return {"Cookie": neu}


def riot_ids_holen(kopf):
    """Die hinterlegten Riot-IDs aller Mannschaften einsammeln.

    Jeder Spieler verknuepft bei der Anmeldung seinen Riot-Account; die
    Vereinsansicht gibt ihn als riot_summoner_name/riot_tag_line heraus. Das
    ist die einzige Stelle, an der die Liga die Riot-ID herausrueckt - die
    Statistik kennt nur die Anzeigenamen. Damit bekommen auch Spieler ein
    op.gg-Profil, die in keinem Roster stehen."""
    if not kopf:
        return {}
    def hol(pfad):
        anfrage = urllib.request.Request(
            API + pfad, headers={"User-Agent": "Draftboard/1.0", **kopf})
        time.sleep(PAUSE)
        with urllib.request.urlopen(anfrage, timeout=30) as antwort:
            return json.loads(antwort.read().decode("utf-8"))

    try:
        vereine = hol("/clubs/")
    except (urllib.error.HTTPError, urllib.error.URLError, OSError, ValueError):
        return {}

    gesammelt, verzeichnis = {}, []
    for verein in vereine:
        try:
            mannschaften = hol(f"/clubs/{verein['id']}/teams/")
        except (urllib.error.HTTPError, urllib.error.URLError, OSError, ValueError):
            continue
        for mannschaft in mannschaften:
            verzeichnis.append({
                "name": mannschaft.get("name"),
                "ligaTeamId": mannschaft.get("id"),
                "verein": verein.get("name"),
                "spieler": len(mannschaft.get("players") or []),
            })
            eintraege = {}
            for spieler in mannschaft.get("players") or []:
                name = spieler.get("riot_summoner_name")
                tag = spieler.get("riot_tag_line")
                anzeige = spieler.get("anzeige_name") or spieler.get("username")
                if name and tag and anzeige:
                    eintraege[anzeige] = {
                        "riotId": f"{name}#{tag}",
                        "rolle": spieler.get("team_role"),
                        "verifiziert": bool(spieler.get("riot_verified")),
                    }
            if eintraege:
                gesammelt[mannschaft["name"]] = eintraege
    if gesammelt:
        ZIEL.mkdir(parents=True, exist_ok=True)
        (ZIEL / "riot-ids.json").write_text(
            json.dumps(gesammelt, ensure_ascii=False, indent=2), encoding="utf-8")
        anzahl = sum(len(v) for v in gesammelt.values())
        print(f"  Riot-IDs: {anzahl} Spieler in {len(gesammelt)} Mannschaften "
              f"-> data/liga/riot-ids.json")
    if verzeichnis:
        verzeichnis.sort(key=lambda m: (m.get("verein") or "", m.get("name") or ""))
        (ZIEL / "mannschaften.json").write_text(
            json.dumps(verzeichnis, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  Mannschaften: {len(verzeichnis)} mit Nummer "
              f"-> data/liga/mannschaften.json")
    return gesammelt


PROFILE = "profil-riot-ids.json"          # user_id -> Riot-ID, nur das
POSITION_LIGA = {"TOP": "Top", "JUNGLE": "Jungle", "MIDDLE": "Mid",
                 "BOTTOM": "ADC", "UTILITY": "Support"}


def riot_ids_aus_partien(kopf, partien):
    """Riot-IDs der Spieler, die in Partien gespielt haben, aber in keinem
    Vereinskader der Liga stehen (19.10.2026).

    Mit der Saison kamen Mannschaften, deren Vereinsansicht keine Spieler
    herausgibt - ohne Riot-ID kein op.gg, und der Kader blieb leer. Die
    Partien nennen jeden Teilnehmer mit Anzeigename und user_id, aber ohne
    Riot-ID; die steht im Ligaprofil /auth/users/<id>/ (riot_summoner_name,
    riot_tag_line). Abgefragt wird je Profil nur einmal, gespeichert wird
    NUR die Riot-ID (data/liga/profil-riot-ids.json) - keine anderen
    Profildaten. Die Rolle kommt aus den Partien (haeufigste Position).
    Ergaenzt wird riot-ids.json: nur Spieler, die dort fehlen, als
    "quelle": "partie"; die Vereinsangaben bleiben unangetastet."""
    if not kopf:
        return
    pfad = ZIEL / "riot-ids.json"
    try:
        kader = json.loads(pfad.read_text(encoding="utf-8")) if pfad.exists() else {}
    except ValueError:
        kader = {}
    ppfad = ZIEL / PROFILE
    try:
        profile = json.loads(ppfad.read_text(encoding="utf-8")) if ppfad.exists() else {}
    except ValueError:
        profile = {}

    # Wer hat fuer welche Mannschaft gespielt, auf welcher Position?
    gesehen = {}                       # (mannschaft, anzeige) -> {user_id, positionen}
    for p in partien:
        stats = p.get("stats") or {}
        teams = {}
        for t in stats.get("game_match_team") or []:
            roh = t.get("team")
            name = (t.get("lor_team_name") or t.get("team_name")
                    or (roh.get("name") if isinstance(roh, dict) else None))
            teams[t.get("red_or_blue_team")] = name
        for m in stats.get("game_match_participant") or []:
            team, anzeige, uid = teams.get(m.get("team_id")), m.get("anzeige_name"), m.get("user_id")
            if not team or not anzeige or not uid:
                continue
            if anzeige in (kader.get(team) or {}):
                continue
            e = gesehen.setdefault((team, anzeige), {"uid": uid, "pos": {}})
            pos = m.get("team_position") or m.get("individual_position")
            if pos:
                e["pos"][pos] = e["pos"].get(pos, 0) + 1
    if not gesehen:
        return

    neu = 0
    for (team, anzeige), e in sorted(gesehen.items()):
        uid = str(e["uid"])
        if uid not in profile:
            try:
                anfrage = urllib.request.Request(API + f"/auth/users/{uid}/",
                                                 headers={"User-Agent": "Draftboard/1.0", **kopf})
                time.sleep(PAUSE)
                d = abrufen(anfrage, 30)
            except (urllib.error.URLError, OSError, ValueError):
                continue
            name, tag = d.get("riot_summoner_name"), d.get("riot_tag_line")
            profile[uid] = f"{name}#{tag}" if name and tag else None
        riot = profile.get(uid)
        if not riot:
            continue
        haeufigste = max(e["pos"], key=e["pos"].get) if e["pos"] else None
        kader.setdefault(team, {})[anzeige] = {
            "riotId": riot, "rolle": POSITION_LIGA.get(haeufigste, ""),
            "verifiziert": False, "quelle": "partie"}
        neu += 1
        print(f"    + {team}: {anzeige} ({riot}) aus den Partien")
    ppfad.write_text(json.dumps(profile, ensure_ascii=False, indent=1), encoding="utf-8")
    if neu:
        pfad.write_text(json.dumps(kader, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  Riot-IDs aus Partien: {neu} Spieler ohne Vereinsangabe ergaenzt -> data/liga/riot-ids.json")


def stats_pfad(eintrag):
    """Wo die Spieldaten einer Partie liegen.

    Freundschaftsspiele stehen unter /matches/<id>/stats/, Ligaspiele unter
    /saisons/matches/<begegnung>/stats/?partie=N. Turniere
    laufen ueber einen eigenen Zweig: dort zeigt ziel_stats auf die Frontend-
    Adresse /tournaments/<nr>/matches/<schedule>/stats?partie=N, die API dazu
    heisst /tournaments/schedules/<schedule>/stats/. Eine Serie teilt sich
    dabei eine schedule-Nummer, die einzelnen Spiele unterscheidet partie."""
    ziel = eintrag.get("ziel_stats") or ""
    # Ligaspiele (seit Saisonstart Herbst 2026, modus "liga"): die Seite
    # verlinkt /ligen/begegnungen/<begegnung>/stats?partie=N, die API dazu
    # heisst /saisons/matches/<begegnung>/stats/?partie=N (gefunden im
    # Frontend-Modul seasons-*.js, 18.10.2026). Vorher fragte das Skript
    # /matches/<id>/stats/ ab - die Liga antwortete "Match nicht gefunden",
    # und die drei ersten Ligaspiele galten als "ohne Spieldaten".
    if "/ligen/begegnungen/" in ziel:
        pfad, _, abfrage = ziel.partition("?")
        teile = [t for t in pfad.split("/") if t]
        begegnung = teile[teile.index("begegnungen") + 1]
        return (f"/saisons/matches/{begegnung}/stats/"
                + (f"?{abfrage}" if abfrage else ""))
    if "/tournaments/" in ziel:
        pfad, _, abfrage = ziel.partition("?")
        teile = [t for t in pfad.split("/") if t]
        # .../matches/<schedule>/stats -> der Teil vor "stats"
        if "stats" in teile:
            schedule = teile[teile.index("stats") - 1]
            return (f"/tournaments/schedules/{schedule}/stats/"
                    + (f"?{abfrage}" if abfrage else ""))
    return f"/matches/{eintrag['id']}/stats/"


def abrufen(anfrage, timeout, versuche=3):
    """Ein JSON-Abruf mit Wiederholung bei Verbindungsfehlern.

    Am 13.10.2026 brach der Partienabruf zweimal mit "SSL: DECRYPTION_FAILED_
    OR_BAD_RECORD_MAC" ab - eine abgerissene Verbindung, kein Fehler im
    Zugang (die Riot-IDs kamen im selben Lauf an). Vorher beendete ein
    einziger solcher Abriss die ganze Partienliste. HTTP-Fehler (401, 404)
    werden NICHT wiederholt: die sagen etwas ueber den Zugang oder die Partie."""
    for versuch in range(1, versuche + 1):
        try:
            with urllib.request.urlopen(anfrage, timeout=timeout) as antwort:
                return json.loads(antwort.read().decode("utf-8"))
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, OSError):
            if versuch == versuche:
                raise
            time.sleep(2 * versuch)


def spiele_liste(kopf):
    """Die Partienliste holen - alle Seiten, nur die eigene Liga.

    Die Liste blaettert (30 je Seite) und zeigt alle Regionen, auch fremde.
    Beides zusammen hiess frueher: nur die juengsten 30 Partien kamen an, und
    die haetten Spiele fremder Vereine mitgebracht. Darum jede Seite holen und
    auf die Mannschaften eingrenzen, die auch in der Statistik stehen."""
    try:
        unsere = {m["name"] for m in hole("/")["mannschaften"]["liste"]}
    except (urllib.error.URLError, OSError, ValueError, KeyError):
        unsere = set()

    alle, seite, seiten = [], 1, 1
    while seite <= seiten:
        try:
            anfrage = urllib.request.Request(
                f"{API}{SPIELE_PFAD}?seite={seite}",
                headers={"User-Agent": "Draftboard/1.0", **kopf})
            time.sleep(PAUSE)
            block = abrufen(anfrage, 60)
        except urllib.error.HTTPError as fehler:
            print("Das Token wird abgelehnt (401). Abgelaufen? Neu kopieren."
                  if fehler.code == 401 else f"Fehlgeschlagen: {fehler}")
            return []
        except (urllib.error.URLError, OSError, ValueError) as fehler:
            print("Fehlgeschlagen:", fehler)
            return []
        alle += block.get("eintraege") or []
        seiten = block.get("seiten") or 1
        seite += 1

    if not unsere:
        return alle
    eigene = [e for e in alle
              if {e.get("seite_a"), e.get("seite_b")} <= unsere]
    if len(alle) != len(eigene):
        print(f"  Partienliste: {len(alle)} Eintraege auf {seiten} Seiten, "
              f"{len(eigene)} davon aus eurer Liga")
    return eigene


def hole_spiele(nur_uebernehmen=False):
    """Die einzelnen Partien holen und nach games.json uebernehmen.

    Picks, Bans, Aufstellung und Ergebnis liegen hinter dem Login. Ohne Zugang
    wird der zuletzt gesicherte Stand aus data/liga/partien-roh.json benutzt -
    das Uebernehmen geht also auch spaeter noch, wenn der Schluessel laengst
    abgelaufen ist."""
    cache = ZIEL / "partien-roh.json"
    partien = []
    kopf = erneuern(zugang())
    riot_ids_holen(kopf)

    if not nur_uebernehmen and kopf:
        liste = spiele_liste(kopf)

        ohne_daten = 0
        for i, e in enumerate(liste, 1):
            try:
                anfrage = urllib.request.Request(
                    API + stats_pfad(e),
                    headers={"User-Agent": "Draftboard/1.0", **kopf})
                time.sleep(PAUSE)
                roh = abrufen(anfrage, 45)
                partien.append({"liste": ohne_wappen(e), "stats": ohne_wappen(roh)})
            except urllib.error.HTTPError as fehler:
                # 404 heisst: zu dieser Partie wurden nie Riot-Daten hinterlegt.
                ohne_daten += 1 if fehler.code == 404 else 0
            except (urllib.error.URLError, OSError, ValueError):
                ohne_daten += 1
        if partien:
            ZIEL.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(partien, ensure_ascii=False), encoding="utf-8")
            print(f"{len(partien)} von {len(liste)} Partien geholt "
                  f"({ohne_daten} ohne hinterlegte Spieldaten) -> {cache.relative_to(ROOT)}")
            riot_ids_aus_partien(kopf, partien)
    elif not kopf and not nur_uebernehmen:
        print("Keine Anmeldung gefunden. So kommst du daran - ohne Riot-Passwort:")
        print("  1. Auf leagueofregions.com anmelden (wie immer ueber Riot).")
        print("  2. F12 -> Reiter Netzwerk -> einen Aufruf an /api/ anklicken.")
        print("  3. Bei den Anfrage-Kopfzeilen die Zeile 'Cookie:' suchen,")
        print("     den ganzen Wert kopieren und in " + TOKEN_DATEI.name + " speichern.")
        print()
        print("WICHTIG: Das ist ein Zugangsschluessel. Nur in diese Datei, nie")
        print("in einen Chat, nie als Screenshot. Die Datei steht in .gitignore.")

    if not partien:
        if not cache.exists():
            return 1
        partien = json.loads(cache.read_text(encoding="utf-8"))
        print(f"Benutze den gesicherten Stand: {len(partien)} Partien")

    icons = {}
    for datei in sorted((ROOT / "data" / "raw").glob("*.json")):
        icons.update({v: k for k, v in
                      json.loads(datei.read_text(encoding="utf-8")).get("icons", {}).items()})
    return in_games_schreiben(partien, champion_namen(), icons)


def ohne_wappen(o):
    """Vereinswappen stecken als Base64 in der Antwort - die blaehen nur auf."""
    if isinstance(o, dict):
        return {k: ohne_wappen(v) for k, v in o.items()
                if not (isinstance(v, str) and v.startswith("data:image"))}
    if isinstance(o, list):
        return [ohne_wappen(x) for x in o]
    return o


def champion_namen():
    """Championnummer -> Riot-Name. Die Liga bannt mit Nummern.

    Die Praesenzliste der Liga kennt nur Champions, die auch vorkamen - fuer
    einen Ban wie Nummer 50 stuende dort nichts. Deshalb zuerst Riots eigene
    Liste, einmal geholt und gespeichert."""
    cache = ZIEL / "champion-ids.json"
    if cache.exists():
        return {int(k): v for k, v in
                json.loads(cache.read_text(encoding="utf-8")).items()}
    nummern = {}
    try:
        stand = json.loads(urllib.request.urlopen(
            "https://ddragon.leagueoflegends.com/api/versions.json",
            timeout=30).read().decode("utf-8"))[0]
        daten = json.loads(urllib.request.urlopen(
            f"https://ddragon.leagueoflegends.com/cdn/{stand}/data/en_US/champion.json",
            timeout=30).read().decode("utf-8"))
        nummern = {int(c["key"]): name for name, c in (daten.get("data") or {}).items()}
    except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError):
        pass
    if not nummern:                      # Notnagel: was die Liga selbst kennt
        try:
            for e in hole("/").get("praesenz", {}).get("liste") or []:
                if e.get("champion_id") and e.get("name"):
                    nummern[e["champion_id"]] = e["name"]
        except (urllib.error.URLError, OSError, ValueError):
            pass
    if nummern:
        ZIEL.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({str(k): v for k, v in nummern.items()},
                                    ensure_ascii=False), encoding="utf-8")
    return nummern


def anzeige_name(riot_name, icons):
    """Riot schreibt DrMundo, das Board Dr. Mundo."""
    return icons.get(riot_name, riot_name)


def unsere_namen():
    """Liga-Mannschaftsnummer -> unser Teamname aus teams.json."""
    roster = json.loads((ROOT / "teams.json").read_text(encoding="utf-8"))
    return {t["ligaTeamId"]: t["team"] for t in roster if t.get("ligaTeamId")}


def partie_umbauen(eintrag, nummern, icons, teams):
    """Eine Partie der Liga in die Form von games.json bringen."""
    stats = eintrag["stats"]
    liste = eintrag["liste"]
    seiten = {t["red_or_blue_team"]: t for t in stats.get("game_match_team") or []}
    if len(seiten) != 2:
        return None

    def name_von(seite):
        t = seiten[seite]
        # Drei Formen: Turnierpartien haengen die Mannschaft als Objekt an
        # (team = {id, name}), Freundschaftsspiele nennen sie flach als
        # lor_team_*, Ligaspiele (seit 18.10.2026) als team = Nummer plus
        # team_name. Vorher brach der Umbau bei Ligaspielen ab ("'int' object
        # has no attribute 'get'").
        roh = t.get("team")
        verschachtelt = roh if isinstance(roh, dict) else {}
        nummer = (t.get("lor_team_id") or verschachtelt.get("id")
                  or (roh if isinstance(roh, int) else None))
        return (teams.get(nummer) or t.get("lor_team_name") or t.get("team_name")
                or verschachtelt.get("name") or "?")

    blau, rot = name_von(100), name_von(200)
    sieger = next((name_von(s) for s, t in seiten.items() if t.get("win")), None)

    def zahl(wert):
        """Fehlende Werte bleiben None - 0 waere eine Behauptung."""
        return wert if isinstance(wert, (int, float)) else None

    picks, bans = {blau: [], rot: []}, {blau: [], rot: []}
    for m in stats.get("game_match_participant") or []:
        ziel = blau if m.get("team_id") == 100 else rot
        nahkampf = zahl(m.get("total_minions_killed"))
        neutral = zahl(m.get("neutral_minions_killed"))
        picks[ziel].append({
            "role": m.get("team_position") or m.get("individual_position") or "UNKNOWN",
            "champ": anzeige_name(m.get("champion_name") or "", icons),
            "player": m.get("anzeige_name") or m.get("username") or "",
            # Die Zahlen der Partie. Sie stehen nur bei Partien aus der Liga -
            # von Hand eingetragene Spiele haben sie nicht.
            "k": zahl(m.get("kills")), "d": zahl(m.get("deaths")),
            "a": zahl(m.get("assists")),
            "cs": None if nahkampf is None and neutral is None
                  else (nahkampf or 0) + (neutral or 0),
            "gold": zahl(m.get("gold_earned")),
            "dmg": zahl(m.get("total_damage_dealt_to_champions")),
            "taken": zahl(m.get("total_damage_taken")),
            "vs": zahl(m.get("vision_score")),
            "lvl": zahl(m.get("champ_level")),
        })
    for seite, t in seiten.items():
        ziel = blau if seite == 100 else rot
        # Auch Bans auf die Anzeigenamen des Boards bringen, sonst stuende
        # dort DrMundo statt Dr. Mundo und das Bild fehlte.
        bans[ziel] = [anzeige_name(nummern.get(b, str(b)), icons)
                      for b in (t.get("bans") or []) if b and b > 0]

    # Mannschaftswerte je Seite: Objekte und die beiden ersten Ereignisse.
    teamwerte = {}
    for seite, t in seiten.items():
        ziel = blau if seite == 100 else rot
        teamwerte[ziel] = {
            "tuerme": zahl(t.get("tower_kills")),
            "drachen": zahl(t.get("dragon_kills")),
            "barone": zahl(t.get("baron_kills")),
            "herolde": zahl(t.get("rift_herald_kills")),
            "inhibitoren": zahl(t.get("inhibitor_kills")),
            "firstBlood": bool(t.get("first_blood")),
            "firstTower": bool(t.get("first_tower")),
        }

    # Auszeichnungen haengen an der Teilnehmernummer - auf den Spielernamen
    # aufloesen, sonst steht dort nur eine Zahl.
    nach_nummer = {m.get("participant_id"): m
                   for m in stats.get("game_match_participant") or []}
    auszeichnungen = []
    for a in stats.get("auszeichnungen") or []:
        m = nach_nummer.get(a.get("participant_id"))
        if not m:
            continue
        auszeichnungen.append({
            "name": a.get("name") or a.get("schluessel") or "",
            "was": a.get("beschreibung") or "",
            "wer": m.get("anzeige_name") or m.get("username") or "",
            "champ": anzeige_name(m.get("champion_name") or "", icons),
        })

    titel = (liste.get("titel") or "").replace("·", "-")
    teil, _, nummer = titel.rpartition("Spiel")
    datum = (liste.get("zeitpunkt") or "")[:10]
    tag = f"{datum[8:10]}.{datum[5:7]}.{datum[0:4]}" if len(datum) == 10 else datum
    # Blau und Rot wechseln zwischen den Spielen einer Serie - der Serienname
    # muss deshalb aus einer festen Reihenfolge kommen, sonst zerfaellt eine
    # BO3 in drei Einzelserien.
    paarung = " vs ".join(sorted([blau, rot]))
    serie = f"{paarung} - {(teil or titel).strip(' -')} ({tag})"
    return {
        "series": serie,
        "game": int(nummer.strip()) if nummer.strip().isdigit() else 1,
        "format": "normal",
        "date": datum,
        "matchId": (stats.get("game_match") or {}).get("match_id"),
        "blue": blau,
        "red": rot,
        "winner": sieger,
        "picks": picks,
        "bans": bans,
        "modus": liste.get("modus"),
        "draftArt": (liste.get("serie") or {}).get("draft_art"),
        "time": liste.get("zeitpunkt") or "",
        "dauer": zahl((stats.get("game_match") or {}).get("game_duration")),
        "teamStats": teamwerte,
        "auszeichnungen": auszeichnungen,
    }


def schluessel(spiel):
    """Zwei Eintraege meinen dieselbe Partie, wenn die Riot-Nummer passt -
    sonst bei gleichem Datum, gleicher Paarung und gleicher Spielnummer."""
    if spiel.get("matchId"):
        return ("riot", spiel["matchId"])
    paarung = tuple(sorted([spiel.get("blue") or "", spiel.get("red") or ""]))
    return ("datum", spiel.get("date"), paarung, spiel.get("game"))


def fearless_erkennen(neue):
    """Fearless erkennen. Steht die Draftart in der Serie, gilt sie; sonst der
    alte Schluss: wiederholt sich in einer Serie kein Champion, war es aller
    Wahrscheinlichkeit nach Fearless."""
    offen = []
    for s in neue:
        art = s.pop("draftArt", None)
        if art:
            s["format"] = "fearless" if "fearless" in art else "normal"
        else:
            offen.append(s)
    neue = offen

    nach_serie = {}
    for s in neue:
        nach_serie.setdefault(s["series"], []).append(s)
    for serie, spiele in nach_serie.items():
        if len(spiele) < 2:
            continue
        alle = [p["champ"] for s in spiele for liste in s["picks"].values() for p in liste]
        if len(alle) == len(set(alle)):
            for s in spiele:
                s["format"] = "fearless"


def nummern_entwirren(neue):
    """Zwei Freundschaftsspiele am selben Tag heissen beide nur
    "Freundschaftsspiel" und bekommen darum beide die Spielnummer 1. Stossen
    Nummern in einer Serie zusammen, wird nach Uhrzeit durchgezaehlt."""
    nach_serie = {}
    for s in neue:
        nach_serie.setdefault(s["series"], []).append(s)
    for spiele in nach_serie.values():
        if len(spiele) == len({s["game"] for s in spiele}):
            continue
        for nr, s in enumerate(sorted(spiele, key=lambda x: x.get("time") or ""), 1):
            s["game"] = nr


def ergaenze(alt, neu):
    """Fehlende Felder von *neu* nach *alt* uebernehmen. Was in *alt* schon
    steht, bleibt unberuehrt - auch ein von Hand korrigierter Wert."""
    if not isinstance(alt, dict) or not isinstance(neu, dict):
        return False
    geaendert = False
    for name, wert in neu.items():
        if name not in ("picks", "bans") and name not in alt and wert is not None:
            alt[name] = wert
            geaendert = True
    # Die Zahlen haengen am einzelnen Pick - und zwar an dem mit demselben
    # Champion, denn die Reihenfolge der Liste muss nicht uebereinstimmen.
    for mannschaft, liste in (neu.get("picks") or {}).items():
        vorhanden = (alt.get("picks") or {}).get(mannschaft)
        if not isinstance(vorhanden, list):
            continue
        nach_champ = {}
        for eintrag in vorhanden:
            if isinstance(eintrag, dict):
                nach_champ.setdefault(eintrag.get("champ"), eintrag)
        for eintrag in liste:
            ziel = nach_champ.get(eintrag.get("champ"))
            if ziel is None:
                continue
            for name, wert in eintrag.items():
                if name not in ziel and wert is not None:
                    ziel[name] = wert
                    geaendert = True
    return geaendert


def in_games_schreiben(partien, nummern, icons, trocken=False):
    """Die geholten Partien nach games.json uebernehmen - ohne Vorhandenes
    anzufassen. Eigene Eintragungen bleiben also, wie sie sind."""
    teams = unsere_namen()
    umgebaut = [p for p in (partie_umbauen(e, nummern, icons, teams) for e in partien) if p]
    fearless_erkennen(umgebaut)
    nummern_entwirren(umgebaut)

    pfad = ROOT / "games.json"
    vorhanden = json.loads(pfad.read_text(encoding="utf-8")) if pfad.exists() else []
    bekannt = {schluessel(s) for s in vorhanden}

    nach_schluessel = {schluessel(s): s for s in vorhanden}

    neu, uebersprungen, ergaenzt = [], [], 0
    for spiel in umgebaut:
        modus = spiel.pop("modus", None)
        if schluessel(spiel) in bekannt:
            uebersprungen.append(spiel)
            # Vorhandenes bleibt, wie es ist - aber was noch gar nicht
            # drinsteht, darf nachgetragen werden. So kommen neue Felder auch
            # an Partien, die schon laenger in games.json liegen, ohne dass
            # eine Korrektur von Hand ueberschrieben wird.
            if ergaenze(nach_schluessel.get(schluessel(spiel)), spiel):
                ergaenzt += 1
            continue
        bekannt.add(schluessel(spiel))
        neu.append(spiel)

    print(f"  {len(umgebaut)} Partien umgebaut: {len(neu)} neu, "
          f"{len(uebersprungen)} schon in games.json"
          + (f", davon {ergaenzt} um fehlende Felder ergaenzt" if ergaenzt else ""))
    for s in neu:
        gewinner = s["winner"] or "offen"
        print(f"    + {s['date']} {s['series'][:56]:56} Spiel {s['game']} "
              f"({s['format']}, Sieger {gewinner})")
    # Auch ohne neue Partie schreiben, wenn an vorhandenen etwas nachgetragen
    # wurde - sonst gingen die ergaenzten Felder beim Beenden verloren.
    if trocken or (not neu and not ergaenzt):
        return 0
    zusammen = vorhanden + neu
    zusammen.sort(key=lambda s: (s.get("date") or "", s.get("time") or "",
                                 s.get("series") or "", s.get("game") or 0))
    text = json.dumps(zusammen, ensure_ascii=False, indent=2).replace(chr(13), "")
    pfad.write_text(text + chr(10), encoding="utf-8")
    print(f"  games.json: {len(vorhanden)} -> {len(zusammen)} Spiele"
          + (f", {ergaenzt} ergaenzt" if ergaenzt else ""))
    return 0


def nummer_aus(name):
    """Mannschaftsnummer aus dem Namen: AFC2 -> 2, "SSV Remlingen 2" -> 2."""
    treffer = re.search(r"(\d+)\s*$", name)
    return int(treffer.group(1)) if treffer else 1


def verein_von(team_name, liga_json):
    """Der Verein laut league.json, sonst der Name selbst."""
    pfad = ROOT / "league.json"
    if pfad.exists():
        for verein in json.loads(pfad.read_text(encoding="utf-8")):
            if team_name in (verein.get("teams") or []):
                return verein["club"]
    return re.sub(r"\s*\d+\s*$", "", team_name).strip()


def zuordnen(team, mannschaften):
    """Zu einem Team aus teams.json die Mannschaft der Liga finden.

    Feste Zuordnung schlaegt alles: steht ligaTeamId im Roster, gilt die."""
    if team.get("ligaTeamId"):
        return next((m for m in mannschaften
                     if m["team_id"] == team["ligaTeamId"]), None)

    verein = verein_von(team["team"], mannschaften)
    passend = [m for m in mannschaften if m.get("verein") == verein]
    if not passend:
        # Zweiter Versuch ueber den Namen: "MTV Hattorf" -> "MTV Hattorf I"
        rumpf = re.sub(r"\s*\d+\s*$", "", team["team"]).strip().lower()
        passend = [m for m in mannschaften
                   if m["name"].lower().startswith(rumpf)]
    if not passend:
        return None
    if len(passend) == 1:
        return passend[0]
    # Mehrere Mannschaften eines Vereins: ueber die Nummer im Namen.
    ziffer = nummer_aus(team["team"])
    roemisch = ROEMISCH.get(ziffer)
    genau = [m for m in passend if roemisch and m["name"].endswith(" " + roemisch)]
    if genau:
        return genau[0]
    passend.sort(key=lambda m: m["name"])
    return passend[min(ziffer, len(passend)) - 1]


def team_datei(team_name):
    kurz = "".join(c if c.isalnum() else "-" for c in team_name.lower())
    return ZIEL / (re.sub(r"-+", "-", kurz).strip("-") + ".json")


def holen_und_schreiben(team, mannschaft):
    # Ohne Filter: Freundschafts- UND Ligaspiele. Aufteilen laesst sich das
    # hier nicht - der Mannschafts-Endpunkt wertet modi nicht aus, er liefert
    # mit und ohne Filter dieselben Zahlen. Nur die Gesamtuebersicht kann das.
    daten = hole(f"/mannschaft/{mannschaft['team_id']}/")
    # Der Mannschafts-Endpunkt kappt die Championliste bei sechs je Spieler -
    # Partien gehen dabei verloren. Der Spielerendpunkt liefert sie vollstaendig
    # und obendrein die KDA.
    spieler, rollen, nummern_je_spieler, unvollstaendig = {}, {}, {}, []
    for mitglied in daten.get("kader") or []:
        champions = [[c["name"], c["partien"], c["siege"]]
                     for c in (mitglied.get("champions") or [])]
        try:
            voll = hole(f"/spieler/{mitglied['user_id']}/")
            champions = [[c["name"], c["partien"], c["siege"], c.get("kda")]
                         for c in (voll.get("champions") or [])] or champions
            if sum(c[1] for c in champions) < (voll.get("partien") or 0):
                unvollstaendig.append(mitglied["name"])
        except (urllib.error.URLError, OSError, ValueError):
            unvollstaendig.append(mitglied["name"])
        if champions:
            spieler[mitglied["name"]] = champions
        # Position und Nummer mitnehmen: damit lassen sich Spieler, die nur
        # die Liga kennt, mit Rolle und Profillink ins Board holen.
        rollen[mitglied["name"]] = mitglied.get("rolle") or "UNKNOWN"
        nummern_je_spieler[mitglied["name"]] = mitglied.get("user_id")

    inhalt = {
        "team": team["team"],
        "ligaTeamId": mannschaft["team_id"],
        "ligaName": mannschaft["name"],
        "verein": mannschaft.get("verein"),
        "geholtAm": datetime.date.today().isoformat(),
        "partien": daten.get("partien"),
        "siege": daten.get("siege"),
        "spieler": spieler,
        "rollen": rollen,
        "nummern": nummern_je_spieler,
        "unvollstaendig": unvollstaendig,
        "bans": [{"name": b["name"], "partien": b["partien"], "siege": b["siege"]}
                 for b in (daten.get("banns") or [])],
        "gegner": [{"name": g["name"], "partien": g["partien"], "siege": g["siege"]}
                   for g in (daten.get("gegner") or [])],
        "videos": [{"datum": v.get("datum"), "gegner": (v.get("gegner") or {}).get("name"),
                    "url": v.get("url")} for v in (daten.get("videos") or [])],
    }
    ZIEL.mkdir(parents=True, exist_ok=True)
    ziel = team_datei(team["team"])
    ziel.write_text(json.dumps(inhalt, ensure_ascii=False), encoding="utf-8")
    return ziel, inhalt


def namensschluessel(name):
    """Name -> (Rumpf, Nummer). "SSV Remlingen II" und "SSV Remlingen 2"
    ergeben beide ("ssv remlingen", 2); ohne Zusatz gilt die 1."""
    rein = (name or "").strip()
    roemisch_rueck = {w: z for z, w in ROEMISCH.items()}
    treffer = re.search(r"\s+([IVX]+)\s*$", rein)
    if treffer and treffer.group(1) in roemisch_rueck:
        return rein[:treffer.start()].strip().lower(), roemisch_rueck[treffer.group(1)]
    treffer = re.search(r"\s*(\d+)\s*$", rein)
    if treffer:
        return rein[:treffer.start()].strip().lower(), int(treffer.group(1))
    return rein.lower(), 1


def liga_mannschaften():
    """Alle Mannschaften, die die Liga kennt - aus drei Quellen zusammen.

    Die oeffentliche Statistik kennt nur Mannschaften, die schon gespielt
    haben; die Vereinsansicht kennt auch die neuen. Beides zusammen ist die
    vollstaendige Liste."""
    nach_id, ohne_id = {}, []

    # 1. Das Verzeichnis aus der Vereinsansicht (hat auch Mannschaften ohne
    #    Partie, siehe riot_ids_holen).
    pfad = ZIEL / "mannschaften.json"
    if pfad.exists():
        try:
            for m in json.loads(pfad.read_text(encoding="utf-8")):
                if m.get("ligaTeamId"):
                    nach_id[m["ligaTeamId"]] = dict(m)
                elif m.get("name"):
                    ohne_id.append(dict(m))
        except ValueError:
            pass

    # 2. Die oeffentliche Statistik - maßgeblich fuer die Partienzahl.
    try:
        liste = (hole("/").get("mannschaften") or {}).get("liste") or []
    except (urllib.error.URLError, OSError, ValueError):
        liste = []
    for m in liste:
        eintrag = nach_id.setdefault(m["team_id"],
                                     {"name": m["name"], "ligaTeamId": m["team_id"]})
        eintrag["name"] = m["name"]
        eintrag["partien"] = m.get("partien")
        eintrag["verein"] = eintrag.get("verein") or m.get("verein")

    # 3. Die Kader aus riot-ids.json - dort steht, wie viele Spieler die
    #    Mannschaft hat, auch wenn sie noch nie gespielt hat.
    kader = {}
    rid = ZIEL / "riot-ids.json"
    if rid.exists():
        try:
            kader = json.loads(rid.read_text(encoding="utf-8"))
        except ValueError:
            kader = {}
    bekannt = {m["name"] for m in nach_id.values()} | {m["name"] for m in ohne_id}
    for name in kader:
        if name not in bekannt:
            ohne_id.append({"name": name, "ligaTeamId": None})

    alle = list(nach_id.values()) + ohne_id
    for m in alle:
        m["kader"] = len(kader.get(m["name"]) or {})
    return sorted(alle, key=lambda m: (m.get("name") or ""))


def riot_ids_je_mannschaft():
    """Mannschaftsname der Liga -> Menge ihrer Riot-IDs (kleingeschrieben)."""
    pfad = ZIEL / "riot-ids.json"
    if not pfad.exists():
        return {}
    try:
        roh = json.loads(pfad.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return {name: {(e.get("riotId") or "").lower()
                   for e in eintraege.values() if e.get("riotId")}
            for name, eintraege in roh.items()}


def fehlende_mannschaften():
    """Mannschaften der Liga, die teams.json noch nicht kennt.

    Rueckgabe: (roster, neu, zuzuordnen). "neu" sind echte Neuzugaenge,
    "zuzuordnen" sind die, die es schon gibt - nur unter anderem Namen. Die
    Unterscheidung faellt ueber die Riot-IDs: Namen aehneln sich oder eben
    nicht ("Braunschweig eSports e.V. I" gegen "... B"), die Accounts nicht."""
    roster = json.loads((ROOT / "teams.json").read_text(encoding="utf-8"))
    ids = {t["ligaTeamId"] for t in roster if t.get("ligaTeamId")}
    namen = {(t.get("ligaName") or "").strip().lower() for t in roster}
    schluessel = {namensschluessel(t["team"]) for t in roster}
    schluessel |= {namensschluessel(t["ligaName"]) for t in roster if t.get("ligaName")}

    kader = riot_ids_je_mannschaft()
    roster_ids = []
    for t in roster:
        roster_ids.append((t, {(p.get("riotId") or "").lower()
                               for p in (t.get("players") or []) if p.get("riotId")}))

    neu, zuzuordnen = [], []
    for m in liga_mannschaften():
        if m.get("ligaTeamId") and m["ligaTeamId"] in ids:
            continue
        if (m.get("name") or "").strip().lower() in namen:
            continue
        if namensschluessel(m.get("name")) in schluessel:
            continue
        # Dieselben Accounts heisst: dieselbe Mannschaft, nur anders benannt.
        meine = kader.get(m["name"]) or set()
        treffer = None
        if meine:
            for eintrag, vorhanden in roster_ids:
                gemeinsam = meine & vorhanden
                if gemeinsam and len(gemeinsam) >= max(1, len(meine) // 2):
                    treffer = (eintrag, len(gemeinsam), len(meine))
                    break
        if treffer:
            zuzuordnen.append((m, treffer))
        else:
            neu.append(m)
    return roster, neu, zuzuordnen


def mannschaften_abgleichen(eintragen=False):
    """Neue Mannschaften der Liga anzeigen und auf Wunsch uebernehmen.

    Die Spieler kommen aus riot-ids.json - die Liga gibt die Riot-ID nur in
    der Vereinsansicht heraus, und genau die hat riot_ids_holen gesichert."""
    try:
        roster, fehlend, zuzuordnen = fehlende_mannschaften()
    except (OSError, ValueError) as exc:
        print("teams.json nicht lesbar:", exc)
        return 1

    if zuzuordnen:
        print(f"{len(zuzuordnen)} Mannschaft(en) gibt es schon, nur unter anderem Namen:")
        for m, (eintrag, gemeinsam, gesamt) in zuzuordnen:
            print(f"  {m['name']:32} = {eintrag['team']:28} "
                  f"({gemeinsam} von {gesamt} Riot-IDs gleich)")
        if eintragen:
            for m, (eintrag, _, _) in zuzuordnen:
                eintrag["ligaName"] = m["name"]
                if m.get("ligaTeamId"):
                    eintrag["ligaTeamId"] = m["ligaTeamId"]
            print("  -> als ligaName eingetragen, kein Doppeleintrag.")
        print()

    if not fehlend:
        if zuzuordnen and eintragen:
            pfad = ROOT / "teams.json"
            pfad.write_text(json.dumps(roster, ensure_ascii=False, indent=2).replace(chr(13), "")
                            + chr(10), encoding="utf-8")
            print("teams.json aktualisiert.")
        print("Keine neue Mannschaft - teams.json kennt alle, die die Liga fuehrt.")
        return 0

    kader = {}
    rid = ZIEL / "riot-ids.json"
    if rid.exists():
        try:
            kader = json.loads(rid.read_text(encoding="utf-8"))
        except ValueError:
            kader = {}

    print(f"{len(fehlend)} Mannschaft(en) stehen noch nicht in teams.json:")
    for m in fehlend:
        nummer = m.get("ligaTeamId")
        print(f"  {m['name']:32} id {nummer if nummer else '?':>4}  "
              f"{m.get('partien') or 0:2} Partien  {m.get('kader', 0):2} Spieler im Kader")

    if not eintragen:
        print()
        print("Zum Uebernehmen:  python liga.py --mannschaften --eintragen")
        return 0

    ROLLEN = {"Top": "TOP", "Jungle": "JUNGLE", "Mid": "MIDDLE", "Middle": "MIDDLE",
              "Bot": "BOTTOM", "Bottom": "BOTTOM", "Adc": "BOTTOM",
              "Support": "UTILITY", "Sup": "UTILITY"}

    def rolle_von(wert):
        roh = (wert or "").strip()
        # Die Liga haengt Ersatzspielern ein "_sub" an: "Mid_sub" -> MIDDLE.
        rumpf = roh.split("_")[0]
        return ROLLEN.get(rumpf, ROLLEN.get(rumpf.title(), "UNKNOWN"))

    neu = 0
    for m in fehlend:
        spieler = []
        for anzeige, eintrag in (kader.get(m["name"]) or {}).items():
            spieler.append({
                "label": anzeige,
                "riotId": eintrag.get("riotId"),
                "role": rolle_von(eintrag.get("rolle")),
                # Ersatz steht auf der Bank, nicht in der Startaufstellung.
                **({"bench": True} if "_sub" in (eintrag.get("rolle") or "") else {}),
            })
        roster.append({
            "team": m["name"],
            "region": "euw",
            "ligaTeamId": m.get("ligaTeamId"),
            "ligaName": m["name"],
            "players": spieler,
        })
        neu += 1
        print(f"  + {m['name']} mit {len(spieler)} Spieler(n)")

    pfad = ROOT / "teams.json"
    pfad.write_text(json.dumps(roster, ensure_ascii=False, indent=2).replace(chr(13), "")
                    + chr(10), encoding="utf-8")
    print(f"teams.json: {len(roster) - neu} -> {len(roster)} Mannschaften")
    print("Naechster Schritt: op.gg-Daten holen (Knopf \"Daten holen\" oder "
          "python scrape.py), dann neu bauen.")
    return 0


ROLLEN_LIGA = {"Top": "TOP", "Jungle": "JUNGLE", "Mid": "MIDDLE",
               "Middle": "MIDDLE", "Bot": "BOTTOM", "Bottom": "BOTTOM",
               "ADC": "BOTTOM", "Adc": "BOTTOM", "Support": "UTILITY",
               "Sup": "UTILITY"}


def rolle_der_liga(wert):
    """Ligarolle -> Boardrolle. Leer heisst: die Liga sagt nichts."""
    roh = (wert or "").strip()
    if not roh:
        return None, False
    rumpf = roh.split("_")[0]
    name = ROLLEN_LIGA.get(rumpf) or ROLLEN_LIGA.get(rumpf.title())
    if not name:
        return None, False
    return name, "_sub" in roh


def liganame_von(team, verzeichnis):
    """Wie die Liga diese Mannschaft nennt."""
    if team.get("ligaName"):
        return team["ligaName"]
    nummer = team.get("ligaTeamId")
    return next((m["name"] for m in verzeichnis
                 if m.get("ligaTeamId") == nummer and nummer), None)


def kader_abgleichen(eintragen=False, nur=None, nur_riotid=False, nur_neu=False):
    """Die Kader gegen die Vereinsansicht der Liga pruefen.

    Leitsatz: Eine ausdrueckliche Angabe der Liga gewinnt, eine fehlende
    ueberschreibt nie. Die Liga fuehrt zu vielen Spielern gar keine Rolle -
    ein blinder Abgleich wuerde gepflegte Rollen gegen UNKNOWN tauschen.
    Geloescht wird nie: wer im Roster steht und der Liga unbekannt ist, wird
    nur gemeldet."""
    pfad = ROOT / "teams.json"
    roster = json.loads(pfad.read_text(encoding="utf-8"))
    kader = riot_ids_je_mannschaft_voll()
    verzeichnis = []
    vpfad = ZIEL / "mannschaften.json"
    if vpfad.exists():
        try:
            verzeichnis = json.loads(vpfad.read_text(encoding="utf-8"))
        except ValueError:
            verzeichnis = []

    gesamt = {"umbenannt": 0, "riotid": 0, "neu": 0, "rolle": 0, "bank": 0}
    uebrig = []
    geaendert = False
    befunde = []                       # Riot-ID-Wechsel fuer namenswechsel.json

    for team in roster:
        if nur and team["team"].lower() not in nur:
            continue
        name = liganame_von(team, verzeichnis)
        liga = kader.get(name or "") or {}
        if not liga:
            continue
        nach_id = {}
        for spieler in team.get("players") or []:
            rid = (spieler.get("riotId") or "").strip().lower()
            if rid:
                nach_id[rid] = spieler
        meldungen = []
        liga_ids = {(e.get("riotId") or "").strip().lower() for e in liga.values()}
        gewechselt = set()             # alte IDs, die einen neuen Namen haben

        for anzeige, eintrag in liga.items():
            rid = (eintrag.get("riotId") or "").strip().lower()
            ziel = nach_id.get(rid)
            sollrolle, soll_bank = rolle_der_liga(eintrag.get("rolle"))
            # Riot-ID geaendert: dasselbe Liga-Konto (Anzeigename = Label),
            # die alte ID kennt die Liga nicht mehr. Vorher stand er hier als
            # "+ fehlend" und zugleich als "? nicht in der Liga" - doppelt.
            if ziel is None:
                gleich = next((s for s in team.get("players") or []
                               if (s.get("label") or "").strip().lower() == anzeige.strip().lower()
                               and (s.get("riotId") or "").strip().lower() not in liga_ids), None)
                if gleich is not None:
                    alt = gleich.get("riotId")
                    meldungen.append(f"    ~ {anzeige}: Riot-ID {alt} -> {eintrag.get('riotId')} "
                                     f"(Namenswechsel laut Liga)")
                    gesamt["riotid"] += 1
                    gewechselt.add((alt or "").strip().lower())
                    befunde.append(nw.eintrag(team["team"], gleich.get("label"), alt,
                                              "uebernommen" if eintragen else "liga-hinweis",
                                              eintrag.get("riotId")))
                    if eintragen:
                        gleich["riotId"] = eintrag.get("riotId")
                        geaendert = True
                    continue
            # --riotids: nur Namenswechsel uebernehmen; neue Spieler, Rollen
            # und Bank bleiben Entscheidung des Nutzers (python liga.py --kader).
            if nur_riotid:
                continue
            if ziel is None:
                meldungen.append(f"    + {anzeige} ({eintrag.get('riotId')})"
                                 + (f" als {sollrolle}" if sollrolle else ""))
                gesamt["neu"] += 1
                if eintragen:
                    neuer = {"label": anzeige, "riotId": eintrag.get("riotId"),
                             "role": sollrolle or "UNKNOWN"}
                    if soll_bank:
                        neuer["bench"] = True
                    team.setdefault("players", []).append(neuer)
                    geaendert = True
                continue

            # --neue: nur fehlende Spieler eintragen; Umbenennung, Rolle und
            # Bank bestehender Spieler bleiben unangetastet.
            if nur_neu:
                continue

            if ziel.get("label") != anzeige:
                meldungen.append(f"    ~ {ziel.get('label')} heisst in der Liga "
                                 f"{anzeige}")
                gesamt["umbenannt"] += 1
                if eintragen:
                    ziel["label"] = anzeige
                    geaendert = True

            # Nur eine ausdrueckliche Ligaangabe darf etwas aendern.
            if sollrolle and ziel.get("role") != sollrolle:
                meldungen.append(f"    > {anzeige}: Rolle {ziel.get('role')} "
                                 f"-> {sollrolle}")
                gesamt["rolle"] += 1
                if eintragen:
                    ziel["role"] = sollrolle
                    geaendert = True
            if sollrolle and bool(ziel.get("bench")) != soll_bank:
                wohin = "Bank" if soll_bank else "Startaufstellung"
                meldungen.append(f"    > {anzeige}: -> {wohin}")
                gesamt["bank"] += 1
                if eintragen:
                    if soll_bank:
                        ziel["bench"] = True
                    else:
                        ziel.pop("bench", None)
                    geaendert = True

        for rid, spieler in nach_id.items():
            if rid not in liga_ids and rid not in gewechselt:
                uebrig.append((team["team"], spieler.get("label"),
                               spieler.get("riotId")))

        if meldungen:
            print(f"  {team['team']}")
            for m in meldungen:
                print(m)

    print()
    print(f"{gesamt['neu']} fehlend, {gesamt['umbenannt']} umbenannt, "
          f"{gesamt['riotid']} Riot-ID gewechselt, "
          f"{gesamt['rolle']} Rollen, {gesamt['bank']} Bank/Start")
    if befunde:
        # Fuers Board: steht als Hinweis, bis ein Scrape ihn bestaetigt.
        nw.schreiben(nw.zusammenfuehren(nw.lesen(), befunde))
    if uebrig:
        print(f"{len(uebrig)} Spieler stehen im Roster, aber nicht in der Liga "
              f"(wird NIE automatisch geloescht):")
        for team, label, rid in uebrig:
            print(f"    ? {team}: {label} ({rid})")

    if not eintragen:
        if any(gesamt.values()):
            print()
            print("Zum Uebernehmen:  python liga.py --kader --eintragen")
        return 0
    if nur_riotid and not gesamt["riotid"]:
        print("Keine Riot-ID gewechselt.")

    if geaendert:
        pfad.write_text(json.dumps(roster, ensure_ascii=False, indent=2)
                        .replace(chr(13), "") + chr(10), encoding="utf-8")
        print("teams.json aktualisiert.")
    else:
        print("Nichts zu aendern.")
    return 0


def riot_ids_je_mannschaft_voll():
    """Mannschaftsname -> {Anzeigename: {riotId, rolle, verifiziert}}."""
    pfad = ZIEL / "riot-ids.json"
    if not pfad.exists():
        return {}
    try:
        return json.loads(pfad.read_text(encoding="utf-8"))
    except ValueError:
        return {}


def merken(team_name, liga_id):
    """Die gefundene Zuordnung in teams.json festhalten, damit sie stabil ist."""
    pfad = ROOT / "teams.json"
    roster = json.loads(pfad.read_text(encoding="utf-8"))
    geaendert = False
    for eintrag in roster:
        if eintrag["team"] == team_name and eintrag.get("ligaTeamId") != liga_id:
            eintrag["ligaTeamId"] = liga_id
            geaendert = True
    if geaendert:
        pfad.write_text(json.dumps(roster, ensure_ascii=False, indent=2).replace(chr(13), "") + chr(10),
                        encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="Turnierzahlen der Liga holen")
    parser.add_argument("teams", nargs="*", help="Teamnamen (leer = alle)")
    parser.add_argument("--liste", action="store_true",
                        help="nur zeigen, welche Mannschaften die Liga kennt")
    parser.add_argument("--spiele", action="store_true",
                        help="die einzelnen Partien holen und nach games.json "
                             "uebernehmen (braucht liga-token.txt)")
    parser.add_argument("--uebernehmen", action="store_true",
                        help="nur den gesicherten Stand nach games.json uebernehmen")
    parser.add_argument("--mannschaften", action="store_true",
                        help="zeigen, welche Mannschaften der Liga noch nicht "
                             "in teams.json stehen")
    parser.add_argument("--kader", action="store_true",
                        help="die Kader gegen die Liga pruefen: fehlende "
                             "Spieler, Umbenennungen, Rollen, Bank")
    parser.add_argument("--riotids", action="store_true",
                        help="nur Namenswechsel uebernehmen: fuehrt die Liga ein "
                             "Liga-Konto unter neuer Riot-ID, wird sie in teams.json "
                             "umgestellt (laeuft bei \"Liga-Daten holen\" mit)")
    parser.add_argument("--neue", action="store_true",
                        help="nur Spieler eintragen, die die Liga fuehrt und teams.json "
                             "noch nicht kennt - ohne Rollen- oder Bankaenderungen")
    parser.add_argument("--eintragen", action="store_true",
                        help="zusammen mit --mannschaften oder --kader: die "
                             "Abweichungen in teams.json schreiben")
    args = parser.parse_args()

    if args.mannschaften:
        return mannschaften_abgleichen(eintragen=args.eintragen)

    if args.kader:
        nur = {t.lower() for t in args.teams} if args.teams else None
        return kader_abgleichen(eintragen=args.eintragen, nur=nur)

    if args.neue:
        nur = {t.lower() for t in args.teams} if args.teams else None
        return kader_abgleichen(eintragen=True, nur=nur, nur_neu=True)

    if args.riotids:
        nur = {t.lower() for t in args.teams} if args.teams else None
        return kader_abgleichen(eintragen=True, nur=nur, nur_riotid=True)

    if args.spiele or args.uebernehmen:
        return hole_spiele(nur_uebernehmen=args.uebernehmen)

    try:
        gesamt = hole("/")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        print("Liga nicht erreichbar:", exc)
        return 1
    mannschaften = gesamt.get("mannschaften", {}).get("liste") or []
    try:
        liga_partien = hole("/" + NUR_LIGA)["uebersicht"]["partien"]
    except (urllib.error.URLError, OSError, ValueError, KeyError):
        liga_partien = 0
    gesamt_partien = gesamt["uebersicht"]["partien"]
    print(f"Liga: {gesamt_partien} Partien gesamt "
          f"({liga_partien} Liga, {gesamt_partien - liga_partien} Freundschaft), "
          f"{len(mannschaften)} Mannschaften")
    print("Je Mannschaft werden immer alle Partien geholt - Freundschaftsspiele "
          "und Ligaspiele zusammen.")

    if args.liste:
        for m in sorted(mannschaften, key=lambda m: m["name"]):
            print(f"  id {m['team_id']:3}  {m['name']:30} {m['partien']:2} Partien")
        return 0

    # Die ligaweiten Zahlen mitsichern: Meta, Seitenvergleich, Rekorde.
    ZIEL.mkdir(parents=True, exist_ok=True)
    gesamt["geholtAm"] = datetime.date.today().isoformat()
    gesamt["partienLiga"] = liga_partien
    try:
        gesamt["rekorde"] = hole("/rekorde/").get("rekorde")
    except (urllib.error.URLError, OSError, ValueError):
        pass
    (ZIEL / "gesamt.json").write_text(json.dumps(gesamt, ensure_ascii=False),
                                      encoding="utf-8")
    print(f"  Gesamtstatistik gesichert -> data/liga/gesamt.json")

    roster = json.loads((ROOT / "teams.json").read_text(encoding="utf-8"))
    wunsch = {a.lower() for a in args.teams}
    offen = []
    for team in roster:
        if wunsch and team["team"].lower() not in wunsch:
            continue
        mannschaft = zuordnen(team, mannschaften)
        if not mannschaft:
            offen.append(team["team"])
            continue
        try:
            ziel, inhalt = holen_und_schreiben(team, mannschaft)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            print(f"  ! {team['team']}: {exc}")
            continue
        merken(team["team"], mannschaft["team_id"])
        zeilen = sum(len(c) for c in inhalt["spieler"].values())
        luecke = inhalt.get("unvollstaendig")
        print(f"  {team['team']:28} <- {inhalt['ligaName']:30} "
              f"{inhalt['partien']} Partien, {len(inhalt['spieler'])} Spieler, "
              f"{zeilen} Championzeilen -> {ziel.relative_to(ROOT)}"
              + (f"  ! unvollstaendig: {', '.join(luecke)}" if luecke else ""))

    for name in offen:
        print(f"  ! {name}: keine Mannschaft in der Liga gefunden "
              f"(ligaTeamId in teams.json setzen, siehe python liga.py --liste)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
