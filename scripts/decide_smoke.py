#!/usr/bin/env python3
"""Rookproef tegen een draaiende ``llama-server``: kloppen de aannames van
``decide/backend.py`` op déze build?

Alles in decide/ is tot nu toe getest tegen een ``httpx.MockTransport`` die
gebouwd is op documentatie, niet op waarneming. Twee dingen kunnen daarom
afwijken, en allebei zijn ze dragend:

1. **De responsvorm.** De velden in ``completion_probabilities`` zijn tussen
   llama.cpp-versies verschoven (``probs``/``tok_str`` versus
   ``top_logprobs``/``logprob``). De adapter accepteert beide en weigert de
   rest; dit script laat zien welke je hebt.
2. **Hoeveel massa op de labels ligt.** Gemeten op 21-09-2026: de grammatica
   bepaalt wél het gekozen token, maar de teruggegeven top-k gaat over het hele
   vocabulaire. De adapter normaliseert daarom zelf over de labels en rapporteert
   ``label_mass`` — het aandeel dat er vóór normalisatie op lag. Zakt dat weg,
   dan wil het model iets anders zeggen dan kiezen.

Dit is een diagnostiek, geen test: het praat met een echte server en hoort dus
niet in de suite. Draaien:

    llama-server -m <model>.gguf --port 8081 --host 127.0.0.1
    .venv/bin/python scripts/decide_smoke.py

Zie docs/decide-ontwerp.md §8.1, §8.3 en §14.3.
"""

from __future__ import annotations

import argparse
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

from decide.backend import (  # noqa: E402
    BackendError,
    LlamaCppBackend,
    _first_position_probs,
)
from decide.config import decide_url, min_label_mass, n_probs  # noqa: E402
from decide.schema import load_schema  # noqa: E402

STATE = (
    "mn client jan jansen klaagt al maanden over z'n buurman piet de vries, "
    "er is nooit iets geregeld en hij is het zat"
)
SUBJECT = "jan jansen"

fouten = 0


def stap(titel: str) -> None:
    print(f"\n\033[1m{titel}\033[0m")


