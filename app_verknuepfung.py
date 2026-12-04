"""Legt "AFC Draftboard" als Symbol auf den Desktop (Nutzer, 04.12.2026).

    python app_verknuepfung.py            # einmal ausfuehren
    python app_verknuepfung.py <ordner>   # Verknuepfung woanders ablegen

Das Symbol startet "pythonw serve.py --app": kein Konsolenfenster, das
Board oeffnet sich als eigenes Fenster (Edge-App), und der Server endet
von selbst, wenn das Fenster drei Minuten zu ist. Ausgabe steht in
out/server.log.
"""
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent


def symbol():
    """Ein schlichtes .ico in der Akzentfarbe des Boards - ohne Pillow keins."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    ziel = ROOT / "out" / "draftboard.ico"
    ziel.parent.mkdir(exist_ok=True)
    bild = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(bild)
    d.rounded_rectangle((8, 8, 248, 248), radius=44, fill=(18, 22, 28, 255))
    d.rectangle((48, 188, 208, 204), fill=(255, 138, 76, 255))       # --eigen (dunkel)
    try:
        schrift = ImageFont.truetype(os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts", "arialbd.ttf"), 92)
    except OSError:
        schrift = ImageFont.load_default()
    d.text((128, 112), "AFC", font=schrift, fill=(255, 255, 255, 255), anchor="mm")
    bild.save(ziel, sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])
    return ziel


def main():
    ordner = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(
        os.environ["USERPROFILE"]) / "Desktop"
    pythonw = pathlib.Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.is_file():
        sys.exit("pythonw.exe nicht gefunden neben " + sys.executable)
    lnk = ordner / "AFC Draftboard.lnk"
    ico = symbol()
    # Pfade als Umgebungsvariablen: Leerzeichen und Umlaute ohne Quoting-Raetsel.
    env = {**os.environ, "DB_LNK": str(lnk), "DB_ZIEL": str(pythonw),
           "DB_ARGS": '"' + str(ROOT / "serve.py") + '" --app', "DB_ORDNER": str(ROOT),
           "DB_ICO": str(ico) if ico else ""}
    befehl = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:DB_LNK); "
              "$s.TargetPath = $env:DB_ZIEL; $s.Arguments = $env:DB_ARGS; "
              "$s.WorkingDirectory = $env:DB_ORDNER; $s.Description = 'AFC Draftboard'; "
              "if ($env:DB_ICO) { $s.IconLocation = $env:DB_ICO }; $s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", befehl], env=env, check=True)
    print("Angelegt:", lnk)
    return 0


if __name__ == "__main__":
    sys.exit(main())
