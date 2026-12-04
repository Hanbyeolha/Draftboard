  /* ================================================ Client mitlesen
     Champ Select aus dem laufenden League-Client (serve.py /api/client,
     Nutzer 04.12.2026): Bans und Picks landen von selbst im Board - in der
     Solo Queue bei Ranked und Normal, im Team-Draft bei Custom- und
     Turnierlobbys. Nur lesend, der Client wird nie bedient.

     Handeintrag hat Vorrang: ein Feld wird nur geschrieben, wenn sich der
     Wert im Client seit dem letzten Abgleich geaendert hat. Wer etwas
     korrigiert, behaelt seine Korrektur. Uebernahmen laufen durch dieselben
     Sperren wie Handeingaben. */
  const CLIENT_POSITION = {TOP: 0, JUNGLE: 1, MIDDLE: 2, BOTTOM: 3, UTILITY: 4};
  let clientAn = (() => {
    try { return window.localStorage.getItem("client-mitlesen") !== "0"; } catch (e) { return true; }
  })();
  let clientLetzt = {verbunden: false};   // letzte Antwort des Servers
  let clientImSelect = false;
  let clientUebernommen = {};             // Schluessel -> Champion, zuletzt aus dem Client geschrieben
  let clientUnbekannt = [];

  const clientFeature = () => SERVER && (SERVER_INFO.features || []).includes("client");

  function clientText() {
    if (!clientAn) return "Client: aus";
    const s = clientLetzt;
    if (!s.verbunden) return "Client nicht gefunden";
    if (s.phase !== "ChampSelect") return "Client verbunden · kein Champ Select";
    return "Client: Champ Select · " + (s.modus === "team" ? "Team-Draft" : "Solo Queue")
      + (clientUnbekannt.length ? " · unbekannt: " + clientUnbekannt.join(", ") : "");
  }

  // Der Schalter im Kopf von Team-Draft und Solo Queue.
  function clientChip() {
    if (!clientFeature()) return null;
    const k = el("button", {type: "button", class: "lt-chip client-chip", "aria-pressed": String(clientAn),
                            title: "Bans und Picks aus dem laufenden League-Client übernehmen – nur lesend"},
      clientText());
    k.addEventListener("click", () => {
      clientAn = !clientAn;
      try { window.localStorage.setItem("client-mitlesen", clientAn ? "1" : "0"); } catch (e) { /* egal */ }
      clientChipsZeichnen();
      if (clientAn) clientSchleife();     // sofort und wieder im Sekundentakt
    });
    return k;
  }
  function clientChipsZeichnen() {
    for (const k of document.querySelectorAll(".client-chip")) {
      k.textContent = clientText();
      k.setAttribute("aria-pressed", String(clientAn));
    }
  }

  // Wahrscheinlichste freie Rolle eines Champions - dieselbe Regel wie im Cockpit.
  function clientRolleRaten(stand, seite, champ) {
    const offen = ROLES.map((_, i) => i).filter((i) => !stand.picks[seite][i]);
    const moeglich = ENGINE.moeglicheRollen(DRAFT, champ).map((x) => ROLES.findIndex(([r]) => r === x.rolle));
    const i = moeglich.find((j) => offen.includes(j));
    return i !== undefined ? i : offen.length ? offen[0] : null;
  }

  const clientKader = (riotId) => riotId
    ? team.players.find((p) => (p.riotId || "").toLowerCase() === riotId.toLowerCase()) || null : null;

  // Eigene Zelle -> Rolle: zugewiesene Position, sonst Rolle im Kader, sonst geraten.
  function clientEigeneRolle(stand, z, champ) {
    const frei = (i) => i !== undefined && i !== null && i >= 0 && !stand.picks.eigen[i];
    const p = clientKader(z.riotId);
    for (const i of [CLIENT_POSITION[z.rolle], p ? CLIENT_POSITION[p.role] : undefined]) {
      if (frei(i)) return i;
    }
    return clientRolleRaten(stand, "eigen", champ);
  }

  /* Den Client-Stand in einen Board-Stand ({bans, picks} je Seite)
     uebernehmen. sperre(stand, champ, {art, seite, i}) wie bei Handeingaben.
     Gibt zurueck, ob sich etwas geaendert hat. */
  function clientUebernehmen(stand, s, sperre) {
    let neu = false;
    const unbekannt = new Set();
    const name = (c) => { const n = normaliseChamp(c); if (!n) unbekannt.add(c); return n; };
    const schreibe = (art, seite, i, champ) => {
      if (i === null || i === undefined || stand[art][seite][i] === champ) return;
      if (sperre(stand, champ, {art, seite, i})) return;
      stand[art][seite][i] = champ;
      neu = true;
    };
    for (const seite of ["eigen", "gegner"]) {
      (s.bans[seite] || []).slice(0, 5).forEach((c, i) => {
        const champ = name(c), schluessel = "ban-" + seite + "-" + i;
        if (!champ || clientUebernommen[schluessel] === champ) return;
        clientUebernommen[schluessel] = champ;
        schreibe("bans", seite, i, champ);
      });
    }
    for (const z of s.eigen || []) {
      const champ = z.champ ? name(z.champ) : null, schluessel = "zelle-" + z.zelle;
      if (!champ || clientUebernommen[schluessel] === champ) continue;
      // Getauscht (Pick-Trade): der alte Champion dieser Zelle geht weg.
      const alt = clientUebernommen[schluessel];
      const altI = alt ? stand.picks.eigen.indexOf(alt) : -1;
      if (altI >= 0) stand.picks.eigen[altI] = null;
      clientUebernommen[schluessel] = champ;
      if (stand.picks.eigen.includes(champ)) continue;
      schreibe("picks", "eigen", clientEigeneRolle(stand, z, champ), champ);
    }
    for (const c of s.gegner || []) {
      const champ = name(c), schluessel = "gegner-" + champ;
      if (!champ || clientUebernommen[schluessel]) continue;
      clientUebernommen[schluessel] = champ;
      if (stand.picks.gegner.includes(champ)) continue;
      schreibe("picks", "gegner", clientRolleRaten(stand, "gegner", champ), champ);
    }
    clientUnbekannt = [...unbekannt];
    return neu;
  }

  // Neuer Champ Select: altes Feld leeren, in der Solo Queue ich und die
  // Mitspieler aus dem Kader setzen, im Team-Draft die Seite.
  function clientBeginn(s) {
    clientUebernommen = {};
    const leeren = (stand) => {
      stand.bans.eigen = leer5(); stand.bans.gegner = leer5();
      stand.picks.eigen = leer5(); stand.picks.gegner = leer5();
    };
    if (s.modus === "team") {
      leeren(liveStand);
      if (s.seite !== liveSeite) {
        liveSeite = s.seite;
        try { window.localStorage.setItem("live-seite", liveSeite); } catch (e) { /* egal */ }
        liveLageCache.clear();
      }
      return;
    }
    leeren(soloStand);
    const ichZelle = (s.eigen || []).find((z) => z.zelle === s.ich);
    const ich = ichZelle ? clientKader(ichZelle.riotId) : null;
    const alt = liveSolo[team.team] || {};
    const rolle = ichZelle && ichZelle.rolle in CLIENT_POSITION ? CLIENT_POSITION[ichZelle.rolle]
      : Number.isInteger(alt.rolle) ? alt.rolle : liveSoloRolle();
    const mit = (s.eigen || []).filter((z) => z.zelle !== s.ich)
      .map((z) => ({p: clientKader(z.riotId), rolle: CLIENT_POSITION[z.rolle]}))
      .filter((m) => m.p && Number.isInteger(m.rolle) && m.rolle !== rolle);
    liveSolo[team.team] = {label: ich ? ich.label : alt.label || null, rolle,
                           mit: mit.map((m) => ({label: m.p.label, rolle: m.rolle}))};
    soloSichern();
    soloCache.clear();
    soloFuer = 0;
  }

  // Fragt auch, wenn Mitlesen aus ist: die Abfrage haelt im App-Modus den
  // Server am Leben (serve.py APP_RUHE). Uebernommen wird nur, wenn an.
  async function clientAbfragen() {
    if (!clientFeature()) return;
    let s;
    try { s = await (await fetch("api/client", {cache: "no-store"})).json(); }
    catch (e) { s = {verbunden: false}; }
    clientLetzt = s;
    const imSelect = !!(clientAn && s.verbunden && s.phase === "ChampSelect");
    if (imSelect) {
      if (!clientImSelect) clientBeginn(s);
      if (s.modus === "team") {
        if (clientUebernehmen(liveStand, s, (st, c, o) => liveSperre(c, o.art, o.seite, o.i))
            || !clientImSelect) renderLiveDraft();
        else {
          const bild = document.querySelector("#live-draft .cp-draftbild");
          if (bild) draftbildTauschen(bild, cpDraftbild());
        }
      } else if (clientUebernehmen(soloStand, s, (st, c, o) => ENGINE.feldSperre(st, c, o))
                 || !clientImSelect) {
        renderSolo();
      } else {
        // Nur ein Hover hat sich bewegt: das Draftbild nachziehen.
        const bild = document.querySelector("#solo-draft .so-draftbild");
        if (bild) draftbildTauschen(bild, soloDraftbild());
      }
    }
    clientImSelect = imSelect;
    clientChipsZeichnen();
  }

  // Jede Sekunde, egal in welchem Reiter: die Abfrage kostet den Server ein
  // paar Millisekunden, und ein Champ Select wartet nicht, bis jemand auf
  // Live wechselt (vorher 30 s ausserhalb von Live - der Nutzer fand das
  // Lesen langsam, 04.12.2026). Bis feststeht, ob ein Server laeuft
  // (api/status kommt asynchron), alle 0,5 s nachsehen - ohne Abruf.
  let clientUhr = null;
  function clientSchleife() {
    clearTimeout(clientUhr);
    const takt = !clientFeature() ? 500 : 1000;
    clientAbfragen().finally(() => { clearTimeout(clientUhr); clientUhr = setTimeout(clientSchleife, takt); });
  }
  clientSchleife();
