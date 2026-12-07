STATO: BOZZA - round 1 corretto, in attesa del round 2

# Feature Specification: difetti dell'economia emersi con le nascite

**Feature Branch**: `20261207-124452-economy-newborn-price-defects`

**Created**: 2026-12-07

**Status**: Draft (fase 2). Disegno in tre passi in `design-three-steps.md`. Audit avversariale round 1: NOT CONVERGED; i rilievi sono corretti in questa revisione (sezione «Revisione dopo l'audit round 1»). Il ciclo di audit ha un tetto di 4 round (D-11).

**Input**: correggere i difetti dell'economia emersi quando le nascite sono cablate nel ciclo dei tick: il neonato che produce lusso, il ciclo dei prezzi a quantità fisse, l'avviso di non convergenza che cita una causa sbagliata.

**Contratto API**: **contratto invariato**. Nessuna rotta, nessun campo di risposta, nessun valore di enum, nessuno stato HTTP cambia. Cambiano i valori dei prezzi e delle quantità che le API già espongono, non la loro forma. Il contratto di integrazione fra economia e demografia di §3.3 (`compute_subsistence_threshold`) resta invariato nella firma e nel significato.

## Contesto

Questa spec nasce dalla diagnosi del 2026-11-26 (`Diario/2026/11/2026-11-26/epocha-becker-riferimento/diagnosi-economia.md`, parti 1 e 2). La diagnosi ha misurato, nel mondo della misura SC-006 (fondatori tutti contadini, era pre-industriale, tick mensili), tre catene di difetti, che chiamo come lei:

- **D-B**: un neonato ha ruolo `child`, che non è fra i cinque ruoli mappati di `_ROLE_PRODUCTION` (`economy/template_loader.py:99-105`), e produce dal tick di nascita attraverso il ripiego di `economy/production.py:186-190`. Il ripiego sceglie il bene con la `scale` più alta, ma nessun bene ha `scale` (`economy/initialization.py:137-147` la omette di proposito), quindi decide l'ordine delle chiavi JSONB e il neonato produce `luxury`.
- **D-A**: `tatonnement_prices` (`economy/market.py:74-177`) calcola offerta e domanda una sola volta, prima del ciclo, e poi applica a ogni bene la correzione p ← p·(1 + 0,03·z/S) con z e S fissi. Il ciclo si ferma alla prima iterazione in cui ogni bene ha |z|/S ≤ 1%; se anche un solo bene resta fuori tolleranza, il ciclo continua fino a 100 iterazioni e ogni bene squilibrato riceve 100 volte la stessa correzione, cioè il fattore (1 + 0,03·z/S)¹⁰⁰. Ho ricalcolato i valori: con z/S = −0,01 il fattore per iterazione è 0,9997 e dopo 100 iterazioni 0,970; il fattore 0,97¹⁰⁰ = 0,0476 vale solo per z/S = −1, cioè domanda nulla; per arrivare al tetto di 100 volte il prezzo di partenza serve z/S ≥ 1,571, perché (1 + 0,03·1,571)¹⁰⁰ = 100. Il limite di ±50% per iterazione (`MAX_CHANGE_RATIO`) entra in gioco solo per |z/S| > 16,7. Non è un tâtonnement, perché la domanda non viene mai rivalutata al prezzo nuovo. L'avviso (`market.py:171-176`) esce a ogni tick in cui un bene resta squilibrato e attribuisce la non convergenza a Scarf (1960), che non c'entra.
- **D-C**: gli ordini sono dimensionati ai prezzi di inizio tick e regolati ai prezzi d'equilibrio; la guardia MKT-7 (`economy/engine.py:402-419`) impedisce solo il contante negativo, quindi un compratore può spendere tutto il contante a un prezzo molte volte superiore a quello su cui ha dimensionato la domanda.

Insieme, al tick 3 della run a 2.000 fondatori la massa monetaria è passata da 35.104,6 a 74.066,3 e la ricchezza mediana delle donne in coppia è scesa da 17,88 a 0,10 entro il tick 5 (diagnosi, parte 1). Su `develop`, dopo il merge del Plan 4 della demografia, le nascite sono nel ciclo dei tick e la catena completa è presente. Ho verificato che `market.py`, `production.py` e `initialization.py` della base del ramo (`f8fe4d3`) contengono il codice citato dalla diagnosi, e che `develop` a `cd1508a` non cambia il codice dell'economia.

## Perimetro

Dentro: D-B (età minima di produzione con il predicato del corso della vita, ripiego deterministico), D-A (sgombero dei prezzi per bene con la domanda ricalcolata al prezzo), D-C (ordini dimensionati al prezzo di sgombero), la rimozione dell'avviso fuorviante, gli aggiornamenti dei whitepaper in italiano e in inglese nei punti elencati da FR-015.

Fuori, e lo dico perché ognuno di questi punti è stato considerato:

- un modello di scorte, deperimento o domanda precauzionale per il bene essenziale (domanda 6 del dossier): serve a dare al cibo un prezzo positivo in un mondo in eccesso permanente d'offerta, ma è un modello nuovo con fonti proprie;
- il cambio dell'unità della soglia di sussistenza di §3.3 (domanda 7): tocca il contratto di integrazione e la spec di Becker parcheggiata;
- il mondo della misura SC-006 (domanda 9): è una decisione di progetto dell'utente sul ramo della fecondità coniugale;
- le chiavi del lavoro per era (età d'inizio per era, partecipazione fra 10 anni e l'età adulta, pensione): work item già previsto dalla spec del corso della vita;
- il pooling familiare del consumo (domanda 4): resta il comportamento di oggi, dichiarato;
- la valutazione di V ai prezzi della zona quando un bene va al tetto (approccio A ratificato): la dichiaro con la sua dimensione fra i limiti (D-10), non la cambio;
- `minor_agent_ids` e la selezione di chi delibera: restano alla FR-003 del corso della vita, e questa spec non le tocca;
- l'`except Exception: pass` dello step 8c di `engine.py`: nota aperta preesistente fra le decisioni ratificate, fuori perimetro.

## Confine con la spec del corso della vita

La spec `specs/20261029-093933-agent-life-course/spec.md` (ramo `origin/20261029-093933-agent-life-course`, approvata con D-29-6, emendata con D-29-35, non implementata) contiene la FR-007: «in `economy/production.py`, un agente sotto i 10 anni produce 0», euristica regolabile. La sua FR-001b impone che ogni soglia d'età che decide una regola si confronti in un solo modo, come limite intero su `birth_tick` calcolato con la conversione di `_fertile_window_filter`, mai con la lettura in virgola mobile `age_in_years`; per gli agenti con `birth_tick` nullo il confronto usa la colonna intera `age`. La sua FR-003 applica la regola anche senza demografia attiva. Il suo `plan.md` (PD-01, PD-06) nomina il predicato: `CHILDHOOD_END_YEARS` e `at_least_adolescent_filter` in `demography/orchestrator.py`, accanto a `age_in_years`, con il limite `_fewest_ticks_to_reach`.

La Trinità ha deciso (decisione A) che **questo work item consegna la FR-007** con esattamente quel predicato. Creo qui `CHILDHOOD_END_YEARS` e `at_least_adolescent_filter` con la semantica di PD-06, e il corso della vita li riusa invece di crearli. L'unica differenza è la forma degli argomenti: qui la funzione riceve tick, durata del tick e accelerazione, perché l'`AgeClock` del suo PD-03 non esiste ancora; quando il corso della vita introduce l'`AgeClock`, cambia la firma e non il predicato.

Il meccanismo con cui l'economia riceve la regola è diverso da quello del piano del corso della vita, per la ragione del critico 2 del disegno: la demografia importa già l'economia (`demography/context.py:14-15`), quindi l'economia non può importare la demografia senza un ciclo fra le due app. Il PD-13 e il PD-14 di quel piano (lo stadio passato a `compute_agent_output` e `age_clock_for` chiamato dentro `economy/engine.py`) creerebbero proprio quell'importazione e farebbero fallire SC-011 di questa spec. Qui lo strato di simulazione, che importa già la demografia (`simulation/engine.py:38`), chiede alla demografia gli id dei bambini e li passa all'economia. Al suo prossimo emendamento la spec del corso della vita deve quindi: sostituire la FR-007 con un rimando a questa spec; spostare `CHILDHOOD_END_YEARS` e `at_least_adolescent_filter` da «NEW» a «CHANGED» nella tabella dei file del piano; sostituire PD-13 e PD-14 con il passaggio degli id già consegnato qui. Lo dico come dato in ingresso per quella spec, non lo decido per lei.

Questa spec non rimuove e non modifica `minor_agent_ids`: la sua sostituzione con il filtro SQL resta alla FR-003 del corso della vita. Fino a quel merge convivono due regole d'età con due soglie diverse e due scopi diversi: `minor_agent_ids` (sotto `adulthood_age`, ciclo decisionale) e `at_least_adolescent_filter` (sotto 10 anni, produzione). È un limite dichiarato, non un secondo confronto della stessa soglia.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Un neonato non produce e non trasferisce la moneta dei contadini (Priority: P1)

Un ricercatore avvia una simulazione con demografia ed economia attive. Nascono agenti durante la run. Finché restano sotto i 10 anni non producono nulla, quindi non nasce un'offerta di lusso dal nulla, il prezzo del lusso non sale al tetto e la massa monetaria non raddoppia.

**Why this priority**: è il primo anello della catena misurata; da solo spiega il raddoppio di M e il crollo della ricchezza.

**Independent Test**: un mondo di 200 contadini su due zone più alcuni agenti `child` nati al tick 1; si esegue `run_economy` per 6 tick e si misurano produzione dei bambini, M e contante mediano.

**Acceptance Scenarios**:

1. **Given** un agente di 0 anni con ruolo `child` e un adulto con ruolo `farmer` nella stessa zona, **When** gira il passo di produzione, **Then** il bambino produce 0, non riceve un `AgentInventory` nuovo e non genera righe `EconomicLedger` di produzione; la produzione del contadino è identica a quella di prima della modifica entro 1e-9.
2. **Given** un mondo mensile, con L = `_fewest_ticks_to_reach(CHILDHOOD_END_YEARS, 730, 1.0)` = 120 tick, e due agenti con `tick − birth_tick` pari a L − 1 e a L, **When** gira il passo di produzione al tick `tick`, **Then** il primo non produce e il secondo produce con il ripiego dei ruoli non mappati.
3. **Given** una simulazione senza demografia attiva, con un agente di `birth_tick` nullo e colonna `age` = 9 e uno con `age` = 10, **When** gira il passo economico, **Then** il primo non produce e il secondo sì: la regola si applica anche senza demografia, sulla colonna `age` per i `birth_tick` nulli e su `birth_tick` per gli altri, come la FR-003 del corso della vita.

---

### User Story 2 - Un ruolo non mappato produce il cibo, deciso dal modello e non dall'archiviazione (Priority: P1)

Un ricercatore genera un mondo con l'LLM; i ruoli sono testo libero («villager», «citizen», «soldier»). Ogni agente con un ruolo fuori dalla mappa produce il bene essenziale dell'era, con lo stesso risultato su ogni database e a ogni run.

**Why this priority**: senza questa correzione un adolescente dai 10 anni e ogni agente con un ruolo non mappato producono il primo bene in ordine di chiavi JSONB, un ordine che PostgreSQL non garantisce. `world/generator.py:59` chiede all'LLM un «role in society» libero, senza elenco ammesso, con ripieghi `villager` (`:180`) e `citizen` (`:409`) fuori dalla mappa; quanti agenti di un mondo generato cadano nel ripiego non l'ho misurato, perché dipende dalle risposte dell'LLM.

**Independent Test**: un agente con ruolo `villager` in una zona il cui `production_config` ha le chiavi inserite in ordini diversi; il bene prodotto è sempre lo stesso.

**Acceptance Scenarios**:

1. **Given** un agente adulto con ruolo `villager`, **When** gira il passo di produzione, **Then** produce `subsistence` con `skill_weight` 0,8.
2. **Given** due `production_config` con le stesse chiavi in ordine diverso, **When** si calcola l'output dello stesso agente, **Then** bene e quantità sono identici.
3. **Given** un mondo in cui tutti gli agenti hanno ruolo `villager` o `citizen`, **When** girano 6 tick, **Then** V, M e i prezzi stanno nei limiti di SC-013.

---

### User Story 3 - I prezzi sgomberano il mercato con la domanda valutata al prezzo (Priority: P1)

Il prezzo di ogni bene è quello a cui la domanda, ricalcolata a quel prezzo, uguaglia l'offerta; quando nessun prezzo nell'intervallo ammesso sgombera, il prezzo va al limite dichiarato e il razionamento ratificato distribuisce l'offerta. Gli ordini si dimensionano al prezzo a cui si regolano.

**Why this priority**: è D-A, e con esso D-C; senza, uno squilibrio relativo di 1,571 o più manda un prezzo al tetto in un solo tick.

**Independent Test**: test unitari sulla funzione di sgombero con domande note in forma chiusa.

**Acceptance Scenarios**:

1. **Given** un bene non essenziale con offerta S e agenti con quota di bilancio b_i, nessuno al tetto di 5 unità e nessuno vicino alla soglia di 0,01 unità (SC-002), **When** si calcola il prezzo, **Then** vale Σb_i / S entro una tolleranza relativa di 1e-6.
2. **Given** un bene essenziale con offerta maggiore della domanda a ogni prezzo, **When** si calcola il prezzo, **Then** vale `MIN_PRICE` (bene libero).
3. **Given** un bene essenziale in penuria con compratori che hanno contante, **When** si calcola il prezzo, **Then** è il prezzo interno a cui Σ min(lacuna_i, contante_i / p) = S, sotto il tetto.
4. **Given** un mercato qualsiasi, **When** si regolano gli scambi, **Then** la spesa discrezionale di ogni compratore non supera il 10% del suo contante di inizio regolamento più 1e-9.

---

### Edge Cases

- **Offerta e domanda nulle**: il prezzo resta quello del tick precedente, come oggi (`market.py:115-120`).
- **Offerta nulla e domanda positiva**: prezzo al tetto, nessuno scambio, come oggi nell'esito (`market.py:122-131`). Se nello stesso tick la zona ha prodotto quel bene (tutta la produzione trattenuta come riserva sotto 1 unità), V lo valuta al tetto: limite dichiarato con la sua dimensione (D-10).
- **Domanda piatta uguale all'offerta su un intervallo di prezzi** (tutti i compratori al tetto di 5 unità): se D(p_prev) − S = 0 esattamente, si tiene il prezzo del tick precedente; altrimenti decide `brentq`, che è deterministico. Non esiste una regola dell'«estremo più vicino».
- **Domanda discontinua** per la soglia minima di 0,01 unità della domanda discrezionale (`market.py:319`): la radice cade sul salto e |D(p*) − S| può arrivare alla somma dei salti degli agenti che attraversano la soglia in p*, cioè 0,01 per agente; il razionamento proporzionale ratificato distribuisce l'offerta. SC-002 esclude quel caso dalla sua tolleranza e SC-003 lo prova a parte.
- **Agente sotto i 10 anni con un `AgentInventory` già creato** prima della correzione: smette di produrre; scorte e contante restano suoi e partecipano al mercato come oggi.
- **Agente con `birth_tick` nullo**: la regola d'età legge la colonna intera `age`, che senza demografia non avanza (limite dichiarato).
- **Template con più beni essenziali**: il ripiego produce il primo in ordine alfabetico del codice; oggi ogni template ne ha uno solo (`template_loader.py:24-30`).
- **Template senza beni essenziali**: il ripiego restituisce `("subsistence", 0.0)` come il ramo di oggi per `production_config` vuoto (`production.py:191-192`), cioè nessuna produzione.

## Fondamenti scientifici

**Che cosa sono i mercati di Epocha.** Ho verificato nel codice che la quantità discrezionale di un bene dipende solo dal suo prezzo (`market.py:296-321`: una quota fissa del 10% del contante, divisa fra i beni con pesi costanti, diviso il prezzo del bene, con tetto di 5 unità), che la domanda essenziale è la lacuna fisica sotto 1 unità (`:283-286`) e che l'offerta sono le scorte sopra la riserva (`:266-279`). La separabilità c'è perché il contante sta fuori dai mercati dei beni: ogni agente porta al mercato un bilancio nominale fissato prima dello sgombero, e nessuna domanda dipende dal prezzo di un altro bene. Il sistema è quindi un insieme di **equilibri parziali, uno per bene**, ciascuno con eccesso di domanda non crescente nel proprio prezzo. Non è un equilibrio generale walrasiano: la legge di Walras non vale, perché il valore delle offerte non finanzia le domande dello stesso tick, e la spec non pretende che valga.

**Il processo di aggiustamento valuta l'eccesso di domanda al prezzo corrente.** Nel processo di Walras (1874) il prezzo si corregge nella direzione dell'eccesso di domanda valutato al prezzo annunciato; la forma continua dp/dt = k·z(p) e l'analisi della stabilità di un singolo mercato sono di Samuelson (1941): per un mercato a una dimensione la condizione di stabilità è dz/dp < 0. In ogni formulazione z è una funzione del prezzo e va ricalcolata a ogni passo. Il ciclo di `market.py` tiene z fisso, quindi non è quel processo e la sua «non convergenza» non dice nulla sulla stabilità. Per un mercato a una dimensione con z non crescente l'equilibrio, se esiste nell'intervallo ammesso, è unico (a meno di intervalli piatti) e il processo vi converge: calcolare la radice direttamente dà lo stesso prezzo, senza un tasso di aggiustamento e senza un numero di iterazioni. Arrow e Hurwicz (1958) e Arrow, Block e Hurwicz (1959) studiano la stabilità del tâtonnement in equilibrio generale, il secondo con l'ipotesi di sostituti lordi; li cito solo come contesto, perché il caso di Epocha è più semplice e non ne ha bisogno.

**Il caveat di Scarf non si applica.** Gli esempi di instabilità globale di Scarf (1960) riguardano un'economia di scambio in equilibrio generale con beni complementari, in cui la domanda di ciascun bene dipende dai prezzi degli altri. In Epocha quegli effetti incrociati non esistono per costruzione della domanda, quindi l'instabilità di Scarf non può presentarsi. Il whitepaper la cita come motivo del tetto di iterazioni (§3.6 e §4.8, equazione 4.43); con questa spec il riferimento resta, ma per dire perché non serve, e torna rilevante solo se un work item futuro introduce effetti di prezzo incrociati (ad esempio un sistema di domanda completo come quello di Deaton e Muellbauer 1980, già citato in §4.8 come modello pieno che l'euristica approssima).

**L'offerta è perfettamente anelastica.** L'offerta di ogni agente sono le sue scorte sopra la riserva di 1 unità per i beni essenziali e tutte le scorte per gli altri (`market.py:266-279`), senza prezzo di riserva: chi offre vende a qualunque prezzo. È questo che, insieme alla domanda essenziale limitata alla lacuna, produce il bene libero. Lo dichiaro fra le assunzioni.

**I beni in eccesso d'offerta a ogni prezzo hanno prezzo zero.** Con la libera disposizione, un bene la cui offerta supera la domanda a ogni prezzo ha prezzo d'equilibrio zero (Arrow e Debreu 1954). In Epocha il prezzo non può scendere sotto `MIN_PRICE` = 0,01 (`market.py:40`), che è una guardia numerica dichiarata e regolabile (§4.8, tabella dei parametri), non un valore del modello. Nel mondo di SC-006, dove nessuno ha una lacuna di cibo e le scorte crescono di circa 0,17 unità a testa per tick (diagnosi, sintomo 1), il cibo è un bene libero e il suo prezzo è la guardia. Questa spec rende esplicito quel fatto invece di nasconderlo dietro la velocità del ciclo.

**La domanda effettiva rispetta il vincolo di bilancio.** Un consumatore non domanda ciò che non può pagare: è la definizione della domanda marshalliana, che massimizza l'utilità sull'insieme di bilancio. Non cito un capitolo di manuale perché in questa revisione non ho potuto verificarne uno; lo segnalo come fonte mancante per il round 2. Oggi la domanda essenziale è la lacuna fisica, indipendente dal contante; la guardia MKT-7 applica il vincolo solo dopo lo sgombero, quindi la domanda di chi non può pagare (un neonato con contante zero, un povero in penuria) spinge il prezzo senza poter comprare. Con il vincolo nella domanda, in penuria il prezzo si ferma dove il contante dei compratori esaurisce l'offerta, che è il comportamento che la guardia già impone allo scambio. La conseguenza sulla moneta è un limite dichiarato (D-10): nel ramo interno p* ≤ C_b / S, dove C_b è il contante dei compratori con lacuna, quindi la moneta che V crea sul bene essenziale è al più (Q / S)·C_b per tick.

**L'età minima di produzione è un'euristica regolabile.** La soglia di 10 anni è quella della FR-007 approvata nella spec del corso della vita, che la dichiara euristica: nessuna fonte verificata fissa un'età a cui la produzione è nulla in ogni era, e Humphries (2010) documenta il lavoro minorile in Inghilterra fra il 1790 e il 1850. Il confronto è quello della sua FR-001b, un limite intero su `birth_tick`. Non aggiungo fonti: riprendo la regola approvata con il suo stato.

**Il ripiego sul bene essenziale è un valore di progetto.** Un agente senza mestiere dichiarato produce il bene di sussistenza perché è l'offerta fisica di cibo della popolazione: in un'economia pre-industriale chi non ha un mestiere specializzato lavora la terra o il cibo della propria casa, e il modello deve contare quella produzione nel cibo disponibile, non in un bene scelto a caso. Non ho una fonte verificata che quantifichi questa quota per le quattro ere; lo dichiaro come valore di progetto regolabile, deterministico e uguale in tutti i template, e SC-013 ne misura l'effetto su un mondo di soli ruoli non mappati.

### Fonti e stato di verifica

| Fonte | Affermazione usata | Stato |
|---|---|---|
| Walras, L. (1874). *Éléments d'économie politique pure*. | Il processo di aggiustamento del prezzo sull'eccesso di domanda | già citato in §4.8 e in `market.py`, auditato |
| Samuelson, P. A. (1941). The stability of equilibrium: comparative statics and dynamics. *Econometrica*, 9(2), 97-120. | Forma dp/dt = k·z(p); condizione di stabilità di un mercato singolo, dz/dp < 0 | dati bibliografici confermati dal revisore del round 1; testo primario **non letto** da me |
| Arrow, K. J., Hurwicz, L. (1958). On the stability of the competitive equilibrium, I. *Econometrica*, 26(4), 522-552. | Solo contesto: stabilità del tâtonnement in equilibrio generale | volume, numero e pagine verificati; contenuto **non verificato** sul testo |
| Arrow, K. J., Block, H. D., Hurwicz, L. (1959). On the stability of the competitive equilibrium, II. *Econometrica*, 27(1), 82-109. | Solo contesto: stabilità globale con sostituti lordi | **non verificato**: dati bibliografici da memoria, da controllare nel round 2 |
| Scarf, H. (1960). Some examples of global instability of the competitive equilibrium. *International Economic Review*, 1(3), 157-172. | Instabilità globale con beni complementari in equilibrio generale | già citato; ho verificato che l'esempio usa preferenze a complementi perfetti; numero di consumatori e pagine **non verificati** |
| Arrow, K. J., Debreu, G. (1954). Existence of an equilibrium for a competitive economy. *Econometrica*, 22(3), 265-290. | Prezzo zero per i beni in eccesso d'offerta con libera disposizione | **non verificato** sul testo primario |
| Humphries, J. (2010). *Childhood and Child Labour in the British Industrial Revolution*. Cambridge University Press. | Lavoro minorile 1790-1850, motivo per cui la soglia è un'euristica | ripreso dalla spec del corso della vita, che ne ha verificato solo l'affermazione qualitativa |
| Deaton, A., Muellbauer, J. (1980). An almost ideal demand system. *American Economic Review*, 70(3), 312-326. | Modello pieno con effetti incrociati che l'euristica non ha | già citato in §4.8 |

Mas-Colell, Whinston e Green (1995) è tolto: non ho potuto verificare un capitolo. Tutte le fonti sono usate solo per le idee, senza testo copiato. Le voci nuove (Samuelson 1941, Arrow e Hurwicz 1958, Arrow, Block e Hurwicz 1959, Arrow e Debreu 1954, Humphries 2010) entrano nella bibliografia §13 dei due whitepaper solo dopo la verifica del round 2; una voce che resta non verificata non entra.

## Requirements *(mandatory)*

### Functional Requirements

**Produzione (D-B)**

- **FR-001**: `demography/orchestrator.py` definisce `CHILDHOOD_END_YEARS = 10.0`, con il nome e il posto del PD-01 del piano del corso della vita, e con un commento che la dichiara euristica regolabile, cita Humphries (2010) come ragione e rimanda alla FR-007 del corso della vita. È l'unica copia del valore: l'economia non ne tiene una propria (la costante `MIN_PRODUCTION_AGE_YEARS` della bozza è tolta).
- **FR-002**: `demography/orchestrator.py` definisce `at_least_adolescent_filter(tick, tick_duration_hours, acceleration) -> Q`, che restituisce `Q(birth_tick__lte=tick − edge) | Q(birth_tick__isnull=True, age__gte=CHILDHOOD_END_YEARS)` con `edge = _fewest_ticks_to_reach(CHILDHOOD_END_YEARS, tick_duration_hours, acceleration)`, un intero calcolato in Python: il predicato del PD-06 del corso della vita e della sua FR-001b, mai `age_in_years` in virgola mobile. Prima della ricerca del limite la funzione controlla solo che `tick_duration_hours · acceleration` sia positivo e altrimenti solleva l'eccezione `NonPositiveTickError` già esistente; non applica il controllo `dt ≤ 1` di `years_per_tick`, perché la regola vale anche per simulazioni senza demografia con tick più lunghi di un anno (PD-04 del corso della vita). La stessa app espone `child_agent_ids(simulation, tick) -> set[int]`: gli id dei vivi della simulazione esclusi da quel filtro, con una sola query (`Agent.objects.filter(simulation=..., is_alive=True).exclude(at_least_adolescent_filter(...))`), durata del tick da `_tick_duration_hours` e accelerazione da `_age_clock` con il template di `_load_simulation_template` (1,0 se il template manca). Non controlla `is_demography_enabled`: la regola si applica anche senza demografia, come la FR-003 del corso della vita. `minor_agent_ids` non cambia.
- **FR-003**: `process_economy_tick_new` riceve un argomento con l'insieme degli id che non producono in questo tick (default: vuoto). Un agente in quell'insieme salta il passo di produzione: niente output, niente `AgentInventory` creato, niente riga `EconomicLedger` di produzione, niente voce in `agent_outputs`. Tutti gli altri passi lo trattano come oggi.
- **FR-004**: i due chiamanti di `process_economy_tick_new` in `simulation/engine.py`, `run_economy` (che è anche il passo economico del ciclo Celery, chiamato da `simulation/tasks.py:46`) e `SimulationEngine.run_tick`, calcolano l'insieme con `child_agent_ids` e lo passano. Nessun modulo di `economy/` importa `demography/`.
- **FR-005**: nel ripiego dei ruoli non mappati di `compute_agent_output` il bene prodotto è il bene essenziale del template; con più beni essenziali, il primo in ordine alfabetico del codice; senza beni essenziali, nessuna produzione. Il motore passa l'insieme dei codici essenziali che già calcola (`essential_good_codes`, `engine.py:226`). Il criterio `max(..., key=scale)` è eliminato. `skill_weight` del ripiego resta 0,8.
- **FR-006**: la docstring di `compute_agent_output` e quella del modulo descrivono il ripiego (offerta fisica di cibo) e il fatto che l'età la decide il chiamante, in inglese, con il rimando alle fonti di questa spec; la docstring di `at_least_adolescent_filter` nomina FR-001b del corso della vita e `child_agent_ids`.

**Prezzi (D-A) e regolamento (D-C)**

- **FR-007**: la quantità desiderata da un agente per un bene a un prezzo dato è calcolata da un solo aiutante in `market.py`, usato sia da `collect_supply_and_demand` sia dalla curva di domanda di FR-008: per un bene essenziale min(lacuna sotto `SUBSISTENCE_NEED_PER_AGENT`, contante / prezzo); per un bene non essenziale min(`_MAX_DISCRETIONARY_DEMAND`, quota di bilancio / prezzo), azzerata sotto 0,01 unità come oggi, ed esclusa per i beni che l'agente offre (correzione R3-2, invariata).
- **FR-008**: `tatonnement_prices` è sostituita da una funzione di sgombero per bene. Per ogni bene, in ordine alfabetico del codice, con S l'offerta (indipendente dal prezzo) e D(p) la domanda aggregata ricalcolata con FR-007, l'ancora del tetto come oggi (prezzo base del template se c'è, altrimenti prezzo di inizio tick, correzione MKT-6), applica nell'ordine: (a) S e domanda nulle: prezzo invariato; (b) S nulla e domanda positiva: prezzo al tetto; (c) D(`MIN_PRICE`) ≤ S: prezzo `MIN_PRICE` (bene libero); (d) D(tetto) ≥ S: prezzo al tetto (penuria anche al tetto, razionamento); (e) se D(p_prev) − S = 0 esattamente, p_prev; (f) altrimenti la radice di D(e^x) − S = 0 nella variabile x = ln p con `scipy.optimize.brentq(f, ln MIN_PRICE, ln tetto, xtol=1e-9, maxiter=96)` e `rtol` lasciato al valore predefinito di scipy. `xtol = 1e-9` su ln p dà un errore relativo sul prezzo di circa 1e-9, una guardia numerica dichiarata. `maxiter = 96` fa sì che le valutazioni di D per bene e per zona siano al più 100: due per i controlli dei rami (c) e (d), più le chiamate di `brentq`, che ho contato in maxiter + 2 (gli estremi più una per iterazione) su scipy 1.17.1, da ricontare sulla 1.14.1 fissata nei requisiti. Nelle prove numeriche su 1.000 agenti la radice ha richiesto da 10 a 16 valutazioni in tutto, il revisore ne ha misurate da 11 a 30.
- **FR-009**: la funzione di FR-008 restituisce, oltre ai prezzi, per ogni bene quale ramo ha deciso il prezzo, così che i test e il log possano distinguere bene libero, penuria al tetto, assenza di mercato, prezzo invariato e radice interna. Il motore non usa altri valori di ritorno.
- **FR-010**: dopo lo sgombero il motore richiama `collect_supply_and_demand` ai prezzi di sgombero e regola gli scambi con quegli ordini. `execute_trades`, l'ordinamento essenziali-prima (`engine.py:379-384`, contratto ratificato) e la guardia MKT-7 (`engine.py:402-419`) restano invariati; la guardia resta come difesa per il solo caso in cui spesa essenziale e discrezionale dello stesso agente superano insieme il contante.
- **FR-011**: l'avviso «Tatonnement did not converge ... (Scarf 1960)» è eliminato insieme al ciclo. I rami (b), (c) e (d) di FR-008 sono esiti del modello, non anomalie: il motore li registra a livello `DEBUG` con zona, bene e ramo. `brentq` non ha un'eccezione propria: solleva il `ValueError` predefinito di Python quando gli estremi hanno lo stesso segno e il `RuntimeError` predefinito quando non converge entro `maxiter` (verificato su scipy 1.17.1). Con i rami (c) e (d) già esclusi gli estremi hanno segno opposto per costruzione, quindi nessuno dei due deve accadere; il codice non li cattura, il tick si interrompe e il difetto si vede. Nessun `except Exception` e nessun `except` che li ingoi.
- **FR-012**: le costanti `ADJUSTMENT_RATE`, `MAX_ITERATIONS` e `MAX_CHANGE_RATIO` sono eliminate, e con loro `CONVERGENCE_THRESHOLD`: ho verificato con una ricerca su `epocha/` che nessun modulo fuori da `market.py` le legge (le `MAX_ITERATIONS` di `demography/truncated_moments.py` sono costanti distinte). I test che chiamano `tatonnement_prices` (`economy/tests/test_market.py:12-81`) si riscrivono sulla funzione nuova, conservando le loro asserzioni di principio (direzione del prezzo, prezzi positivi, tetto ancorato al prezzo base). Il test della guardia MKT-7 (`TestSettlementAffordability::test_buyer_trade_spend_bounded_by_cash`, `economy/tests/test_engine.py:624-660`) si riscrive come dice SC-005, perché sul codice nuovo il suo caso non attiva più la guardia. `MIN_PRICE`, `MAX_PRICE_RATIO`, `EPSILON`, `SUBSISTENCE_NEED_PER_AGENT`, `_MAX_DISCRETIONARY_DEMAND`, `_DISCRETIONARY_SPEND_FRACTION` e `_MIN_PRICE_ELASTICITY` restano con i valori di oggi.
- **FR-013**: la docstring del modulo `market.py` sostituisce l'avvertenza su Scarf con la ragione per cui non si applica (equilibri parziali separabili, contante fuori dai mercati), cita Samuelson (1941) per la radice come limite del processo a una dimensione e Arrow e Debreu (1954) per il bene libero, e dichiara l'offerta anelastica e la valutazione di V al tetto (D-10).

**Determinismo e documentazione**

- **FR-014**: il passo economico resta deterministico dati i suoi input: beni in ordine alfabetico, agenti in ordine di id, nessuna dipendenza dall'ordine delle chiavi JSONB. Le decisioni ratificate sul determinismo restano valide.
- **FR-015**: nello stesso commit del codice, in italiano e in inglese, i whitepaper si aggiornano in ogni punto che cita il ciclo a iterazioni fisse, il tâtonnement come processo del codice o Scarf. Ho verificato i punti su `origin/develop` a `cd1508a` (righe inglesi / italiane): Abstract (36 / 36); §3.6 (565-570 / 602-607: tâtonnement, tetto di iterazioni, Scarf); §4.2.1 (1244 / 1286: «Walrasian tatonnement of §3.6»); §4.8 (2287, 2297-2301, 2323, 2336 / 2361, 2371-2375, 2397, 2410: ciclo, equazione 4.43, tabella dei parametri, algoritmo); §6.1 (2454 / 2528: riga della tabella dei parametri); §7.1 (2497 / 2571: «regime di tâtonnement» fra i target di validazione); §12 Conclusioni (2937 / 2767); §13 (Scarf, 3390 / 3186, resta). Il revisore aveva attribuito le righe 2497 e 2937 a §6.2: sono in §7.1 e §12. Si aggiornano anche §3.3 (una frase sulla soglia al pavimento in eccesso d'offerta) e §11, come descritto in «Aggiornamenti richiesti al whitepaper».
- **FR-016**: la build map registra l'apertura del work item e, alla chiusura, lo stato, nello stesso commit del lavoro che descrive (regola del progetto).

### Key Entities

Nessuna entità nuova e nessuna migrazione. Toccati: `ZoneEconomy.market_prices` (valori), `AgentInventory` (non creato per gli agenti sotto i 10 anni), `EconomicLedger` (nessuna riga di produzione per loro).

## Success Criteria *(mandatory)*

### Measurable Outcomes

Ogni criterio si dimostra con un test scritto prima del codice e visto rosso sul codice di oggi, salvo dove dico il contrario. I test girano nel contenitore Docker del progetto, con scipy 1.14.1 di `requirements/base.txt`; la `.venv` locale ha scipy 1.17.1 e non è l'ambiente di riferimento.

- **SC-001 (riproduzione dello scenario della diagnosi, percorso Celery)**: un test d'integrazione costruisce il mondo della diagnosi in piccolo: 200 fondatori con `role="farmer"` e `social_class="working"` su due zone, `initialize_economy` con il template `pre_industrial`, demografia attiva con tick mensili (`tick_duration_hours = 730`, come lo script SC-006), un `Government`, e 4 agenti `child` con `birth_tick` uguale al tick 1. Chiama `run_economy` per i tick 1-6, avanzando `current_tick` fra una chiamata e l'altra: così copre FR-004 sul percorso che `simulation/tasks.py:46` usa nel ciclo Celery. Registra per ogni tick la massa monetaria M, il prezzo di `subsistence` e di `luxury` in ogni zona e il contante mediano dei fondatori. Sul codice di oggi il test deve essere rosso su almeno una delle asserzioni seguenti; dopo la correzione verde su tutte:
  - (a) nessuna riga `EconomicLedger` di produzione per gli agenti `child`, in nessun tick;
  - (b) |M(3) − M(2)| / M(2) ≤ 0,01 (la diagnosi a 2.000 fondatori misura +111%);
  - (c) nessuno scambio di `luxury` in nessun tick;
  - (d) contante mediano dei fondatori al tick 6 ≥ 0,95 volte quello del tick 2 (la diagnosi misura 0,043 contro 17,2);
  - (e) il prezzo di `subsistence` vale `MIN_PRICE` dal tick 1 in entrambe le zone e il log `DEBUG` di FR-011 riporta il ramo «bene libero». Questa asserzione non dimostra un miglioramento: fissa l'esito corretto del modello in quel mondo (oggi 0,1427 al tick 1 e 0,01 dal tick 2), perché nessuno possa leggerlo poi come un difetto della correzione.
- **SC-001b (percorso sequenziale)**: un tick con `SimulationEngine.run_tick` sullo stesso mondo, con un agente `child` di 0 anni: nessuna riga `EconomicLedger` di produzione per lui. Copre il secondo chiamante di FR-004.
- **SC-002 (radice in forma chiusa)**: per un bene non essenziale con offerta S e 1.000 compratori con quota di bilancio b_i scelta così che al prezzo atteso p* = Σb_i / S ogni quantità b_i / p* stia almeno al doppio della soglia di 0,01 unità e sotto il tetto di 5 unità, il prezzo di sgombero vale Σb_i / S entro 1e-6 relativo e |D(p) − S| ≤ 1e-6·S. Escludo dalla fixture gli agenti vicini alla soglia perché in quel punto D(p) salta di 0,01 per agente e la tolleranza 1e-6·S non è raggiungibile (il revisore ha misurato |D(p) − S| = 6,0e-4 con 1.000 agenti e S = 10); con la fixture senza salti ho misurato un errore relativo di 1,1e-15 sul prezzo e 2,3e-16 su D. Una seconda fixture con alcuni compratori al tetto di 5 unità verifica |D(p) − S| ≤ 1e-6·S.
- **SC-003 (rami dichiarati)**: un test per ciascun ramo (a)-(f) di FR-008, con il ramo riportato da FR-009 uguale a quello atteso; un test per la domanda piatta (ramo (e)); un test per la domanda discontinua, in cui un solo agente attraversa la soglia di 0,01 unità alla radice e l'asserzione è |D(p*) − S| ≤ 0,01 + 1e-6·S, cioè il salto di un agente più la tolleranza numerica.
- **SC-004 (penuria essenziale)**: 10 compratori con lacuna 1 e contante 6 ciascuno, offerta 4 unità, prezzo base 3: il prezzo di sgombero vale 15 (il contante totale 60 diviso l'offerta 4, perché a quel prezzo ogni lacuna supera contante/prezzo = 0,4) entro 1e-6 relativo; sul codice di oggi lo stesso caso, con z/S = 1,5 fisso, porta il prezzo a 3 · 1,045¹⁰⁰ = 244,8 in un solo tick (ricalcolato).
- **SC-005 (regolamento al prezzo di dimensionamento)**: in un mercato con prezzo di sgombero 20 volte il prezzo di inizio tick, la spesa discrezionale di ogni compratore è ≤ 10% del suo contante + 1e-9. Il test MKT-7 di oggi (`test_engine.py:624-660`: contante 0,5, prezzo forzato a 5) sul codice nuovo diventa vuoto, perché la domanda vale min(1, 0,5/5) = 0,1, la spesa 0,5 è uguale al contante e la guardia non scatta più. Va riscritto su un caso in cui spesa essenziale e discrezionale dello stesso compratore superano insieme il contante: un compratore con lacuna di cibo e domanda discrezionale di `luxury`, ai prezzi di sgombero, con spesa essenziale min(lacuna, c/p)·p = c e spesa discrezionale fino a 0,1·c, quindi 1,1·c in tutto. Il test riscritto si vede rosso una volta togliendo la guardia, poi verde con la guardia; il mock passa da `tatonnement_prices` alla funzione nuova. Il test della priorità agli essenziali (`test_engine.py:681`, contratto ratificato) resta verde senza modifiche alle sue asserzioni.
- **SC-006-R (ripiego deterministico)**: due `production_config` con le stesse chiavi in ordine inverso danno a un agente `villager` lo stesso bene (`subsistence`) e la stessa quantità entro 1e-12.
- **SC-007 (soglia d'età al confine)**: due parti, come la SC-010 del corso della vita. Su un mondo mensile (730 ore, accelerazione 1,0) il limite vale L = 120 tick, intero, perché 120 · 730 / 8760 = 10,0 esatto; agenti con `tick − birth_tick` pari a L − 1, L e L + 1: `child_agent_ids` contiene solo il primo, e solo il primo non produce. Su un mondo settimanale (168 ore) il limite non è intero e i punti sono floor(L) − 1, floor(L), ceil(L) e ceil(L) + 1 con L = 10 · 8760 / 168: sono bambini esattamente quelli con `tick − birth_tick` < `_fewest_ticks_to_reach(10, 168, 1.0)`. In entrambi i mondi, due agenti con `birth_tick` nullo e `age` 9 e 10: il primo è nell'insieme, il secondo no (prova la logica a tre valori di `exclude` sulla colonna nullable). Lo stesso test gira su una simulazione senza demografia attiva con lo stesso esito. In fase 5 il test si vede fallire una volta con la mutazione di un carattere, `birth_tick__lte` → `birth_tick__lt` in `at_least_adolescent_filter`, che la parte mensile deve rilevare: l'agente a distanza esattamente L diventerebbe un bambino.
- **SC-008 (avviso)**: nella run di SC-001 il log non contiene alcuna riga con «Tatonnement did not converge» (oggi due per tick), verificato con `caplog`.
- **SC-009 (costo)**: il «passo economico» misurato è `process_economy_tick_new` con l'insieme già calcolato; la query dei bambini gira nel chiamante. Sulla fixture di SC-001, (i) il numero di query di `process_economy_tick_new` non supera quello di oggi; (ii) il numero di query di `run_economy` supera quello di oggi al più di 2 (la query degli agenti di `child_agent_ids` e la lettura del `World` di `_tick_duration_hours`), ed è uguale su una fixture di 50 e una di 200 agenti a parità di zone, misurato con `CaptureQueriesContext`. Il numero di valutazioni di D(p) per bene e per zona è ≤ 100, contando i due controlli dei rami (c) e (d) e ogni chiamata fatta da `brentq`, estremi compresi, con un contatore nel test; il limite è garantito dalla costruzione di FR-008 (2 + 96 + 2) e il test lo verifica. Il tempo di parete del passo per 2.000 agenti lo misuro e lo riporto nel piano, senza asserirlo in un test, perché un'asserzione di tempo è instabile.
- **SC-010 (determinismo)**: due esecuzioni della fixture di SC-001 con lo stesso seme producono gli stessi prezzi, la stessa M e le stesse righe di ledger, bit per bit.
- **SC-011 (direzione delle importazioni)**: un test fallisce se un modulo di `epocha/apps/economy/` importa da `epocha/apps/demography/`; provato iniettando un'importazione finta e vedendolo rosso, poi tolta.
- **SC-012 (sblocco della rimisura della configurazione B di SC-006)**: dopo il merge, la rimisura di B (`pytest scripts/measure_marital_schedule_run.py -s -k configuration_b`, sul ramo della fecondità coniugale riallineato a `develop`) è **ammissibile per il numeratore** del segnale di ricchezza di Becker quando SC-001 è verde: niente moneta creata su prezzi gonfiati, niente trasferimento del contante dei contadini ai neonati. Non è ammissibile per il denominatore finché la Trinità non decide la domanda 7 o la 9: in quel mondo la soglia di sussistenza vale `MIN_PRICE` a ogni tick (SC-001 e), quindi il termine di ricchezza vale β₁·(log W − log 0,01) e misura la guardia. Il criterio misurabile è doppio: (i) la rimisura registra nel suo verbale la serie di M, la mediana della ricchezza delle donne in coppia e il prezzo di `subsistence` ai tick 1, 2, 3, 6, 12, 72 e 360; (ii) il valore di ρ_BK si dichiara valido solo se la decisione sulla domanda 7 o 9 è registrata in `decisioni.md` e applicata. La spec di Becker parcheggiata (`specs/20261126-163030-becker-reference-state/spec.md`) riceve questa condizione come dato in ingresso.
- **SC-013 (mondo di soli ruoli non mappati, misura d'accettazione)**: un mondo come quello di SC-001 ma con 100 agenti `villager` e 100 `citizen`, nessun ruolo mappato, chiamato con `run_economy` per i tick 1-6. Il test registra per ogni tick e zona V (la somma di rendita, salari e profitto), M, il prezzo e il ramo di ogni bene, e asserisce: (a) ogni agente dai 10 anni produce `subsistence` e nessun altro bene; (b) V > 0 in ogni zona e in ogni tick; (c) |M(t) − M(t − 1)| / M(t − 1) ≤ 0,05 a ogni tick. Non posso prevedere dal codice se quel mondo sia in eccesso o in penuria di cibo, perché dipende dalla produzione per agente con `skill_weight` 0,8 e dalle scorte iniziali, che non ho misurato. Per questo è una **misura d'accettazione**: la soglia del 5% per tick è 20 volte sotto il +111% della diagnosi e 5 volte sopra la soglia di SC-001 per il mondo in eccesso d'offerta, per lasciare spazio al ramo interno di penuria; se il test la supera, il gate di fase 6 si ferma e la serie misurata va alla Trinità con D-10, senza cambiare la soglia per farlo passare. Non deve essere rosso sul codice di oggi: misura l'esito, non una regressione.
- **SC-014 (penuria essenziale per 6 tick, moneta creata)**: una zona in cui l'offerta di `subsistence` resta sotto il bisogno aggregato per 6 tick (la fixture lo asserisce a ogni tick come precondizione: S_t < Σ lacune), senza `Government`, banche né prestiti, chiamata con `process_economy_tick_new` per 6 tick. Il test registra la serie di M e asserisce a ogni tick: (a) quando il ramo è la radice interna, p* ≤ C_b / S + 1e-9·p*, dove C_b è il contante dei compratori con lacuna; (b) la moneta creata dal bene essenziale, V_ess = Q·p*, è ≤ (Q / S)·C_b + 1e-9; (c) M(t) − M(t − 1) ≤ V_t + 1e-9, cioè in quella fixture la moneta nasce solo dalla partizione di V. Se (c) fallisce, il test ha trovato un'altra fonte di moneta e il gate si ferma. La dimensione della creazione di moneta è dichiarata fra i limiti (D-10).

## Architettura

La direzione delle dipendenze resta quella di oggi: `demography` legge `economy` (soglia di sussistenza, modelli), `simulation` orchestra entrambe e importa già la demografia (`simulation/engine.py:38`), `economy` non conosce `demography`.

| Modifica | Dove vive | Perché lì |
|---|---|---|
| `CHILDHOOD_END_YEARS`, `at_least_adolescent_filter`, `child_agent_ids` | `demography/orchestrator.py` | proprietaria dell'età canonica e di `_fewest_ticks_to_reach`; è il posto che il piano del corso della vita dà al predicato (PD-06), così il predicato è uno solo |
| calcolo dell'insieme dei bambini e passaggio all'economia | `simulation/engine.py`, nei due chiamanti | lo strato che importa già entrambe le app; nessun ciclo |
| argomento dell'insieme e salto della produzione | `economy/engine.py` (`process_economy_tick_new`, passo 1) | il motore decide chi entra nel passo |
| ripiego sul bene essenziale | `economy/production.py` (`compute_agent_output`) | il punto unico del ripiego |
| aiutante della quantità desiderata, curva di domanda, funzione di sgombero | `economy/market.py` | il mercato è il proprietario della domanda e del prezzo |
| ordini al prezzo di sgombero | `economy/engine.py`, passo 2 | riuso di `collect_supply_and_demand`, nessun secondo dimensionatore |
| testi | whitepaper nei punti di FR-015, IT e EN | regola di doc-sync del progetto |

Alternative di posto scartate per il predicato: `epocha/common/` dovrebbe importare la ricerca del limite privata della demografia, una dipendenza dal basso verso un'app di dominio; `economy/` creerebbe il ciclo con la demografia; un modulo `demography/life_course.py` è già stato scartato dal piano del corso della vita per un ciclo con `describe_speaker`.

Il percorso legacy `world/economy.py` (senza `Currency`) è escluso, come nella FR-007a del corso della vita: è deprecato e paga ancora un reddito per ruolo ai bambini, dichiarato fra i limiti.

## Registro delle decisioni

| Id | Decisione | Motivo | Alternativa scartata |
|---|---|---|---|
| D-01 | La regola d'età la valuta la demografia con il predicato del corso della vita; l'economia riceve un insieme di id dallo strato di simulazione | un solo predicato (FR-001b del corso della vita) e nessuna importazione da `economy` a `demography` (decisione A della Trinità) | FR-007 originale e PD-13/PD-14 del corso della vita: età letta dentro l'economia (ciclo fra app); bozza round 0: `age_in_years` in virgola mobile dentro una funzione generalizzata da `minor_agent_ids` |
| D-02 | Soglia 10 anni, euristica, valore unico `CHILDHOOD_END_YEARS` in demografia | riuso della FR-007 approvata e del nome del piano del corso della vita; una sola copia | `adulthood_age` (16-18): contraddice il lavoro minorile documentato e la FR-007; `MIN_PRODUCTION_AGE_YEARS` in economia: seconda copia del valore |
| D-03 | Ripiego sul bene essenziale | un agente senza mestiere dichiarato è offerta fisica di cibo, e il modello deve contarla nel cibo disponibile (decisione B) | nessuna produzione; chiave `fallback_good` nel template (nessuna era ne vuole un valore diverso) |
| D-04 | Radice per bene invece del ciclo | equilibri parziali separabili e monotoni (contante fuori dai mercati, bilanci nominali fissi): la radice è il limite del processo a una dimensione di Samuelson (1941), senza tasso né iterazioni | ciclo con domanda ricalcolata (lento: circa 77 iterazioni dal 10% all'1%) |
| D-05 | Domanda essenziale con vincolo di bilancio | senza, la radice esatta manda il cibo al tetto in ogni penuria; con, l'equilibrio in penuria è interno; la moneta creata in penuria è dichiarata (D-10) | lasciare la lacuna fisica e affidarsi alla guardia |
| D-06 | Ordini rigenerati al prezzo di sgombero | chiude D-C senza toccare la guardia ratificata nella sostanza | ridimensionare dentro la guardia (secondo dimensionatore) |
| D-07 | Avviso eliminato, rami a `DEBUG` | i rami (b), (c) e (d) sono esiti del modello | avviso corretto nel testo ma ancora a ogni tick |
| D-08 | Bene libero al pavimento dichiarato, contratto §3.3 invariato | cambiare l'unità della soglia tocca la spec di Becker e il contratto | soglia ai prezzi base del template (domanda 7, posizione B) |
| D-09 | `brentq` su ln p con `xtol = 1e-9`, `rtol` predefinito, `maxiter = 96`; eccezioni di `brentq` non catturate | errore relativo sul prezzo di circa 1e-9; al più 100 valutazioni di D per bene per costruzione; `ValueError` e `RuntimeError` segnalano un difetto, non un esito | bisezione scritta a mano; cattura con ripiego su p_prev, che nasconderebbe il difetto |
| D-10 | Creazione di moneta in penuria dichiarata fra i limiti, misurata da SC-014 | l'approccio A ratificato valuta V ai prezzi della zona e non va riaperto qui (decisione C) | cambiare la valutazione di V nei rami (b) e (d): riapre una decisione ratificata |
| D-11 | Tetto di 4 round di audit per questa spec | decisione D della Trinità | ciclo senza tetto |
| D-12 | La regola dell'«estremo più vicino» per la domanda piatta è tolta | `brentq` è deterministico; la regola non aveva motivo (rilievo 10) | tenerla come scelta in più senza esito diverso misurato |

Le decisioni ratificate dell'economia (`docs/memory-backup/project_economy_ratified_decisions.md`) restano tutte valide e nessuna è riaperta: approccio A della ripartizione di V (il valore resta calcolato ai prezzi della zona, ora prezzi di sgombero veri), depositi fuori da M, tassazione solo con `Government`, domanda sulla sola valuta primaria, razionamento proporzionale sul lato corto, priorità agli essenziali con il suo test come contratto, indice di Carli, Fisher con la velocità del reddito e PQ per zona, determinismo pinnato. La guardia MKT-7 non è fra le ratificate; resta comunque invariata.

## Domande aperte del dossier: posizioni per la Trinità

Per ciascuna delle nove domande della diagnosi (parte 2, sezione D) scrivo la posizione e quella alternativa, con le prove. Le domande 1, 2 e 6 sono state decise dalla Trinità dopo il round 1 (decisioni A, B e C); le altre le decide la Trinità.

1. **Da che età si produce.** Decisa (A): zero sotto i 10 anni, uguale in ogni era, euristica, con il predicato del corso della vita consegnato qui. Alternativa scartata: soglia per era nel template, che la spec del corso della vita assegna al work item delle chiavi del lavoro.
2. **Che cosa produce un ruolo non mappato.** Decisa (B): il bene essenziale, come offerta fisica di cibo (D-03), con la misura di SC-013. Alternativa scartata: niente. Prove: `world/generator.py:59`, `:180`, `:409` danno ruoli liberi con ripiego «villager» o «citizen», fuori dalla mappa dei cinque ruoli; la quota di agenti non mappati nei mondi generati non è misurata.
3. **Il ripiego e la `scale`.** Proposta: togliere il criterio. Alternativa: scrivere `scale` per bene nei template. Prove: `initialization.py:137-147` omette `scale` di proposito perché valga la scala calibrata del template (§4.8, `A` = 2,0); scriverla per bene cambierebbe la calibrazione di tutta la produzione.
4. **Chi non produce, consuma?** Proposta: comportamento di oggi, dichiarato: un agente senza `AgentInventory` non partecipa al mercato né al consumo economico, e la sua sussistenza è contata dalla demografia a livello di nucleo (`context.starving_households`). Alternativa: consumo dalla scorta del nucleo (pooling familiare). Prove: il pooling richiede un modello del nucleo economico con fonti proprie (Becker 1981 e Laslett 1972 sono indicati nel dossier, non verificati) e un nuovo audit; il limite è che le scorte di cibo del nucleo non scendono per il consumo dei bambini.
5. **Che processo di prezzo.** Proposta: radice per bene, equivalente al limite del processo a una dimensione su mercati separabili (D-04). Alternativa: un solo passo di aggiustamento per tick, con i prezzi che si trascinano fra i tick e lo scambio al prezzo annunciato. Prove: con l'approccio A ratificato il valore della produzione diventa moneta nuova; un prezzo che scende del 3% per tick in un eccesso permanente d'offerta (domanda nulla, z/S = −1) paga come reddito, per ln(p₀ / 0,01) / 0,0305 tick prima di arrivare al pavimento (151 tick da un prezzo di partenza p₀ = 1), cibo che nessuno compra, quindi crea moneta su un prezzo che non sgombera. La radice valuta quella produzione al prezzo che il mercato le dà.
6. **La domanda essenziale deve dipendere dal prezzo?** Decisa (C): sì, solo attraverso il vincolo di bilancio (D-05), con la creazione di moneta in penuria dichiarata (D-10) e misurata (SC-014); nessuna domanda di scorte. Alternativa: domanda precauzionale o di scorte con deperimento, che darebbe al cibo un prezzo positivo anche in eccesso d'offerta; è un modello nuovo (il dossier indica Houthakker e Taylor 1970 per l'elasticità; le fonti sulle scorte vanno cercate e verificate), quindi un work item a parte.
7. **In che unità si misura la sussistenza per la demografia.** Proposta: invariata, valore in moneta ai prezzi del tick (contratto §3.3), con il bene libero dichiarato (D-08). Alternativa: valore ai prezzi base del template. Prove: la soglia ha tre consumatori (Becker, contatore di fame, fuga d'emergenza; diagnosi B.1); il whitepaper dice che β₁ agisce sulla «ricchezza relativa» mentre il codice divide per la soglia, e questa incoerenza è già nel perimetro della spec di Becker parcheggiata. Cambiare l'unità qui deciderebbe per quella spec.
8. **Al regolamento, la quantità va ridimensionata al prezzo nuovo?** Proposta: sì, generando gli ordini al prezzo di sgombero (D-06), guardia invariata. Alternativa: lasciare la guardia sola. Prove: diagnosi, sintomo 2: ogni compratore spende tutto il contante su un acquisto dimensionato al prezzo vecchio.
9. **Il mondo di SC-006 deve cambiare?** Proposta: non lo decide questa spec; la rimisura è ammissibile per il numeratore, il denominatore resta legato alla domanda 7 o a questa (SC-012). Alternativa: struttura occupazionale diversificata. Prove: anche con ruoli diversificati il cibo è al pavimento quando la produzione di cibo supera la lacuna aggregata e le scorte non deperiscono; un mondo diverso aiuta solo se la Trinità sceglie anche la posizione alternativa della domanda 6. È una decisione di progetto dell'utente, legata a D-MF-09.

## Alternative considerate

- **Correggere solo il messaggio di log** e dichiarare il ciclo una semplificazione: scartata, perché lascia la correzione ripetuta 100 volte a quantità fisse e il raddoppio di M.
- **Ciclo con domanda ricalcolata**, la prima proposta: scartata per la convergenza lenta e il costo (disegno, critico 3).
- **Un passo per tick** (domanda 5, alternativa): scartata per la creazione di moneta su prezzi che non sgomberano.
- **Bisezione scritta a mano**: scartata, `brentq` di scipy è già una dipendenza.
- **Escludere i minori con `minor_agent_ids` così com'è** (soglia `adulthood_age`, età in virgola mobile): scartata da D-01 e D-02.
- **Generalizzare `minor_agent_ids` con una soglia in anni** (bozza round 0): scartata dalla decisione A, perché confronta `age_in_years` in virgola mobile, contro la FR-001b del corso della vita.
- **Correggere la sola guardia MKT-7**: scartata da D-06, perché aggiunge un secondo dimensionatore.

## Limiti noti

- In un mondo in eccesso permanente d'offerta di cibo il prezzo del cibo è la guardia `MIN_PRICE`, non un valore del modello, e i consumatori della soglia di sussistenza la leggono.
- Il bene essenziale ha prezzo interno solo in penuria; in eccesso d'offerta è libero. Manca un modello di scorte e deperimento.
- **Creazione di moneta in penuria (D-10).** Con l'approccio A ratificato V vale Q·p ai prezzi di sgombero. Nel ramo interno della penuria p* ≤ C_b / S, quindi la moneta creata dal bene essenziale è al più (Q / S)·C_b per tick: fino al contante intero dei compratori con lacuna quando l'offerta del tick coincide con la sua produzione. Nei rami (b) e (d) il prezzo è il tetto e V vale Q·100·prezzo base; nel ramo (b), con offerta nulla ma produzione positiva trattenuta come riserva, quella moneta nasce senza nessuno scambio. Oggi lo stesso caso crea più moneta (in SC-004 il prezzo di oggi è 244,8 contro 15), quindi la correzione non peggiora il comportamento, ma non lo toglie. Toglierlo vuol dire cambiare la valutazione di V, una decisione ratificata, fuori perimetro.
- L'offerta è perfettamente anelastica e senza prezzo di riserva.
- La scomposizione per bene ignora il bilancio comune: spesa essenziale (fino a tutto il contante) e discrezionale (fino al 10%) sono dimensionate in modo indipendente; la guardia MKT-7 regola il caso in cui insieme superano il contante, con gli essenziali per primi.
- Per gli agenti con `birth_tick` nullo la regola d'età legge la colonna `age`, che senza demografia non avanza; il generatore di mondi assegna `birth_tick` agli agenti generati (`world/generator.py:200`), quindi il caso riguarda solo dati più vecchi.
- Fino al merge del corso della vita convivono due regole d'età con soglie e scopi diversi: `minor_agent_ids` (sotto `adulthood_age`, ciclo decisionale, in virgola mobile) e `at_least_adolescent_filter` (sotto 10 anni, produzione, limite intero).
- Fra 10 anni e l'età adulta un `child` produce il bene essenziale con `skill_weight` 0,8, in ogni era.
- I bambini sotto i 10 anni non consumano dal punto di vista dell'economia; la loro sussistenza è contata dalla demografia a livello di nucleo.
- Il percorso legacy `world/economy.py` resta escluso.
- Il comportamento in mondi diversificati non è misurato; SC-001 copre il mondo della diagnosi, SC-013 quello dei soli ruoli non mappati, SC-014 una penuria controllata.

## Aggiornamenti richiesti al whitepaper (IT e EN nello stesso commit; punti e righe in FR-015)

- **Abstract e §12 Conclusioni**: «tâtonnement clearing» diventa lo sgombero per bene.
- **§3.6**: il clearing è lo sgombero per bene in equilibrio parziale; il tetto di iterazioni e il richiamo a Scarf (1960) sono sostituiti dalla ragione per cui il caso di Scarf non si applica.
- **§4.2.1**: «the Walrasian tatonnement of §3.6» diventa lo sgombero per bene di §3.6.
- **§4.8 Background**: equilibri parziali separabili, contante fuori dai mercati, nessuna legge di Walras; Samuelson (1941) per la radice come limite del processo a una dimensione; Arrow e Hurwicz (1958) e Arrow, Block e Hurwicz (1959) solo come contesto, se verificati.
- **§4.8 Modello**: la domanda essenziale è vincolata dal bilancio; gli ordini sono dimensionati al prezzo di sgombero; la produzione esclude gli agenti sotto `CHILDHOOD_END_YEARS` con il predicato su `birth_tick`; il ripiego produce il bene essenziale; l'offerta è anelastica.
- **§4.8 Equazioni**: l'equazione (4.43) diventa la condizione di sgombero D_g(p_g) = S_g, risolta in ln p, con i rami del bene libero (Arrow e Debreu 1954) e della penuria al tetto; resta il numero (4.43) perché altri capitoli lo citano.
- **§4.8 Parametri e §6.1**: tolta la riga «tasso / iterazioni / convergenza» e il limite per iterazione; aggiunte `xtol = 1e-9` su ln p e `maxiter = 96` (guardie numeriche) e l'età minima di produzione (10 anni, euristica regolabile).
- **§4.8 Algoritmo, passo 2**: `tatonnement_prices` sostituita dalla funzione nuova; ordini rigenerati con `collect_supply_and_demand` ai prezzi di sgombero.
- **§4.8 Semplificazioni**: scomposizione per bene e bilancio comune ignorato; bene libero al pavimento; ripiego sul bene essenziale; creazione di moneta in penuria (D-10).
- **§7.1**: «regime di tâtonnement» fra i target di validazione diventa «regime di sgombero per bene».
- **§3.3**: la riga della soglia di sussistenza resta invariata nel contratto; una frase aggiunge che in eccesso d'offerta di tutti gli essenziali vale `MIN_PRICE`.
- **§11 Limitazioni note**: nuovo blocco «Economia, layer base (§4.8)» con i limiti elencati sopra (oggi §11 non ha un blocco per §4.8).
- **§13 Bibliografia**: le voci nuove verificate nel round 2; Scarf (1960) resta citato.
- **Pin al commit** di §4.8 aggiornato al commit di chiusura, secondo la procedura frozen-at-commit.

## Assumptions

- La Trinità ha confermato il confine con la spec del corso della vita (decisione A); la spec del corso della vita riceve come dato in ingresso gli emendamenti elencati nella sezione del confine.
- Le fonti marcate «non verificato» sono verificate nel round 2 prima dell'approvazione; una fonte che resta non verificata esce dalla spec e dai whitepaper.
- L'offerta di ogni agente è perfettamente anelastica e senza prezzo di riserva (`market.py:266-279`); è questo che produce il bene libero.
- Le misure numeriche di questa spec (fattori del ciclo, valutazioni di `brentq`, errori di SC-002, eccezioni di `brentq`) le ho fatte con scipy 1.17.1 della `.venv` locale; `requirements/base.txt:36` fissa scipy 1.14.1, e implementazione e test girano nel contenitore Docker sulla versione fissata, dove il conteggio maxiter + 2 e i tipi delle eccezioni vanno ricontrollati in fase 5.
- La base del ramo è `develop` a `f8fe4d3`, dove il Plan 4 della demografia è già unito; `develop` a `cd1508a` non cambia il codice dell'economia.

## Revisione dopo l'audit round 1

Il round 1 del `critical-analyzer` ha dato NOT CONVERGED. Ogni rilievo e come l'ho risolto:

| # | Tipo | Rilievo | Risoluzione |
|---|---|---|---|
| 1 / A | non riportato | Regola d'età in virgola mobile, diversa dal predicato del corso della vita | FR-001, FR-002, US1, SC-007, confine, D-01, D-02: predicato di FR-001b e PD-06 su `birth_tick`, colonna `age` per i nulli, `minor_agent_ids` non toccata |
| 2 | INCORRECT | «1% → 0,97¹⁰⁰ = 0,0476» | Contesto D-A ricalcolato: 0,9997¹⁰⁰ = 0,970; 0,0476 solo per z/S = −1; tetto con z/S ≥ 1,571 |
| 3 / B | non riportato | Ripiego giustificato con «altrimenti l'economia si ferma» e «quasi tutti» non misurato | Ripiego come offerta fisica di cibo (D-03); quantificatore tolto; SC-013 su mondo `villager`/`citizen` |
| 4 / C | MISSING | Creazione di moneta in penuria | D-10, limite con la sua dimensione, SC-014 |
| 5 | MISSING | FR-015 senza tutti i punti del whitepaper | FR-015 con righe verificate su `cd1508a`, §7.1 e §12 corretti |
| 6 | INCONSISTENT | Test MKT-7 vuoto dopo la correzione | SC-005 e FR-012: test riscritto su spesa essenziale più discrezionale oltre il contante, visto rosso senza guardia |
| 7 | INCONSISTENT | Tolleranza 1e-6·S irraggiungibile per il salto della soglia | SC-002 esclude gli agenti vicini alla soglia; SC-003 prova il salto con tolleranza 0,01 + 1e-6·S |
| 8 | INCORRECT | «Eccezione tipizzata di scipy» inesistente | FR-011: `ValueError` e `RuntimeError` predefiniti, non catturati; nota sulle versioni di scipy |
| 9 | UNJUSTIFIED | Parametri di `brentq` e conteggio di SC-009 | FR-008: `xtol = 1e-9` su ln p, `rtol` predefinito, `maxiter = 96`; SC-009 conta rami ed estremi (D-09) |
| 10 | UNJUSTIFIED | Regola dell'«estremo più vicino» | Tolta (D-12); ramo (e) «D(p_prev) = S, si tiene p_prev» |
| 11 | MISSING | SC-001 fuori da `run_economy`, terzo punto d'ingresso, confine del passo misurato | SC-001 via `run_economy` (copre `tasks.py:46`), SC-001b per `run_tick`, SC-009 con il confine del passo |
| 12 | MISSING | Offerta anelastica non dichiarata | Fondamenti e Assumptions |
| 13 | INCONSISTENT | Inquadramento «walrasiano» e citazioni | Equilibri parziali senza legge di Walras; Samuelson (1941) per l'argomento; Arrow-Hurwicz e Arrow-Block-Hurwicz solo contesto; Mas-Colell et al. tolto; citazioni non verificate marcate |
| D | — | Tetto dei round | D-11: 4 round |

## FAQ (revisore critico)

**Perché calcolare la radice invece di correggere il ciclo?** Perché la struttura della domanda lo permette: il contante sta fuori dai mercati e i bilanci nominali sono fissati prima dello sgombero, quindi ogni bene ha un eccesso di domanda che dipende solo dal suo prezzo ed è non crescente. Per un problema a una dimensione così il processo di aggiustamento di Samuelson (1941) converge alla radice, e calcolarla direttamente toglie due parametri senza fonte (tasso 0,03 e 100 iterazioni) e il rumore della non convergenza.

**Non è un cambio di modello, più che una correzione?** Il whitepaper dichiara un processo di aggiustamento «iterato fino a convergenza»; il codice non lo implementava, perché teneva le quantità fisse. La radice è il punto a cui quel processo converge su mercati separabili, quindi correggo il codice verso il modello dichiarato, e correggo anche il whitepaper dove parlava di equilibrio walrasiano: sono equilibri parziali per bene. Il vincolo di bilancio sulla domanda essenziale è invece un cambio del modello della domanda, e lo dichiaro come tale, con la sua conseguenza sulla moneta (D-10).

**Che cosa succede ai prezzi fra un tick e l'altro, senza il limite del 50% per iterazione?** Possono saltare quanto l'equilibrio salta, dentro pavimento e tetto. Le aspettative adattive (§4.2.1) leggono la serie dei prezzi e la smussano per costruzione; se l'audit giudica i salti un problema, il rimedio è un processo di prezzo fra i tick, cioè la posizione alternativa della domanda 5.

**Come si collegano le fonti all'implementazione?** Samuelson (1941) giustifica la radice come limite del processo a una dimensione; Arrow e Debreu (1954) il ramo del bene libero; Scarf (1960) resta per dire perché il suo caso non si presenta; Arrow e Hurwicz (1958) e Arrow, Block e Hurwicz (1959) sono solo contesto sull'equilibrio generale. Il vincolo di bilancio è la definizione della domanda marshalliana, senza un manuale verificato da citare. L'età di 10 anni e il ripiego sono euristiche dichiarate, non derivate.

**Come interagisce con la demografia?** La demografia guadagna `CHILDHOOD_END_YEARS`, `at_least_adolescent_filter` e `child_agent_ids`, cioè il predicato che il corso della vita aveva progettato e che riuserà; `minor_agent_ids` non cambia e il contratto §3.3 nemmeno. Cambiano i valori: la soglia di sussistenza nel mondo di SC-006 va al pavimento al tick 1 invece che al tick 2, e la ricchezza non crolla più ai tick 3-5. Contatore di fame e fuga d'emergenza leggono la stessa soglia di prima.

**E con la spec del corso della vita?** Le consegno la FR-007 e il predicato; lei deve emendare la FR-007, la tabella dei file del piano e i PD-13 e PD-14, che farebbero importare la demografia all'economia e romperebbero SC-011. Lo scrivo come dato in ingresso, senza decidere per lei.

**E con la spec di Becker parcheggiata?** Le consegno il numeratore pulito e la condizione sul denominatore (SC-012). Non decido per lei: l'incoerenza fra «ricchezza relativa» del whitepaper e divisione per la soglia nel codice è nel suo perimetro.

**Quanto costa?** Per bene e per zona al più 100 valutazioni di D(p) per costruzione (2 per i rami, 2 estremi e 96 iterazioni di `brentq`); ne ho misurate da 10 a 16, il revisore da 11 a 30. Ogni valutazione è lineare negli agenti. La rigenerazione degli ordini è una chiamata in più a una funzione lineare. Lo strato di simulazione aggiunge al più due query per tick, indipendenti da N (SC-009). Il passo di produzione scrive meno, perché i bambini non creano inventario né righe di ledger.

**Basta per milioni di agenti?** No, e non lo affermo: lo sgombero resta lineare negli agenti per valutazione. Con budget ordinati e somme prefisse ogni valutazione diventerebbe logaritmica, ma oggi nessuna misura lo chiede.

**È riproducibile?** Sì, a parità di input: beni in ordine alfabetico, agenti in ordine di id, `brentq` deterministico, nessuna dipendenza dall'ordine delle chiavi JSONB (SC-010, SC-006-R). Resta vero quanto §4.8 già dichiara: gli input che vengono dall'LLM non sono riproducibili dal seme.

**Perché non un'alternativa già pronta, come un risolutore di equilibrio generale?** Un risolutore CGE (Shoven e Whalley 1992) serve quando i mercati sono accoppiati; qui sono separabili per costruzione, quindi un problema a una dimensione per bene basta, con una funzione di scipy già presente.

**Che cosa succede se `brentq` fallisce?** Con i rami (c) e (d) già esclusi gli estremi hanno segno opposto, quindi il `ValueError` non deve accadere; il `RuntimeError` arriva solo se servono più di 96 iterazioni, che le misure non avvicinano. In entrambi i casi l'eccezione sale, il tick si interrompe e il difetto si vede. Non la ingoio, per la regola del progetto sulle eccezioni.

**Il mondo di soli ruoli non mappati non rischia una penuria permanente con moneta al tetto?** Sì, ed è per questo che SC-013 è una misura d'accettazione con una soglia dichiarata invece di un'aspettativa: se la produzione con `skill_weight` 0,8 sta sotto la lacuna, il mondo entra in penuria, e nel ramo (b) V è valutato al tetto (D-10). Se la soglia del 5% per tick è superata, il gate di fase 6 si ferma e la serie misurata va alla Trinità.

**Rischi operativi e di dati?** Nessuna migrazione e nessun dato cancellato. Le simulazioni in corso cambiano traiettoria dal primo tick dopo il deploy: i numeri di run precedenti, compreso ρ_BK = 1,6162, non sono più riproducibili sul codice nuovo, ed è l'effetto voluto. La simulazione 4 con Kael Vrith non va toccata: chi rilancia tick su quel database deve sapere che l'economia cambia comportamento.

**Superficie d'attacco?** Nessuna nuova: niente input esterno nuovo, niente rotte, niente campi. L'insieme degli id dei bambini nasce dal database, non dall'utente.