def ok(label: str, geslaagd: bool, toelichting: str = "") -> bool:
    global fouten
    if not geslaagd:
        fouten += 1
    merk = "  ok  " if geslaagd else " FOUT "
    print(f"{merk} {label}" + (f"  — {toelichting}" if toelichting else ""))
    return geslaagd


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=decide_url(), help="llama-server basis-URL")
    parser.add_argument("--schema", default="pii.rol.v1", help="beslisschema-id")
    parser.add_argument("--state", default=STATE)
    parser.add_argument("--subject", default=SUBJECT)
    args = parser.parse_args()

    client = httpx.Client()
    backend = LlamaCppBackend(client=client, base_url=args.url, timeout=60.0)

    stap(f"1. Server bereikbaar op {args.url}")
    try:
        backend.health()
        ok("/health antwoordt", True)
    except BackendError as exc:
        ok("/health antwoordt", False, str(exc))
        print("\nZonder server heeft de rest geen zin. Start hem en probeer opnieuw.")
        return 1

    # De contextgrootte is geen bijzaak: past de prompt er niet in, dan geeft
    # de server geen fout maar een kapotte verdeling. Zie stap 7.
    n_ctx: int | None = None
    try:
        n_ctx = backend.context_size()
    except BackendError as exc:
        print(f"    (/props niet gelezen: {exc})")
    if n_ctx:
        print(f"    contextgrootte per slot: {n_ctx} tokens")
    else:
        print("    contextgrootte onbekend — deze build meldt geen n_ctx via /props")

    stap(f"2. Schema {args.schema} laden")
    try:
        schema = load_schema(args.schema)
    except Exception as exc:  # noqa: BLE001 — diagnostiek, toon alles
        ok("schema laadt", False, str(exc))
        return 1
    ok("schema laadt", True, f"{len(schema.labels)} labels, grammatica {schema.grammar!r}")

    stap("3. Elk labelletter is precies één token")
    # Dit is de eis uit §5 die load_schema niet kan controleren: daar is een
    # tokenizer voor nodig. Twee tokens betekent dat je sequenties vergelijkt
    # met lengte als ongewenste factor, en dan is de verdeling onzin.
    for letter in schema.letters:
        try:
            tokens = backend.tokenize(letter)
        except BackendError as exc:
            ok(f"{letter!r}", False, str(exc))
            continue
        ok(
            f"{letter!r} -> {tokens}",
            len(tokens) == 1,
            "" if len(tokens) == 1 else "meer dan één token — zie §5",
        )

    stap("4. Chat template via de server, niet via een kopie van ons")
    user_message = schema.render(args.state, args.subject)
    try:
        prompt = backend.apply_template(user_message)
        ok("/apply-template antwoordt", True, f"{len(prompt)} tekens")
        try:
            aantal = len(backend.tokenize(prompt))
            vulling = f" ({aantal / n_ctx:.0%} van de context)" if n_ctx else ""
            print(f"    prompt is {aantal} tokens{vulling}")
            if n_ctx and aantal > n_ctx:
                ok("prompt past in de context", False,
                   f"{aantal} tokens tegen n_ctx {n_ctx} — alles hierna meet ruis; "
                   "start de server met een grotere -c")
        except BackendError as exc:
            print(f"    (tokens niet geteld: {exc})")
    except BackendError as exc:
        ok("/apply-template antwoordt", False, f"{exc} — valt terug op de kale prompt")
        prompt = user_message

    stap("5. Ruwe responsvorm (vóór de adapter erover oordeelt)")
    payload = {
        "prompt": prompt,
        "grammar": schema.grammar,
        "n_predict": 1,
        "n_probs": max(n_probs(), len(schema.letters)),
        "temperature": 0,
        "cache_prompt": True,
    }
    response = client.post(f"{args.url.rstrip('/')}/completion", json=payload, timeout=120.0)
    body = response.json()
    entries = body.get("completion_probabilities")

    if not isinstance(entries, list) or not entries:
        ok("completion_probabilities aanwezig", False,
           f"velden in het antwoord: {sorted(body)}")
        print("\nDeze build levert geen kansen. Zonder n_probs-ondersteuning kan decide() niet "
              "werken; controleer de llama.cpp-versie.")
        return 1

    entry = entries[0]
    vorm = ("oud (probs/tok_str)" if isinstance(entry.get("probs"), list)
            else "nieuw (top_logprobs/logprob)" if isinstance(entry.get("top_logprobs"), list)
            else "ONBEKEND")
    ok("completion_probabilities aanwezig", True, f"vorm: {vorm}")
    ok("vorm wordt door backend.py herkend", vorm != "ONBEKEND",
       f"velden: {sorted(entry)} — pas _first_position_probs aan" if vorm == "ONBEKEND" else "")

    ruw = _first_position_probs(body)
    niet_labels = {tok: kans for tok, kans in ruw.items() if tok not in schema.letters}
    gevraagd = payload["n_probs"]
    print(f"    n_probs gevraagd: {gevraagd}, teruggekregen: {len(ruw)} tokens, "
          f"waarvan {len(niet_labels)} geen label")
    if len(ruw) < gevraagd:
        print(f"    (server kapt af op {len(ruw)}; dat is op zich niet erg zolang "
              "alle labels erin zitten)")
    if niet_labels:
        hoogste = sorted(niet_labels.items(), key=lambda kv: -kv[1])[:5]
        print("    hoogste niet-labeltokens:",
              ", ".join(f"{tok!r} {kans:.2e}" for tok, kans in hoogste))
        print("    (dat ze er staan bevestigt dat de top-k over het hele vocabulaire gaat;")
        print("     daarom normaliseert backend.py zelf — zie §8.1)")
    else:
        print("    geen niet-labeltokens in de top-k — de grammatica filtert hier kennelijk wél")

    stap("6. De adapter zelf")
    try:
        result = backend.score(prompt, schema.letters, schema.grammar)
    except BackendError as exc:
        ok("score() slaagt", False, f"{type(exc).__name__}: {exc}")
        print("\nDit is de invariant uit §14.3. Welke fout je krijgt, zegt waar je moet kijken:")
        print("  IncompleteLabels  n_probs staat te laag, of de grammatica greep niet.")
        print("  LowLabelMass      het model wil iets anders zeggen dan kiezen uit deze labels.")
        print("  BadResponseShape  het antwoord is geen verdeling. Bij een top-k die overal "
              "rond 1e-06 ligt")
        print("                    is de contextgrootte de eerste verdachte: de prompt hierboven "
              "moet in")
        print("                    n_ctx passen, inclusief wat de chat-template erbij zet. "
              "Start de server")
        print("                    met een grotere -c, of zet n_probs lager (DECIDE_N_PROBS).")
        return 1

    ok("score() slaagt", True, f"{result.ms:.0f} ms")
    ok("alle labels gedekt", set(result.probs) == set(schema.letters))
    ok(
        "label_mass boven de drempel",
        result.label_mass >= min_label_mass(),
        f"{result.label_mass:.4f} (drempel {min_label_mass()})",
    )

    print("\n    verdeling:")
    per_label = {schema.by_letter[letter]: kans for letter, kans in result.probs.items()}
    for label, kans in sorted(per_label.items(), key=lambda kv: -kv[1]):
        balk = "#" * round(kans * 40)
        print(f"      {label:<12} {kans:6.3f}  {balk}")

    winnaar = max(per_label, key=per_label.get)
    print(f"\n    winnaar: {winnaar}  (drempel in het schema: {schema.threshold})")
    print("    Let op: dit getal is nog géén betrouwbaarheid. Ongekalibreerd is het de ruwe")
    print("    voorkeur van dit model bij deze prompt — zie §6.1. Stap 5 maakt er een kans van.")

    stap("7. Prefix-caching (§8.3)")
    # Koud tegen warm op een state die nergens langs is geweest. De eerdere
    # calls zijn hiervoor onbruikbaar: stap 5 stuurde exact dezelfde prompt als
    # stap 6, dus die 'eerste' call was al een volledige cachehit.
    #
    # Twee keer meten, want het antwoord hangt af van hoeveel van de prompt
    # gedeeld is. Bij de rolclassificatie op chatinvoer is de state kort en het
    # rollenblok relatief groot; bij de annotatielaag op opgehaalde chunks is
    # de state duizenden tokens en keert die verhouding om.
    #
    # De lange state wordt eerst op de server geteld en zo nodig ingekort.
    # Gemeten 22-09-2026 met -c 4096: een state van 12.422 tekens paste niet en
    # leverde geen foutmelding maar een top-k waarin alles rond 1e-06 lag. Dan
    # meet je ruis. Daarom hier meten in plaats van aannemen.
    notitie_sjabloon = (
        "notitie {i}: telefonisch contact gehad over de voortgang, geen nieuwe feiten; "
        "de gemachtigde zou stukken nasturen maar dat is niet gebeurd, en de termijn "
        "loopt inmiddels door zonder dat iemand zich meldt."
    )

    def bouw_lang(basis: str, notities: int) -> str:
        # Bij nul notities de state ongemoeid laten. Anders plakt hij er twee
        # lege regels achter en meet je bij 'kaal' al iets anders dan stap 6.
        if notities <= 0:
            return basis
        return basis + "\n\n" + "\n\n".join(notitie_sjabloon.format(i=i) for i in range(notities))

    def prompt_van(state: str, subject: str) -> str:
        return backend.apply_template(schema.render(state, subject))

    def tel_tokens(state: str) -> int | None:
        try:
            return len(backend.tokenize(prompt_van(state, "wouter bergsma")))
        except BackendError:
            return None

    def toon(tokens: int | None) -> str:
        if tokens is None:
            return "tokens niet geteld"
        if n_ctx:
            return f"{tokens} tokens van {n_ctx} ({tokens / n_ctx:.0%} van de context)"
        return f"{tokens} tokens"

    metingen: dict[str, tuple[int, int]] = {}  # naam -> (koud verwerkt, warm verwerkt)

    def toon_call(label: str, r) -> None:
        # De wandklok staat er nog, maar het oordeel gaat over prompt_n: hoeveel
        # tokens de server in déze call heeft doorgerekend. Een koude call hoort
        # de hele prompt te doen; een warme alleen de staart na het gedeelde deel.
        verwerkt = "?" if r.processed_tokens is None else str(r.processed_tokens)
        gecached = "" if r.cached_tokens is None else f"  cache {r.cached_tokens:>5}"
        server_ms = "" if r.prompt_ms is None else f"  server {r.prompt_ms:6.0f} ms"
        print(f"      {label:<8} wandklok {r.ms:6.0f} ms  verwerkt {verwerkt:>5} tokens"
              f"{gecached}{server_ms}")

    def meet(naam: str, state: str, *, cache: bool = True) -> tuple[float, float] | None:
        try:
            koud = backend.score(
                prompt_van(state, "wouter bergsma"), schema.letters, schema.grammar,
                cache_prompt=cache,
            )
            warm = backend.score(
                prompt_van(state, "annelies kuiper"), schema.letters, schema.grammar,
                cache_prompt=cache,
            )
            # Derde call: exact dezelfde prompt als warm. Dat is de volledige
            # cachehit, en het ijkpunt waartegen 'warm' te lezen is.
            herhaal = backend.score(
                prompt_van(state, "annelies kuiper"), schema.letters, schema.grammar,
                cache_prompt=cache,
            )
        except BackendError as exc:
            print(f"    {naam:<28} {type(exc).__name__}: {exc}")
            return None
        print(f"    {naam}")
        toon_call("koud", koud)
        toon_call("warm", warm)
        toon_call("herhaal", herhaal)
        if koud.processed_tokens and warm.processed_tokens is not None:
            deel = 1 - warm.processed_tokens / koud.processed_tokens
            print(f"      hergebruik: warm rekende {deel:.0%} minder tokens door dan koud")
            if koud.processed_tokens < 0.5 * (koud.prompt_tokens or koud.processed_tokens):
                print("      LET OP: ook 'koud' heeft niet de hele prompt doorgerekend; de")
                print("      server had hem al. De marker per run zou dat moeten voorkomen.")
            metingen[naam] = (koud.processed_tokens, warm.processed_tokens)
        return koud.ms, warm.ms

    # Per run een andere marker. De server draait door tussen runs en bewaart
    # eerdere prompts; met een vaste marker was de 'koude' call van de tweede
    # run al een volledige cachehit (gemeten: 3215 tokens in 122 ms).
    uniek = f" (rookproef {int(time.time())})"
    korte_state = (
        "mn client wouter bergsma klaagt al maanden over z'n buurvrouw annelies kuiper, "
        "er is nooit iets geregeld" + uniek
    )
    # Ongeveer een dossierchunk: herhaalde alinea's, zodat de state het
    # rollenblok ruim overstemt.
    notities = 60
    lange_state = bouw_lang(korte_state, notities)
    lang_tokens = tel_tokens(lange_state)

    # Inkorten tot driekwart van de context. Niet tot het randje: de server
    # heeft ruimte nodig voor het antwoord en voor wat de chat-template erbij
    # zet, en vlak onder de grens meet je het verdringen van de cache.
    ingekort = False
    if n_ctx and lang_tokens:
        budget = int(n_ctx * 0.75)
        for _ in range(5):
            if lang_tokens <= budget:
                break
            notities = max(1, notities * budget // lang_tokens)
            lange_state = bouw_lang(korte_state, notities)
            opnieuw = tel_tokens(lange_state)
            if opnieuw is None:
                break
            lang_tokens, ingekort = opnieuw, True

    print(f"    korte state: ~{len(korte_state)} tekens, {toon(tel_tokens(korte_state))}")
    print(f"    lange state: ~{len(lange_state)} tekens, {toon(lang_tokens)}, "
          f"{notities} notities")
    if ingekort:
        print("    (ingekort zodat hij in de context past — start de server met een "
              "grotere -c om de echte dossierchunk te meten)")
    elif n_ctx and lang_tokens and lang_tokens > n_ctx:
        print("    (past NIET in de context en kon niet verder ingekort worden; "
              "de meting hieronder is onbetrouwbaar)")

    kort = meet("kort (chatinvoer)", korte_state)
    lang = meet("lang (dossierchunk)", lange_state)

    if lang is None:
        # De contextvulling staat hierboven. Past de prompt erin, dan is de
        # context het niet en is de volgende verdachte het hergebruik zelf:
        # een gedeeltelijk hergebruikte prefix kan een KV-cache opleveren die
        # niet bij deze prompt hoort, en dan krijg je precies dit beeld — een
        # top-k zonder winnaar, alles op de ruisvloer. Dat is te scheiden door
        # dezelfde prompt nog een keer te sturen met de cache uit.
        print("\n    Diagnose: zelfde prompt, nu met cache_prompt uit.")
        zonder = meet("lang, zonder prefix-cache", lange_state, cache=False)
        if zonder is None:
            ok(
                "hergebruik helpt bij een lange state",
                False,
                "stuk met én zonder prefix-cache — het ligt dan niet aan het hergebruik "
                "maar aan deze prompt bij dit model",
            )
        else:
            ok(
                "hergebruik helpt bij een lange state",
                False,
                "zonder prefix-cache werkt dezelfde prompt wél. Het hergebruik van de "
                "prefix levert hier een fout antwoord op, niet alleen een traag antwoord. "
                "§8.3 rust op dat hergebruik, dus dit blokkeert de vragenlijst-API van §4.1 "
                "voor dit model. Bij Gemma-3 is sliding-window attention de eerste "
                "verdachte: start de server met --swa-full en meet opnieuw.",
            )
    else:
        lang_koud, lang_warm = lang
        tokens = metingen.get("lang (dossierchunk)")
        if tokens:
            # Oordeel op wat de server heeft doorgerekend, niet op de wandklok:
            # die schommelt met wat de Mac verder doet en telt ook het
            # terugzetten van een cache mee.
            k_tok, w_tok = tokens
            ok(
                "hergebruik helpt bij een lange state",
                w_tok < k_tok * 0.5,
                f"warm rekende {w_tok} van de {k_tok} tokens door "
                f"({1 - w_tok / k_tok:+.0%}); wandklok {(lang_koud - lang_warm) / lang_koud:+.0%}"
                " — hierop rust de vragenlijst-API van §4.1",
            )
        else:
            ok(
                "hergebruik helpt bij een lange state",
                lang_warm < lang_koud * 0.9,
                f"{(lang_koud - lang_warm) / lang_koud:+.0%} wandklok (server meldt geen "
                "prompt_n) — hierop rust de vragenlijst-API van §4.1",
            )
    if kort and kort[1] >= kort[0] * 0.9:
        print("  (—)   bij een korte state is de winst klein; dat is verwacht, want dan is het")
        print("        rollenblok een groot deel van de prompt en de state een klein deel")

    stap("8. Waar slaat het om, en wat zegt het model daar zelf?")
    # Alleen nodig als stap 7 stukliep. Twee vragen, en ze zijn allebei
    # beantwoordbaar in een handvol calls:
    #
    #   a) Bij hoeveel tokens houdt het op? Een scherpe grens op een rond getal
    #      (512, 1024, 2048) wijst naar een venster of een buffer; een geleidelijk
    #      verloop naar iets anders.
    #   b) Is het antwoord zelf stuk, of alleen de gerapporteerde kansen? Dat is
    #      het verschil tussen kapotte logits en een rapportagebug in n_probs,
    #      en het is te zien door het model gewoon te laten praten.
    #
    # Zonder die twee blijft het gissen, en daar hebben we vandaag al twee keer
    # de verkeerde kant mee op gelopen.
    if lang is not None:
        print("    Stap 7 liep door; niets te bisecteren.")
    else:
        def probeer(n_notities: int) -> tuple[bool, int | None]:
            state = bouw_lang(korte_state, n_notities)
            tekst = prompt_van(state, "wouter bergsma")
            try:
                aantal = len(backend.tokenize(tekst))
            except BackendError:
                aantal = None
            try:
                backend.score(tekst, schema.letters, schema.grammar, cache_prompt=False)
                return True, aantal
            except BackendError:
                return False, aantal

        def praat(n_notities: int, hoeveel: int = 24) -> str:
            """Het model zonder grammatica laten antwoorden. Als hier onzin uit
            komt zijn de logits stuk; komt er een net antwoord uit, dan klopt
            alleen de gerapporteerde verdeling niet."""
            state = bouw_lang(korte_state, n_notities)
            antwoord = client.post(
                f"{args.url.rstrip('/')}/completion",
                json={
                    "prompt": prompt_van(state, "wouter bergsma"),
                    "n_predict": hoeveel,
                    "temperature": 0,
                    "cache_prompt": False,
                },
                timeout=180.0,
            ).json()
            return str(antwoord.get("content", ""))

        goed, stuk = 0, 60
        werkt_kaal, tokens_kaal = probeer(0)
        print(f"    {'0 (kaal)':>8}   {tokens_kaal:>6}   {'ok' if werkt_kaal else 'STUK'}")
        print("    notities   tokens   uitkomst")
        for _ in range(6):
            if stuk - goed <= 1:
                break
            midden = (goed + stuk) // 2
            werkt, aantal = probeer(midden)
            print(f"    {midden:>8}   {aantal if aantal is not None else '?':>6}   "
                  f"{'ok' if werkt else 'STUK'}")
            if werkt:
                goed = midden
            else:
                stuk = midden

        _, tokens_stuk = probeer(stuk)
        print(f"\n    Laatste werkende: {goed} notities ({tokens_kaal if goed == 0 else '?'} "
              "tokens)")
        print(f"    Eerste kapotte:   {stuk} notities ({tokens_stuk} tokens)")

        print("\n    Wat het model zegt als je het gewoon laat praten (geen grammatica):")
        vrij = {}
        for naam, n in (("laatste werkende", goed), ("eerste kapotte", stuk)):
            try:
                vrij[naam] = praat(n)
                print(f"      {naam:<18} {vrij[naam]!r}")
            except Exception as exc:  # noqa: BLE001 — diagnostiek
                print(f"      {naam:<18} mislukt: {exc}")

        antwoord_stuk = vrij.get("eerste kapotte", "")
        net = antwoord_stuk.strip()[:1] in schema.letters
        if net:
            print("\n    Het model geeft gewoon een letter. De logits kloppen dus; wat stuk is,")
            print("    is de gerapporteerde verdeling. Dat past bij het beeld: in de kapotte")
            print("    top-k staat de staart er nog normaal in en ontbreekt alleen de winnaar.")
        else:
            print("\n    Het model zelf praat al onzin. Dan zijn de logits stuk en zijn")
            print("    -fa off en --swa-full de volgende proeven.")

    stap("9. Welke eigenschap van de state is het eigenlijk?")
    # Stap 8 vindt de grens tussen 165 en 215 tokens. Dat is vijftig tokens
    # verschil en geen enkele ronde grens — te dichtbij om aan lengte te
    # liggen. Wat er tussen die twee states nog meer verandert is dat er voor
    # het eerst een lege regel in de state staat.
    #
    # Dat is te scheiden door varianten van gelijke lengte naast elkaar te
    # zetten waarin alleen het scheidingsteken verschilt, plus twee die de twee
    # eigenschappen los van elkaar aanzetten: alleen lengte, en alleen regelval.
    # Zonder die laatste twee blijft het een correlatie.
    if lang is not None:
        print("    Stap 7 liep door; niets te ontleden.")
    else:
        een = notitie_sjabloon.format(i=0)
        varianten = [
            ("kale state", korte_state),
            ("+ notitie, lege regel", korte_state + "\n\n" + een),
            ("+ notitie, enkele \\n", korte_state + "\n" + een),
            ("+ notitie, spatie", korte_state + " " + een),
            ("alleen lengte (spaties)", korte_state + " " + "vulling " * (len(een) // 8)),
            ("alleen lege regel", korte_state + "\n\n"),
            ("alleen enkele \\n", korte_state + "\n"),
        ]

        kop = "variant".ljust(26) + "tokens".rjust(6) + "  " + "regelval".rjust(8) + "  uitkomst"
        print("    " + kop)
        uitkomsten = {}
        for naam, state in varianten:
            tekst = prompt_van(state, "wouter bergsma")
            try:
                aantal = len(backend.tokenize(tekst))
            except BackendError:
                aantal = 0
            heeft_nl = "ja" if "\n" in state else "nee"
            try:
                r = backend.score(tekst, schema.letters, schema.grammar, cache_prompt=False)
                uitslag = f"ok    label_mass {r.label_mass:.4f}"
                uitkomsten[naam] = True
            except BackendError as exc:
                uitslag = f"STUK  {type(exc).__name__}"
                uitkomsten[naam] = False
            print(f"    {naam:<26} {aantal:>6}  {heeft_nl:>8}  {uitslag}")

        alleen_nl = uitkomsten.get("alleen lege regel")
        alleen_lengte = uitkomsten.get("alleen lengte (spaties)")
        print()
        if alleen_nl is False and alleen_lengte is True:
            print("    Bewezen: het is de regelval in de state, niet de lengte. Twee regels")
            print("    erbij zonder extra inhoud maakt het stuk; honderden tekens erbij zonder")
            print("    regelval niet. Dit hoort in §5 van het ontwerp en in een issue bij")
            print("    llama.cpp — met deze twee regels als reproductie.")
        elif alleen_nl is True and alleen_lengte is False:
            print("    Andersom: het is de lengte en niet de regelval. Bisecteer dan fijner")
            print("    tussen 165 en 215 tokens; een grens daar is vreemd genoeg om na te gaan.")
        elif alleen_nl is False and alleen_lengte is False:
            print("    Allebei maken het stuk. Dan is geen van beide de echte variabele en is")
            print("    de volgende stap de prompt tekenvoor teken afpellen tot hij weer werkt.")
        else:
            print("    Geen van beide alleen is genoeg. Kijk naar de regels hierboven: de")
            print("    variant die als eerste STUK wordt zegt waar het omslaat.")

    stap("10. Wat ontbreekt er in het kapotte antwoord, en wat brengt het terug?")
    # De kapotte top-20 telt op tot ~2e-06. Dat is geen vlakke verdeling: een
    # echte top-20 over 262k tokens kan nooit zo laag uitkomen (uniform zou al
    # 7,6e-05 zijn). Het is de echte verdeling zonder haar kop — alles behalve
    # de winnaar, die dan p ~ 0,999998 heeft. Dus: wie laat de kop weg, en
    # onder welke voorwaarden? Elke regel hieronder is één call met één
    # variabele anders. Het antwoordniveau van llama-server bevat naast de
    # lijst ook het gekozen token zelf met zijn eigen logprob; als dát wél
    # klopt terwijl de lijst hem mist, weet de server het goede antwoord en
    # rapporteert hij het alleen niet in de lijst.
    if lang is not None:
        print("    Stap 7 liep door; niets te onderzoeken.")
    else:
        kapot_state = korte_state + " " + notitie_sjabloon.format(i=0)
        kapot_prompt = prompt_van(kapot_state, "wouter bergsma")
        url = f"{args.url.rstrip('/')}/completion"

        def ruw(**extra) -> dict:
            payload = {"prompt": kapot_prompt, "n_predict": 1, "temperature": 0,
                       "cache_prompt": False, **extra}
            body = client.post(url, json=payload, timeout=120.0).json()
            entries = body.get("completion_probabilities")
            e = entries[0] if isinstance(entries, list) and entries else {}
            gekozen = e.get("token", e.get("content"))
            lp = e.get("logprob")
            if isinstance(lp, (int, float)):
                p_gekozen = math.exp(lp)
            else:
                p_gekozen = e.get("prob")
            lijst = e.get("top_logprobs")
            if not isinstance(lijst, list):
                lijst = e.get("probs") if isinstance(e.get("probs"), list) else []
            namen, kansen = [], []
            for x in lijst:
                namen.append(x.get("token", x.get("tok_str")))
                if isinstance(x.get("logprob"), (int, float)):
                    kansen.append(math.exp(x["logprob"]))
                elif isinstance(x.get("prob"), (int, float)):
                    kansen.append(x["prob"])
            # Welke tokens vallen na .strip() op dezelfde sleutel? Dat is wat
            # backend._collect ziet, en wat het tot 22-09-2026 liet
            # overschrijven in plaats van optellen.
            per_sleutel: dict[str, list[tuple[str, float]]] = {}
            for naam_tok, kans in zip(namen, kansen, strict=False):
                if isinstance(naam_tok, str):
                    per_sleutel.setdefault(naam_tok.strip(), []).append((naam_tok, kans))
            botsingen = {k: v for k, v in per_sleutel.items() if len(v) > 1}
            return {
                "gekozen": gekozen,
                "p_gekozen": p_gekozen,
                "in_lijst": gekozen in namen,
                "som": sum(kansen),
                "n": len(namen),
                "top3": namen[:3],
                "tekst": body.get("content"),
                "botsingen": botsingen,
            }

        proeven = [
            ("zoals decide(): grammatica, n_probs 20", dict(grammar=schema.grammar, n_probs=20)),
            ("geen grammatica, n_probs 20", dict(n_probs=20)),
            ("grammatica, n_probs 1", dict(grammar=schema.grammar, n_probs=1)),
            ("grammatica, n_probs 6", dict(grammar=schema.grammar, n_probs=6)),
            ("grammatica, n_probs 40", dict(grammar=schema.grammar, n_probs=40)),
            ("grammatica, post_sampling_probs", dict(grammar=schema.grammar, n_probs=20,
                                                    post_sampling_probs=True)),
        ]
        print(f"    (prompt: {len(backend.tokenize(kapot_prompt))} tokens, geen regelval)\n")
        print("    " + "proef".ljust(40) + "gekozen".ljust(10) + "p(gekozen)".ljust(12)
              + "in lijst".ljust(10) + "som lijst".ljust(12) + "top-3")
        resultaten = {}
        for naam, extra in proeven:
            try:
                r = ruw(**extra)
            except Exception as exc:  # noqa: BLE001 — diagnostiek
                print(f"    {naam:<40} mislukt: {exc}")
                continue
            resultaten[naam] = r
            p_txt = f"{r['p_gekozen']:.6f}" if isinstance(r["p_gekozen"], float) else "?"
            print(f"    {naam:<40}{str(r['gekozen'])!r:<10}{p_txt:<12}"
                  f"{'ja' if r['in_lijst'] else 'NEE':<10}{r['som']:<12.2e}{r['top3']}")
            for sleutel, leden in r["botsingen"].items():
                print(f"    {'':<40}botsing na strip op {sleutel!r}: "
                      + ", ".join(f"{tok!r} {kans:.2e}" for tok, kans in leden))

        # Fijne bisectie op lengte, met opvulling zonder regelval, zodat stap 9
        # zijn eigen grens tussen 165 en 215 tokens krijgt.
        def met_vulling(n_woorden: int) -> str:
            return korte_state + (" " + "vulling " * n_woorden if n_woorden else "")

        def werkt_met(n_woorden: int) -> tuple[bool, int]:
            tekst = prompt_van(met_vulling(n_woorden), "wouter bergsma")
            aantal = len(backend.tokenize(tekst))
            try:
                backend.score(tekst, schema.letters, schema.grammar, cache_prompt=False)
                return True, aantal
            except BackendError:
                return False, aantal

        print("\n    Fijne bisectie op lengte (opvulwoorden, geen regelval):")
        goed_w, stuk_w = 0, 60
        _, tokens_goed = werkt_met(0)
        _, tokens_stuk = werkt_met(60)
        for _ in range(7):
            if stuk_w - goed_w <= 1:
                break
            m = (goed_w + stuk_w) // 2

            ok_m, t_m = werkt_met(m)
            print(f"      {m:>3} woorden  {t_m:>5} tokens  {'ok' if ok_m else 'STUK'}")
            if ok_m:
                goed_w, tokens_goed = m, t_m
            else:
                stuk_w, tokens_stuk = m, t_m
        print(f"    Grens: laatste werkende {tokens_goed} tokens, eerste kapotte {tokens_stuk} tokens")

        # Duiding, op basis van wat er staat en niet van wat ik verwacht.
        basis = resultaten.get("zoals decide(): grammatica, n_probs 20")
        if basis and basis["in_lijst"] and basis["botsingen"]:
            print()
            print("    De server geeft de winnaar gewoon terug, en de lijst bevat tokens die")
            print("    na .strip() op dezelfde sleutel vallen (zie 'botsing' hierboven).")
            print("    Tot 22-09-2026 liet backend._collect de laatste winnen; een ' A' van")
            print("    1e-09 verderop in de lijst verving zo de 'A' van 0,999998. Dat was")
            print("    ónze bug, niet die van llama-server. _collect telt nu op.")
        zonder = resultaten.get("geen grammatica, n_probs 20")
        post = resultaten.get("grammatica, post_sampling_probs")
        print()
        if basis and isinstance(basis["p_gekozen"], float) and basis["p_gekozen"] > 0.5 \
                and not basis["in_lijst"]:
            print("    De server WEET het antwoord: op het antwoordniveau staat het gekozen")
            print(f"    token {basis['gekozen']!r} met p = {basis['p_gekozen']:.6f}. Alleen de")
            print("    lijst top_logprobs mist hem. Dat is een rapportagebug in llama-server,")
            print("    geen modelprobleem. Werkbare fix in backend.py: het gekozen token uit")
            print("    het antwoord zelf meenemen in de verdeling als de lijst hem mist —")
            print("    het is dezelfde softmax, dus dat is geen hernormaliseren over een rest.")
        if zonder and zonder["in_lijst"] and basis and not basis["in_lijst"]:
            print("    Zonder grammatica staat de winnaar wél in de lijst. De grammatica lokt")
            print("    het dus uit. Voor scoring is de grammatica sowieso overbodig: we lezen")
            print("    de verdeling, niet het gekozen token. Weglaten is dan de schoonste fix.")
        if post and post["in_lijst"] and basis and not basis["in_lijst"]:
            print("    Met post_sampling_probs staat de winnaar wél in de lijst.")

    stap("Oordeel")
    if fouten:
        print(f"  {fouten} controle(s) gefaald — zie hierboven. Pas decide/backend.py aan "
              "vóór je verder bouwt aan stap 5.")
        return 1
    print("  Alle aannames van decide/backend.py kloppen op deze build.")
    print(f"  Noteer de versie in requirements-decide.txt (responsvorm: {vorm}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
