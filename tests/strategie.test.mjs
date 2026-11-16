/* Das Lagebild: Bedarf, Gefahr, Siegbedingung, Rollenfolge. */
import test from "node:test";
import assert from "node:assert/strict";
import { welt } from "./synthetisch.mjs";
import { ladeDaten, ladeOberflaeche } from "./daten.mjs";
import { quelleAnlegen } from "../engine/data.js";
import { heuristikAnlegen } from "../engine/heuristik.js";
import { merkmaleAnlegen } from "../engine/features.js";
import { compAnlegen } from "../engine/comp.js";
import { blindAnlegen } from "../engine/blind.js";
import { strategieAnlegen } from "../engine/strategie.js";
import { leererDraft } from "../engine/state.js";
import { readFileSync } from "node:fs";

function aufbau(roh, tabelle) {
  const quelle = quelleAnlegen(roh);
  const h = heuristikAnlegen({champions: tabelle});
  const merkmale = merkmaleAnlegen(quelle, h);
  const comp = compAnlegen(merkmale, h);
  const blind = blindAnlegen({quelle});
  return strategieAnlegen({quelle, merkmale, comp, heuristik: h, blind});
}

function lage(unsere = [], ihre = [], patch = "99.1") {
  const s = leererDraft({patch, wirSind: "blue"});
  for (const [champ, rolle] of unsere) s.picks.blue.push({champ, rolle});
  for (const [champ, rolle] of ihre) s.picks.red.push({champ, rolle});
  return s;
}

const W = welt({champions: {
  E1: {TOP: [50000, 0.5]}, E2: {JUNGLE: [50000, 0.5]}, E3: {MIDDLE: [50000, 0.5]},
  G1: {TOP: [50000, 0.5]}, G2: {JUNGLE: [50000, 0.5]},
}});

test("ohne Einschaetzung gibt es kein Lagebild - und keine erfundenen Werte", () => {
  const S = aufbau(W, {});
  const L = S.lagebild(lage([["E1", "TOP"]], [["G1", "TOP"]]));
  assert.equal(L.groessterBedarf, null);
  assert.equal(L.groessteGefahr, null);
  assert.equal(L.siegbedingung, null);
  assert.equal(L.abdeckung.unser.belegt, 0);
});

test("der Bedarf waechst mit der gegnerischen Bedrohung", () => {
  // Wir: zwei Engager, kein Peel. Sie: Dive.
  const S = aufbau(W, {E1: {engage: 2}, E2: {engage: 2},
                       G1: {dive: 2}, G2: {dive: 2}});
  const ohneGegner = S.lagebild(lage([["E1", "TOP"], ["E2", "JUNGLE"]]));
  const gegenDive = S.lagebild(lage([["E1", "TOP"], ["E2", "JUNGLE"]],
                                    [["G1", "TOP"], ["G2", "JUNGLE"]]));
  const peel = (L) => L.bedarf.find((x) => x.achse === "peel")
    || {wert: 0};
  assert.equal(gegenDive.groessterBedarf.achse, "peel",
               "gegen Dive fehlt uns Peel am meisten");
  assert.ok(peel(gegenDive).wert > peel(ohneGegner).wert);
  assert.match(gegenDive.groessterBedarf.grund, /Dive/);
  assert.equal(gegenDive.groessteGefahr.achse, "dive");
  assert.equal(gegenDive.groessteGefahr.quelle, "heuristik",
               "als Einschaetzung gekennzeichnet");
});

test("eine gedeckte Achse steht unter Vermeiden", () => {
  const S = aufbau(W, {E1: {engage: 2}, E2: {engage: 2}});
  const L = S.lagebild(lage([["E1", "TOP"], ["E2", "JUNGLE"]]));
  assert.ok(L.vermeiden.some((x) => /Engage/.test(x.wort)), "weiterer Engage");
});

test("die Siegbedingung braucht mindestens zwei eingeschaetzte Picks", () => {
  const tab = {E1: {frontline: 2, teamfight: 2}, E2: {frontline: 2, teamfight: 2, peel: 2}};
  const S = aufbau(W, tab);
  assert.equal(S.lagebild(lage([["E1", "TOP"]])).siegbedingung, null);
  const zwei = S.lagebild(lage([["E1", "TOP"], ["E2", "JUNGLE"]])).siegbedingung;
  assert.equal(zwei.wort, "Front-to-Back-Teamfight");
  assert.equal(zwei.quelle, "heuristik");
});

