"""Champ Select aus dem Client im Board - mit Fixtures statt Client.

    python tests/ui_client.py

Startet serve.py auf einem eigenen Port mit --client-fixture. Die Fixture
wird waehrend des Tests umgeschrieben: erst Ranked (Solo Queue), dann die
Lobby, dann ein Turnier-Draft (Team-Draft, wir rot). Frisches
Browserprofil; draftplan.json und games.json bleiben unberuehrt.
"""
import json
import pathlib
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright

WURZEL = pathlib.Path(__file__).resolve().parent.parent
FIX = WURZEL / "tests" / "fixtures"
PORT = 8771
URL = f"http://127.0.0.1:{PORT}/"
fehler = []


def pruefe(bedingung, text):
    print(("  ok    " if bedingung else "  FEHLER ") + text)
    if not bedingung:
        fehler.append(text)


def werte(p, praefix):
    return p.evaluate("""(pre) => [0,1,2,3,4].map((i) => {
      const e = document.querySelector('input[name="' + pre + i + '"]'); return e ? e.value : null; })""", praefix)


def main():
    ordner = tempfile.mkdtemp()
    stand = pathlib.Path(ordner) / "client.json"
    stand.write_text((FIX / "client-solo.json").read_text(encoding="utf-8"), encoding="utf-8")
    server = subprocess.Popen([sys.executable, str(WURZEL / "serve.py"), "--no-open", "--port", str(PORT),
                               "--client-fixture", str(stand)], cwd=WURZEL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(240):
            try:
                urllib.request.urlopen(URL + "api/status", timeout=1)
                break
            except OSError:
                time.sleep(0.5)
        api = json.loads(urllib.request.urlopen(URL + "api/client").read())
        pruefe(api.get("modus") == "solo" and "riot" not in json.dumps(api).lower().replace("riotid", ""),
               "api/client liefert den Stand, ohne Zugang")

        with sync_playwright() as pw:
            b = pw.chromium.launch()
            p = b.new_page(viewport={"width": 1440, "height": 1000})
            seitenfehler = []
            p.on("pageerror", lambda e: seitenfehler.append(str(e)))
            p.goto(URL)
            p.click("#modus-live")
            p.click("#tab-solo")
            p.wait_for_timeout(2500)

            # --------------------------------------------- Solo Queue
            pruefe(werte(p, "so-eigen-bans-")[:4] == ["Yasuo", "Zed", "Thresh", "Jinx"], "Solo: eigene Bans")
            pruefe(werte(p, "so-gegner-bans-") == ["Ahri", "Orianna", "Kai'Sa", "Nautilus", "Lee Sin"],
                   "Solo: Gegnerbans " + str(werte(p, "so-gegner-bans-")))
            eigen = werte(p, "so-eigen-picks-")
            pruefe(eigen[0] == "Aatrox" and not eigen[1], "Solo: Aatrox Top, mein Vi-Hover nicht gepickt " + str(eigen))
            gegner = werte(p, "so-gegner-picks-")
            pruefe({"Renekton", "Graves"} <= set(gegner) and "Sylas" not in gegner,
                   "Solo: gelockte Gegner auf geratenen Rollen " + str(gegner))
            pruefe(p.eval_on_selector(".so-ich select", "s => s.value") == "HartzFor", "Solo: ich = HartzFor (Riot-ID)")
            pruefe("smiling" in p.inner_text(".so-gruppe"), "Solo: smiling als Mitspieler erkannt")
            chip = p.inner_text("#solo-draft .client-chip")
            pruefe("Champ Select" in chip and "Solo" in chip, "Chip: " + chip)

            # Handkorrektur bleibt stehen
            i = gegner.index("Renekton")
            feld = f'input[name="so-gegner-picks-{i}"]'
            p.fill(feld, "Darius")
            p.dispatch_event(feld, "change")
            p.wait_for_timeout(2500)
            pruefe(werte(p, "so-gegner-picks-")[i] == "Darius", "Handkorrektur ueberlebt den naechsten Abgleich")

            # Mitlesen aus: nichts wird mehr geschrieben
            p.click("#solo-draft .client-chip")
            pruefe(p.inner_text("#solo-draft .client-chip") == "Client: aus", "Schalter aus")
            p.click("#solo-draft .client-chip")

            # ------------------------------------------- Team-Draft
            stand.write_text(json.dumps({"gameflow": {"phase": "Lobby"}}), encoding="utf-8")
            p.wait_for_timeout(2000)
            stand.write_text((FIX / "client-team.json").read_text(encoding="utf-8"), encoding="utf-8")
            p.click("#tab-draft")
            p.wait_for_timeout(2500)
            pruefe(p.evaluate("() => localStorage.getItem('live-seite')") == "red", "Team: Seite rot")
            # Picks und Bans stehen im Cockpit in Eingabefeldern.
            text = p.inner_text("#live-draft") + " ".join(
                p.eval_on_selector_all("#live-draft input", "es => es.map((e) => e.value)"))
            fehlt = [c for c in ("K'Sante", "Lee Sin", "Vi", "Yasuo", "Orianna", "Ahri", "Zed") if c not in text]
            pruefe(not fehlt, "Team: Bans und Picks im Team-Draft, fehlt: " + str(fehlt))
            pruefe("Jhin" not in text.split("Bans")[0] if "Bans" in text else True, "Team: Jhin-Hover nicht gepickt")
            slots = p.eval_on_selector_all("#live-draft .cp-draftbild .db-seite.eigen .db-slot input",
                                           "es => es.map((e) => e.value)")
            pruefe(slots[:2] == ["K'Sante", "Lee Sin"],
                   "Team: Rolle aus dem Kader (jasxnbrg Top, HartzFor Jungle) " + str(slots))
            pruefe(not seitenfehler, "keine Seitenfehler " + str(seitenfehler))
            p.screenshot(path=str(pathlib.Path(ordner) / "team.png"))
            b.close()
    finally:
        server.terminate()
        server.wait(timeout=10)
    print("ui_client:", "OK" if not fehler else f"{len(fehler)} Fehler")
    return 1 if fehler else 0


if __name__ == "__main__":
    sys.exit(main())
