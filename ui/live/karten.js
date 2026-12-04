  /* ======================================================= Kartenansicht
     Wunsch des Nutzers (04.12.2026): "visuell so wie bei DPM" - Variante A
     fuer Solo Queue und Team-Draft. Beide Teams als hochkante Karten (das
     Feld zum Eintragen sitzt in der Karte, die kleinen Kacheln links und
     rechts sind weg), darunter die Empfehlungen als Kartenreihe.

     Die Zahl oben auf einer Empfehlung ist die Draft-Chance laut
     Patchdaten nach dem Pick, als Punkte gegen jetzt (engine/chance.js
     chanceMitPick) - keine Siegchance. Text liegt auf Bildern, darum
     feste helle Schrift auf dunklem Verlauf statt Theme-Farben. */
  const KARTEN = DATA.kartenData || {};

  /** Eine Empfehlung als Karte. r: {champion, score}; nach/jetzt: Draft-Chancen. */
  function champKarte(r, {nach = null, jetzt = null, pool = false, grund = null, picken}) {
    const d = nach && jetzt ? (nach.chance - jetzt.chance) * 100 : null;
    const bild = KARTEN[r.champion] || iconUrl(r.champion);
    const k = el("button", {type: "button", class: "db-karte", "data-champ": r.champion,
                            title: r.champion + " picken" + (grund ? " · " + grund : "")},
      bild ? el("img", {src: bild, alt: "", loading: "lazy"}) : null,
      d === null ? null : el("span", {class: "db-karte-delta " + (d >= 0.05 ? "plus" : d <= -0.05 ? "minus" : "null")},
        Math.abs(d) < 0.05 ? "±0,0" : punkteText(d)),
      el("span", {class: "db-karte-fuss"},
        el("b", {class: "db-karte-name"}, r.champion),
        el("span", {class: "db-karte-zeile"},
          r.score === null || r.score === undefined ? el("span")
            : el("span", {class: "db-karte-note " + (r.score >= ENGINE.ANZEIGE.gruenAb ? "sehrgut"
              : r.score >= ENGINE.ANZEIGE.orangeAb ? "gut" : ""), title: "Note"}, String(r.score)),
          pool ? el("span", {class: "db-karte-pool"}, "Pool") : null)));
    k.addEventListener("click", () => picken(r.champion));
    return k;
  }

  /* Die Reihe zeigt genau die Liste der Kandidatentabelle darunter
     (Nutzer, 04.12.2026: "wenn ich filter, soll es sich oben auch
     aendern"): gleiche Filter, gleiche Sortierung, alle Treffer - seitlich
     zum Durchscrollen. tabelle: Rueckgabe von laneTabelle; noten:
     Champion -> {score, grund}; pool(champ) -> bool. */
  function kartenAusTabelle(tabelle, {jetzt, noten = null, pool = () => false, picken}) {
    const zeilen = tabelle.zeilen || [];
    const karten = zeilen.map((x) => {
      const n = noten ? noten.get(x.champ) : null;
      return champKarte({champion: x.champ, score: n ? n.score : null},
                        {nach: {chance: x.chance}, jetzt, pool: pool(x.champ), grund: n ? n.grund : null, picken});
    });
    const reihe = el("div", {class: "db-karten", tabindex: "0", "aria-label": "Kandidaten, seitlich scrollbar"}, karten);
    // Mausrad scrollt die Reihe seitwaerts, solange sie nicht am Rand steht.
    reihe.addEventListener("wheel", (e) => {
      if (Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return;
      const rand = e.deltaY > 0 ? reihe.scrollLeft + reihe.clientWidth >= reihe.scrollWidth - 1 : reihe.scrollLeft <= 0;
      if (rand) return;
      reihe.scrollLeft += e.deltaY;
      e.preventDefault();
    }, {passive: false});
    return el("section", {class: "db-reihe", "aria-label": "Kandidaten als Karten"},
      zeilen.length ? reihe : el("p", {class: "cp-leer"}, "Kein Kandidat passt zu den Filtern unten."),
      el("p", {class: "db-quelle"}, zeilen.length + (zeilen.length === 1 ? " Champion" : " Champions")
        + " wie in der Liste unten · sortiert nach " + (tabelle.sortWort || "Note")
        + " · Zahl oben: Draft laut Patchdaten nach dem Pick, in Punkten gegen jetzt"
        + (jetzt ? " (" + chanceProzent(jetzt) + ")" : "") + " · Klick pickt"));
  }

  /* Eine Seite des Draftbilds.
       seite      "eigen" | "gegner"
       name       Ueberschrift; kopf: weitere Knoten daneben (z. B. Besetzung zuruecksetzen)
       bans       [Champion|null] x 5 - als Icons im Kopf, wenn banIcons
       banFelder  [Knoten] x 5 - aufklappbar "Bans aendern"
       slots      [{wort, wert, champ, hover, feld, wer, klassen}] x 5 */
  function draftbildSeite({seite, name, kopf = [], bans = [], banIcons = true, banFelder, slots}) {
    return el("div", {class: "db-seite " + seite},
      el("div", {class: "db-kopf"},
        el("h3", {class: "db-name"}, name), ...kopf,
        banIcons ? el("span", {class: "db-bans", "aria-label": "Bans"}, bans.map((c) => {
          const src = c ? iconUrl(c) : null;
          return src ? el("img", {src, alt: c, title: "Ban: " + c}) : el("span", {class: "db-ban-leer"});
        })) : null),
      el("div", {class: "db-slots"}, slots.map((s) => {
        const zeig = s.champ || s.hover || null;
        const bild = zeig ? KARTEN[zeig] || iconUrl(zeig) : null;
        return el("div", {class: "db-slot" + (s.champ ? " belegt" : s.hover ? " hover" : " leer")
                                 + (s.klassen ? " " + s.klassen : ""),
                          style: "--db-rolle: var(" + CP_ROLLE_VAR[s.wert] + ")"},
          bild ? el("img", {class: "db-art", src: bild, alt: ""}) : null,
          el("span", {class: "db-rolle"}, s.wort),
          el("div", {class: "db-fuss"}, s.feld,
            !s.champ && s.hover ? el("span", {class: "db-wer"},
                (typeof s.wer === "string" ? s.wer + " · " : "") + s.hover + " hovert")
              : s.wer ? el("span", {class: "db-wer"}, s.wer) : null));
      })),
      el("details", {class: "db-bans-aendern"},
        el("summary", {class: "cp-klein"}, "Bans ändern"),
        el("div", {class: "db-bans-felder"}, banFelder)),
      el("span", {class: "db-hinweis", role: "status", "aria-live": "polite"}));
  }

  function draftbild(klasse, eigen, gegner) {
    return el("section", {class: "db-bild " + klasse, "aria-label": "Draftbild"}, eigen, gegner);
  }

  /* Ein Draftbild neu einsetzen, ohne dem Nutzer das Feld unter dem Cursor
     wegzunehmen: wer gerade tippt, behaelt Fokus und Eingabe - dann bleibt
     das alte Bild stehen. */
  function draftbildTauschen(alt, neu) {
    if (!alt || !neu) return;
    if (alt.contains(document.activeElement) && document.activeElement.tagName === "INPUT") return;
    alt.replaceWith(neu);
  }

  /* Hover aus dem Client (ui/live/client.js): Rolle -> Champion, nur eigenes
     Team, nur Zellen mit bekannter Position. */
  function clientHover() {
    const aus = {};
    let zellen = [];
    try { zellen = clientLetzt.eigen || []; } catch (e) { /* client.js noch nicht geladen */ }
    for (const z of zellen) {
      const kader = clientKader(z.riotId);
      const rolle = z.rolle || (kader ? kader.role : null);
      const i = rolle ? ROLES.findIndex(([w]) => w === rolle) : -1;
      const n = z.hover ? normaliseChamp(z.hover) : null;
      if (i >= 0 && n) aus[i] = n;
    }
    return aus;
  }