/* ------------------------------------------------------ echte Daten */
const D = ladeDaten();
const q = quelleAnlegen(D.draft);
const leerH = heuristikAnlegen({champions: {}});
const m = merkmaleAnlegen(q, leerH);
const E = strategieAnlegen({quelle: q, merkmale: m, comp: compAnlegen(m, leerH),
                            heuristik: leerH, blind: blindAnlegen({quelle: q})});

test("der Wert des Wartens ist nie negativ und ordnet die Rollen", () => {
  const s = lage([], [], q.patch);
  const w = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
    .map((r) => E.warten(s, r));
  for (const x of w) {
    assert.ok(x.wert >= -1e-12, x.rolle + ": Wissen kann nicht schaden");
    assert.ok(x.bester, x.rolle + " hat einen besten Blindpick");
  }
  const L = E.lagebild(s);
  assert.ok(L.naechsteRolle, "eine Rolle fuer jetzt");
  assert.ok(L.naechsteRolle.wert <= Math.min(...w.map((x) => x.wert)) + 1e-12,
            "jetzt: die Rolle, bei der Warten am wenigsten bringt");
});

test("steht der Lanegegner schon, ist der Counterpick jetzt dran", () => {
  // Fiora: 96 % Top. Darius stand hier bis Patch 16.21 - seitdem 15,7 %
  // Jungle, ueber ROLLEN.flexAbAnteil, also zu Recht kein sicherer Toplaner.
  const s = lage([], [["Fiora", "TOP"]], q.patch);
  const L = E.lagebild(s);
  assert.equal(L.naechsteRolle.rolle, "TOP");
  assert.equal(L.naechsteRolle.modus, "counter");
});

test("das Lagebild bleibt schnell", () => {
  const s = lage([["Ornn", "TOP"], ["Lee Sin", "JUNGLE"]],
                 [["Jax", "TOP"], ["Ahri", "MIDDLE"]], q.patch);
  const t0 = performance.now();
  E.lagebild(s);
  const dt = performance.now() - t0;
  assert.ok(dt < 100, "gebraucht: " + dt.toFixed(0) + " ms");
});

/* ------------------------------------------- Wer bringt den Bedarf mit */
import { mannschaft } from "./synthetisch.mjs";
import { teamAnlegen } from "../engine/team.js";

test("zu jedem Bedarf: wer bringt ihn mit, wer traegt ihn schon", () => {
  const w = welt({champions: {
    E1: {TOP: [50000, 0.5]}, E2: {MIDDLE: [50000, 0.5]}, G1: {TOP: [50000, 0.5]},
    J1: {JUNGLE: [50000, 0.52]}, J2: {JUNGLE: [50000, 0.53]}, J3: {JUNGLE: [50000, 0.55]},
    S1: {UTILITY: [50000, 0.52]}, S2: {UTILITY: [50000, 0.50]},
  }});
  const quelle = quelleAnlegen(w);
  const h = heuristikAnlegen({champions: {
    // E1 deckt alles ausser Peel - der traegt E1 nur ueber seine
    // Frontline mit (Teildeckung), E2 teilweise selbst. Damit bleibt Peel
    // gegen ihr Dive der groesste Bedarf.
    E1: {engage: 2, disengage: 2, frontline: 2, teamfight: 2, objective: 2,
         dive: 2, poke: 2, catch: 2, siege: 2, splitpush: 2},
    E2: {peel: 1}, G1: {dive: 2},
    J1: {peel: 2}, J2: {peel: 1}, J3: {engage: 2}, S1: {peel: 2}, S2: {peel: 2},
  }});
  const merkmale = merkmaleAnlegen(quelle, h);
  const team = teamAnlegen(mannschaft("Wir", [
    {label: "sup", rolle: "UTILITY", pool: {S2: [30, 20]}}]));
  const S = strategieAnlegen({quelle, merkmale, comp: compAnlegen(merkmale, h),
                              heuristik: h, blind: blindAnlegen({quelle}), team});
  const spielerFuer = (r) => r === "UTILITY" ? {team: "Wir", label: "sup"} : null;

  const s = lage([["E1", "TOP"], ["E2", "MIDDLE"]], [["G1", "TOP"]]);
  const L = S.lagebild(s, {spielerFuer});
  const peel = L.bedarf.find((x) => x.achse === "peel");
  assert.ok(peel, "Peel ist ein Bedarf gegen ihr Dive");
  assert.equal(L.groessterBedarf.achse, "peel");
  const namen = peel.bringer.map((x) => x.champ);
  assert.ok(!namen.includes("J3"), "J3 bringt kein Peel");
  assert.deepEqual(namen, ["S2", "J1", "S1", "J2"],
                   "ausgepraegt vor teilweise, Pool vor nicht, dann Patchstaerke");
  assert.equal(peel.bringer[0].pool, true);
  assert.equal(peel.bringer[0].spieler, "sup");
  assert.deepEqual(peel.bisher, ["E1 (\u00fcber Frontline)", "E2"],
                   "E2 traegt Peel teilweise, E1 ueber seine Frontline");

  // Gebannte bringen nichts mehr mit.
  const gebannt = lage([["E1", "TOP"], ["E2", "MIDDLE"]], [["G1", "TOP"]]);
  gebannt.bans.red.push("S2");
  const p2 = S.lagebild(gebannt, {spielerFuer}).bedarf.find((x) => x.achse === "peel");
  assert.ok(!p2.bringer.some((x) => x.champ === "S2"));
});

