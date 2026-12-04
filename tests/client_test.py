"""Champ Select aus dem Client lesen (client.py) - ohne Client, mit Fixtures.

    python -I tests/client_test.py
"""
import json
import pathlib
import sys

WURZEL = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WURZEL))
import client  # noqa: E402

fehler = []


def pruefe(bedingung, text):
    print(("  ok    " if bedingung else "  FEHLER ") + text)
    if not bedingung:
        fehler.append(text)


def fixture(name):
    return client.Client(WURZEL / "tests" / "fixtures" / name).stand()


def solo():
    s = fixture("client-solo.json")
    pruefe(s["modus"] == "solo" and s["seite"] == "blue", "Ranked: Solo, blaue Seite " + str((s["modus"], s["seite"])))
    pruefe(s["bans"]["eigen"] == ["Yasuo", "Zed", "Thresh", "Jinx"], "eigene Bans in Reihenfolge, ohne Leer-Ban")
    pruefe(s["bans"]["gegner"] == ["Ahri", "Orianna", "Kai'Sa", "Nautilus", "Lee Sin"], "Gegnerbans in Reihenfolge")
    pruefe(s["gegner"] == ["Renekton", "Graves"], "nur gelockte Gegnerpicks, Sylas-Hover fehlt " + str(s["gegner"]))
    e = {z["zelle"]: z for z in s["eigen"]}
    pruefe(e[0]["champ"] == "Aatrox" and e[0]["rolle"] == "TOP", "gelockter Top-Pick mit Rolle")
    pruefe(e[1]["champ"] is None and e[1]["hover"] == "Vi" and e[1]["rolle"] == "JUNGLE",
           "mein Hover ist kein Pick")
    pruefe(e[1]["riotId"] == "HartzFor#EUW" and e[0]["riotId"] is None, "Riot-ID nur, wenn der Client sie nennt")
    pruefe(e[2]["hover"] == "Ahri", "Pick-Absicht als Hover")
    pruefe(s["ich"] == 1, "eigene Zelle")


def team():
    s = fixture("client-team.json")
    pruefe(s["modus"] == "team" and s["seite"] == "red", "Custom: Team-Draft, rote Seite " + str((s["modus"], s["seite"])))
    pruefe(s["bans"] == {"eigen": ["Yasuo", "Orianna"], "gegner": ["Ahri", "Zed"]}, "Bans je Seite " + str(s["bans"]))
    pruefe(s["gegner"] == ["Vi"], "Jhin noch nicht gelockt")
    pruefe([z["champ"] for z in s["eigen"]][:2] == ["K'Sante", "Lee Sin"], "eigene gelockte Picks")
    pruefe(all(z["rolle"] is None for z in s["eigen"]), "Custom: keine Positionen")
    pruefe(s["eigen"][2]["riotId"] == "Kästja#ATZE", "Riot-ID mit Umlaut")


def ausserhalb():
    s = client.lesen({"phase": "Lobby"}, None, {})
    pruefe(s == {"verbunden": True, "phase": "Lobby"}, "ausserhalb des Champ Select nur die Phase")
    s = client.lesen(None, None, {})
    pruefe(s["verbunden"] and s["phase"] == "None", "ohne Gameflow kein Absturz")


def schluessel_bleibt_drin():
    """Der Zugangsschluessel taucht in keiner Antwort auf - auch nicht im Fehlerfall."""
    c = client.Client()
    c._zugang = (1, "GEHEIM-schluessel-123")
    c._namen = {1: "X"}

    def kaputt(pfad):
        raise RuntimeError("https://riot:GEHEIM-schluessel-123@127.0.0.1:1" + pfad)
    c._hole = kaputt
    antwort = json.dumps(c.stand())
    pruefe("GEHEIM" not in antwort and json.loads(antwort)["verbunden"] is False,
           "Schluessel nicht in der Antwort, Verbindung gilt als weg")
    pruefe(c._zugang is None, "nach einem Fehler wird neu gesucht")


def main():
    solo()
    team()
    ausserhalb()
    schluessel_bleibt_drin()
    print("client:", "OK" if not fehler else f"{len(fehler)} Fehler")
    return 1 if fehler else 0


if __name__ == "__main__":
    sys.exit(main())