test("ein Champion steht nur einmal unter den Bringern", async () => {
  // Gegen die echte Tabelle - mit leerer gaebe es keinen Bedarf, und der
  // Test waere immer gruen.
  const { readFileSync } = await import("node:fs");
  const h = heuristikAnlegen(JSON.parse(readFileSync("data/champion-heuristik.json", "utf8")));
  const mh = merkmaleAnlegen(q, h);
  const S = strategieAnlegen({quelle: q, merkmale: mh, comp: compAnlegen(mh, h),
                              heuristik: h, blind: blindAnlegen({quelle: q})});
  const L = S.lagebild(lage([["Ornn", "TOP"]], [["Vi", "JUNGLE"], ["Zed", "MIDDLE"]], q.patch));
  assert.ok(L.bedarf.length && L.bedarf.every((b) => b.bringer.length),
            "es gibt Bedarf und Bringer");
  for (const b of L.bedarf) {
    const namen = (b.bringer || []).map((x) => x.champ);
    assert.equal(new Set(namen).size, namen.length, b.wort + ": " + namen.join(", "));
  }
});

test("Bringer spielen die Rolle wirklich - keine Exoten ueber die Mindestgrenze", async () => {
  const { readFileSync } = await import("node:fs");
  const h = heuristikAnlegen(JSON.parse(readFileSync("data/champion-heuristik.json", "utf8")));
  const mh = merkmaleAnlegen(q, h);
  const S = strategieAnlegen({quelle: q, merkmale: mh, comp: compAnlegen(mh, h),
                              heuristik: h, blind: blindAnlegen({quelle: q})});
  // Nur Top offen: wir haben Jungle bis Support.
  const s = lage([["Sejuani", "JUNGLE"], ["Xerath", "MIDDLE"], ["Senna", "BOTTOM"],
                  ["Leona", "UTILITY"]],
                 [["Ambessa", "TOP"], ["Zac", "JUNGLE"], ["Ekko", "MIDDLE"],
                  ["Twitch", "BOTTOM"], ["Milio", "UTILITY"]], q.patch);
  const L = S.lagebild(s);
  const alle = L.bedarf.flatMap((b) => b.bringer.map((x) => x.champ));
  assert.ok(alle.length > 0);
  for (const c of ["Kalista", "Zilean", "Azir", "Ivern"]) {
    assert.ok(!alle.includes(c), c + " spielt kaum Top");
  }
  for (const x of L.bedarf.flatMap((b) => b.bringer)) {
    const v = q.rollenVerteilung(x.champ).value;
    const haupt = Object.entries(v).sort((a, b) => b[1] - a[1])[0][0];
    assert.ok(haupt === x.rolle || v[x.rolle] >= 0.15,
              x.champ + " auf " + x.rolle + ": " + Math.round(v[x.rolle] * 100) + " %");
  }
});

test("Profil, Siegbedingung und Gefahr tragen ihre Details", () => {
  const S = aufbau(W, {
    E1: {engage: 2, teamfight: 2, frontline: 2}, E2: {engage: 2, teamfight: 2},
    G1: {disengage: 2, dive: 2}, G2: {peel: 2},
  });
  const L = S.lagebild(lage([["E1", "TOP"], ["E2", "JUNGLE"]],
                            [["G1", "TOP"], ["G2", "JUNGLE"]]));
  // Profil: jede Achse mit Stufe und Traegern, auch ueber Frontline.
  const u = L.profil.unser.achsen;
  assert.equal(u.catch.stufe, 0);
  assert.deepEqual(u.catch.traeger, []);
  assert.deepEqual(u.engage.traeger.map((t) => t.champ), ["E1", "E2"]);
  assert.equal(u.peel.traeger[0].ueber, "frontline");
  assert.equal(L.profil.ihr.achsen.dive.traeger[0].champ, "G1");

  // Siegbedingung: Traeger, Idee, Gefaehrdung (umgedrehte STOERUNG), Alternative.
  const sb = L.siegbedingung;
  assert.equal(sb.wort, "Engage und Teamfight");
  assert.ok(sb.idee && sb.idee.length > 10);
  assert.deepEqual(sb.achsen.find((a) => a.achse === "engage").traeger, ["E1", "E2"]);
  assert.deepEqual(sb.gefaehrdet.map((g) => g.achse).sort(), ["disengage", "peel"],
                   "ihr Disengage und Peel wirken gegen unseren Engage");
  assert.deepEqual(sb.gefaehrdet.find((g) => g.achse === "disengage").traeger, ["G1"]);
  assert.equal(sb.alternative.wort, "Front-to-Back-Teamfight");

  // Gefahr: ihr Dive - unsere Antworten und die schwaechste davon.
  const dive = L.gefahr.find((x) => x.achse === "dive");
  assert.deepEqual(dive.traeger, ["G1"]);
  assert.deepEqual(dive.antworten.map((a) => a.achse), ["peel", "disengage"]);
  assert.equal(dive.antworten.find((a) => a.achse === "peel").stufe, 0.5,
               "Peel nur ueber E1s Frontline");
  assert.equal(dive.antwortAchse, "disengage", "die duennste Antwort");
});

/* Audit P2.10: Die Pickfolge war nicht modelliert - die Oberflaeche war
   immer Blau, und "Rolle aufheben" galt auch dann, wenn der Gegner vor
   unserem letzten Pick gar nicht mehr pickt. Gemessen an 68 Partien in
   Turnier-Pickfolge: 59 von 440 Empfehlungen (alle als Blau) waren so. */
test("P2.10: die Pickfolge kommt aus der Zahl der Picks je Seite", async () => {
  const { pickfolge } = await import("../engine/state.js");
  const mit = (wirSind, nb, nr) => {
    const s = leererDraft({wirSind});
    for (let i = 0; i < nb; i++) s.picks.blue.push({champ: "B" + i, rolle: null});
    for (let i = 0; i < nr; i++) s.picks.red.push({champ: "R" + i, rolle: null});
    return s;
  };
  // B R R B B R | R B B R
  assert.equal(pickfolge(mit("blue", 0, 0)).naechster.seite, "blue");
  assert.equal(pickfolge(mit("blue", 1, 1)).naechster.seite, "red");
  assert.equal(pickfolge(mit("blue", 3, 3)).naechster.seite, "red", "Pick 16 ist rot");
  // Blau, 3 gegen 4: uebrig B17 B18 R19 - Rot pickt erst nach unserem letzten.
  assert.equal(pickfolge(mit("blue", 3, 4)).gegnerVorUnseremLetzten, 0);
  // Rot, 3 gegen 3: uebrig R16 B17 B18 R19 - zwei blaue Picks vor unserem letzten.
  assert.equal(pickfolge(mit("red", 3, 3)).gegnerVorUnseremLetzten, 2);
  assert.equal(pickfolge(mit("blue", 5, 5)).naechster, null, "fertig");
  // Bans zaehlen nicht mit: sie werden oft nicht eingetragen.
  const ohneBans = mit("blue", 1, 1);
  ohneBans.bans.blue.push("X");
  assert.deepEqual(pickfolge(ohneBans), pickfolge(mit("blue", 1, 1)));
});

test("P2.10: ohne gegnerischen Pick vor unserem letzten wird keine Rolle aufgehoben", () => {
  const D = ladeDaten();
  const quelle = quelleAnlegen(D.draft);
  const h = heuristikAnlegen(JSON.parse(readFileSync("data/champion-heuristik.json", "utf8")));
  const merkmale = merkmaleAnlegen(quelle, h);
  const comp = compAnlegen(merkmale, h);
  const S = strategieAnlegen({quelle, merkmale, comp, heuristik: h, blind: blindAnlegen({quelle})});
  // Echter Stand aus den Turnierpartien (Messung P2.10): Blau, 3 gegen 4.
  const z = leererDraft({patch: quelle.patch, wirSind: "blue"});
  for (const [c, r] of [["Dr. Mundo", "TOP"], ["Wukong", "JUNGLE"], ["Xerath", "MIDDLE"]]) {
    z.picks.blue.push({champ: c, rolle: r});
  }
  for (const [c, r] of [["Mordekaiser", "TOP"], ["Jarvan IV", "JUNGLE"],
                        ["Orianna", "MIDDLE"], ["Xayah", "BOTTOM"]]) {
    z.picks.red.push({champ: c, rolle: r});
  }
  const L = S.lagebild(z);
  assert.equal(L.spaeterRolle, null, "Rot pickt erst nach unserem letzten - Warten zeigt nichts");
  assert.equal(L.pickfolge.gegnerVorUnseremLetzten, 0);
  // Dieselben Picks als Rot: Blau hat dann noch Picks vor unserem letzten.
  const rot = {...z, wirSind: "red", picks: {blue: z.picks.red, red: z.picks.blue}};
  assert.ok(S.lagebild(rot).pickfolge.gegnerVorUnseremLetzten > 0);
});

test("P2.10: die Oberflaeche waehlt die Seite und rechnet mit ihr", () => {
  const html = ladeOberflaeche();
  // Der Team-Live-Draft rechnet mit der gewaehlten Seite. (Der Reiter Solo
  // Queue steht absichtlich fest auf Blau: dort hat die Seite keine Wirkung.)
  assert.match(html, /function liveZustand\(\) \{[\s\S]{0,400}wirSind: liveSeite/,
               "Team-Live-Draft nicht mehr fest Blau");
});

/* Eigene Besetzung (11.10.2026): vorher nahm unsere Seite fest den
   Starter. Jetzt dieselbe Auswahl je Rolle wie beim Gegner - und kein
   Weg mehr am gewaehlten Spieler vorbei. */
test("Live Draft: auch unsere Seite waehlt den Spieler je Rolle", () => {
  const html = ladeOberflaeche();
  assert.match(html, /liveWahl\(seite, i\)/, "Auswahl in beiden Spalten");
  assert.match(html, /live-eigen-besetzung/, "je Mannschaft gemerkt");
  assert.ok(!/const liveSpieler = /.test(html), "kein fester Starter mehr");
  assert.match(html, /liveSpielerVon\("eigen", ROLES\.findIndex/, "Bringer im Lagebild folgen der Wahl");
});

/* Die Tests rechnen mit engine/, die Oberflaeche steht aber als Skript
   in index.html. Am 11.10.2026 brach dort eine Klammer zu viel den Live
   Draft ab - alle Tests waren gruen. Jetzt wird jedes Skript der
   gebauten Seite wenigstens kompiliert. */
test("die gebaute Seite enthaelt nur kompilierbare Skripte", async () => {
  const vm = await import("node:vm");
  const html = readFileSync("index.html", "utf8");
  const re = /<script(?![^>]*type="application\/json")[^>]*>([\s\S]*?)<\/script>/g;
  let n = 0, m;
  while ((m = re.exec(html))) {
    if (!m[1].trim()) continue;
    n++;
    assert.doesNotThrow(() => new vm.Script(m[1]), "Skript " + n + " kompiliert nicht");
  }
  assert.ok(n >= 2, "Skripte gefunden: " + n);
});

test("die Richtung steht schon ab einem Pick und nennt, was offen ist", () => {
  // Wie Vi first: Dive und Catch voll, Engage halb.
  const S = aufbau(W, {E2: {dive: 2, catch: 2, engage: 1}, E1: {dive: 2},
                       E3: {poke: 2}});
  assert.equal(S.richtung([]), null, "ohne Pick keine Richtung");
  const r = S.richtung([{champ: "E2", rolle: "JUNGLE"}]);
  assert.equal(r.wort, "Pick-Comp (Catch)");
  assert.equal(r.belegt, 1);
  assert.deepEqual(r.offen, [], "Catch und Dive traegt E2 allein");
  assert.deepEqual(r.achsen.map((a) => a.traeger), [["E2"], ["E2"]]);
  // E1 zahlt mit Dive ein, E3 (nur Poke) gar nicht - die Regel des
  // Filters "passt zu ..." in der Kandidatenliste.
  const zahltEin = (c, rolle) => r.achsen.filter((a) => S.bringt(c, rolle, a.achse) !== null).map((a) => a.achse);
  assert.deepEqual(zahltEin("E1", "TOP"), ["dive"]);
  assert.deepEqual(zahltEin("E3", "MIDDLE"), []);
});

test("ohne Einschaetzung gibt es keine Richtung", () => {
  assert.equal(aufbau(W, {}).richtung([{champ: "E1", rolle: "TOP"}]), null);
});
