STATO: COMPLETO - fatto: riuso, proposta, autorevisione 1, autorevisione 2 e consolidamento, allineamento all'audit round 1; prossimo: nessuno (il disegno consolidato e' in spec.md)

Nota dopo l'audit round 1 (NOT CONVERGED): dove questo documento e spec.md divergono vale spec.md, sezione "Revisione dopo l'audit round 1". Le frasi superate sono corrette qui sotto in linea.

# Disegno in tre passi: difetti dell'economia emersi con le nascite

Ramo `20261207-124452-economy-newborn-price-defects`, base `develop` a `f8fe4d3`. I numeri di riga si riferiscono a quel commit. Le misure citate vengono dalla diagnosi del 2026-11-26 (`Diario/2026/11/2026-11-26/epocha-becker-riferimento/diagnosi-economia.md`), fatta sul commit `dfbff71` del ramo di prova; ho controllato che `market.py`, `production.py` e `initialization.py` di `develop` contengano lo stesso codice citato dalla diagnosi.

## 0. Dichiarazione di riuso

Ho cercato in `epocha/apps/economy/` (`market.py`, `production.py`, `engine.py`, `initialization.py`, `template_loader.py`), in `epocha/apps/demography/` (`orchestrator.py`, `context.py`), in `epocha/apps/simulation/engine.py`, nella spec del corso della vita sul ramo `origin/20261029-093933-agent-life-course` e nelle dipendenze in `requirements/base.txt`. Cercavo: un calcolo della domanda riusabile a un prezzo qualsiasi, un filtro d'eta' sugli agenti, una funzione di ricerca di radici, l'insieme dei beni essenziali gia' calcolato nel motore.

Ho trovato e riuso:

- `collect_supply_and_demand` (`market.py:217`), che dimensiona gia' gli ordini a un vettore di prezzi qualsiasi: lo richiamo ai prezzi di sgombero per generare gli ordini da regolare, invece di scrivere un secondo dimensionatore.
- `_fewest_ticks_to_reach` e `_age_clock` (`demography/orchestrator.py:1095`, `:530`): la conversione di una soglia in anni in un limite intero su `birth_tick`, la stessa di `_fertile_window_filter`. Su questa costruisco il predicato del corso della vita (FR-001b e PD-06 di quella spec: `CHILDHOOD_END_YEARS`, `at_least_adolescent_filter`). Correzione dopo il round 1: la bozza estendeva `minor_agent_ids`, che confronta `age_in_years` in virgola mobile; `minor_agent_ids` non si tocca e resta alla FR-003 del corso della vita.
- `essential_good_codes` (`economy/engine.py:226`), gia' calcolato per l'ordinamento essenziali-prima: e' anche la fonte del bene di ripiego.
- `scipy.optimize.brentq` (scipy 1.14.1 e' gia' in `requirements/base.txt:36`, usato da `demography/mortality.py`; la `.venv` locale ha 1.17.1, e i test girano in Docker sulla versione fissata): la ricerca della radice monotona non va scritta a mano.
- La guardia MKT-7 (`engine.py:402-419`) e l'ordinamento essenziali-prima (`engine.py:379-384`): restano invariati.

Non ho trovato una funzione di eccesso di domanda valutabile a prezzo arbitrario: la costruisco estraendo da `collect_supply_and_demand` la quantita' desiderata per agente e per bene in un aiutante unico, usato sia dal dimensionamento sia dalla curva di domanda.

## 1. Proposta iniziale

**D-B, il neonato che produce lusso.** Applico in `economy/production.py` la FR-007 gia' approvata nella spec del corso della vita: sotto i 10 anni la produzione e' zero. `compute_agent_output` riceve l'eta' dell'agente, letta da `birth_tick` con la durata del tick del `World`. Per i ruoli non mappati il ripiego non produce nulla: un ruolo senza mappa non ha un mestiere dichiarato, quindi non produce. Tolgo il criterio della `scale`, che nessun bene valorizza.

**D-A, il ciclo dei prezzi a quantita' fisse.** Tengo il tâtonnement di (4.43), ma a ogni iterazione ricalcolo la domanda chiamando `collect_supply_and_demand` ai prezzi correnti dell'iterazione. Tengo `λ = 0,03`, 100 iterazioni e la soglia dell'1%. L'avviso di non convergenza resta, senza la citazione di Scarf.

**D-C, la guardia che lascia spendere tutto.** Ridimensiono la domanda discrezionale al prezzo di regolamento dentro la guardia MKT-7: quantita' = min(desiderio, bilancio discrezionale / prezzo di regolamento).

**Sussistenza al pavimento nel mondo SC-006.** Mi aspetto che il ricalcolo della domanda la tenga sopra il pavimento.

## 2. Prima autorevisione critica

Rileggo la proposta cercando difetti, con le prove.

**Critico 1, la produzione nulla dei ruoli non mappati spegne i mondi generati dall'LLM.** `world/generator.py:59` chiede all'LLM un «role in society» libero e usa come ripiego `"villager"` (`:180`) o `"citizen"` (`:409`). Nessuno dei due e' fra i cinque ruoli di `_ROLE_PRODUCTION` (`template_loader.py:99-105`). In un mondo generato quindi ogni agente con un ruolo fuori dalla mappa passa dal ripiego; quanti siano non l'ho misurato, perche' dipende dalle risposte dell'LLM. Con «non produce nulla» quegli agenti non contribuirebbero al cibo della popolazione. Correzione: il ripiego produce il bene essenziale del template, come offerta fisica di cibo, deterministico, senza dipendere dall'ordine delle chiavi (spec, D-03 e SC-013).

**Critico 2, calcolare l'eta' dentro l'economia crea una dipendenza circolare.** L'eta' canonica richiede l'orologio dell'era (`_age_clock`, durata del tick e accelerazione del template demografico) che vive in `demography/orchestrator.py`. La demografia importa gia' l'economia (`demography/context.py:14-15`); se l'economia importa la demografia le due app si importano a vicenda. Correzione: l'economia non conosce l'eta'. Lo strato di simulazione, che importa gia' entrambe (`simulation/engine.py:38`), calcola gli id degli agenti sotto l'eta' del lavoro con `child_agent_ids` della demografia (predicato su `birth_tick` del corso della vita) e li passa a `process_economy_tick_new`. La FR-007 del corso della vita diceva di leggere il `World` dentro l'economia; la sostituisco con questo passaggio, e lo dico nella spec.

**Critico 3, il ricalcolo dentro il ciclo con `λ = 0,03` converge troppo lentamente.** Per una domanda a elasticita' unitaria, come quella discrezionale `b/p`, il logaritmo dello scarto dal prezzo d'equilibrio si riduce di un fattore circa 0,97 per iterazione: da uno scarto del 10% all'1% servono ln(10)/0,03, cioe' circa 77 iterazioni. Con 100 iterazioni la non convergenza resterebbe frequente e l'avviso tornerebbe rumore. Il costo sarebbe di 100 chiamate a `collect_supply_and_demand` per zona e per tick, cioe' 100 · N · beni operazioni in Python.

**Critico 4, i mercati sono separabili, quindi il caveat di Scarf non si applica.** Nel codice la quantita' discrezionale di un bene dipende solo dal suo prezzo (`market.py:296-321`: quota fissa del bilancio divisa per il prezzo del bene), la domanda essenziale e' la lacuna fisica (`:283-286`) e l'offerta sono le scorte (`:270-279`). Nessuna domanda dipende dal prezzo di un altro bene: il sistema si scompone in mercati a una dimensione. Gli esempi di instabilita' globale di Scarf (1960) usano beni complementari, cioe' domande con effetti incrociati. La separabilita' viene dal contante fuori dai mercati e dai bilanci nominali fissati prima dello sgombero: sono equilibri parziali per bene, senza legge di Walras. Per un mercato singolo con eccesso di domanda non crescente nel prezzo l'equilibrio, se c'e', e' unico e il processo di aggiustamento vi converge (Samuelson 1941; Arrow e Hurwicz 1958 e Arrow, Block e Hurwicz 1959 solo come contesto di equilibrio generale). Allora non serve iterare: la radice si calcola direttamente.

**Critico 5, il mercato essenziale non ha equilibrio interno.** Offerta (tutte le scorte sopra 1 unita') e domanda (la lacuna sotto 1 unita') non dipendono dal prezzo. Con un vero tâtonnement il prezzo dell'essenziale va al pavimento se l'offerta supera la domanda e al tetto (100 volte il prezzo base) se la domanda supera l'offerta, in un solo tick. Oggi lo fa in circa due tick in eccesso d'offerta e piu' lentamente in eccesso di domanda; la proposta renderebbe immediato il salto al tetto in ogni mondo con una penuria di cibo superiore all'1%, e con l'approccio A ratificato il valore della produzione a quel prezzo diventa moneta nuova. E' una regressione per i mondi diversificati.

**Importante 6, la correzione di D-C dentro la guardia duplica il dimensionamento.** Ridimensionare la domanda nella guardia significa avere due posti che calcolano la quantita' desiderata: `collect_supply_and_demand` e il ciclo di regolamento. Se gli ordini fossero generati gia' ai prezzi di regolamento, la guardia tornerebbe a essere solo una difesa.

**Importante 7, la sussistenza nel mondo SC-006 non lascia il pavimento.** In quel mondo tutti i fondatori sono contadini, nessuno ha una lacuna di cibo e le scorte crescono di circa 0,17 unita' a testa per tick (diagnosi, sintomo 1). L'eccesso d'offerta c'e' a ogni prezzo: per qualunque processo di sgombero il prezzo che sgombera e' zero, cioe' un bene libero (Arrow e Debreu 1954, libera disposizione). La mia aspettativa del passo 1 era sbagliata.

**Minore 8.** `MAX_ITERATIONS`, `ADJUSTMENT_RATE` e `MAX_CHANGE_RATIO` diventano inutili se la radice si calcola direttamente; tenerli sarebbe codice morto.

Che cosa regge: la FR-007 come regola (zero sotto i 10 anni), l'eliminazione del criterio `scale`, il ricalcolo della domanda al prezzo corrente come principio.

## 3. Seconda autorevisione e consolidamento

Rileggo le correzioni del passo 2 cercando i problemi che introducono.

**Il ripiego sull'essenziale nei template con piu' beni essenziali.** Oggi ogni template ha un solo bene essenziale (`template_loader.py:24-30`, `_GOODS_BASE` condiviso). Con piu' essenziali la scelta deve restare deterministica: prendo il primo in ordine alfabetico del codice e lo dichiaro. Non aggiungo una chiave `fallback_good` al template, perche' nessuna era oggi ne vorrebbe un valore diverso: sarebbe una configurazione che nessuno imposta.

**Il passaggio degli id non produttivi.** Ci sono due chiamanti di `process_economy_tick_new`: `run_economy` (`simulation/engine.py:405-408`, percorso Celery) e `SimulationEngine.run_tick` (`:497-500`). Entrambi devono passare l'insieme, altrimenti i due percorsi divergono. Correzione dopo il round 1: senza demografia attiva `minor_agent_ids` restituisce l'insieme vuoto (`orchestrator.py:620-621`), ma `child_agent_ids` non eredita quel comportamento: come la FR-003 del corso della vita applica la regola anche senza demografia, su `birth_tick` e, per i nulli, sulla colonna `age`.

**La soglia dei 10 anni.** Correzione dopo il round 1: la soglia ha una sola copia, `CHILDHOOD_END_YEARS = 10.0` in `demography/orchestrator.py`, con il nome e il posto del piano del corso della vita; la costante `MIN_PRODUCTION_AGE_YEARS` in economia e' tolta perche' sarebbe stata una seconda copia. Lo strato di simulazione chiede alla demografia gli id dei bambini. Nessuna dipendenza nella direzione sbagliata.

**Il mercato essenziale (critico 5).** Rendo la domanda essenziale vincolata dal bilancio: quantita' = min(lacuna, contante / prezzo). E' la definizione della domanda marshalliana, sull'insieme di bilancio (nessun manuale verificato da citare dopo il round 1), e coincide con quello che la guardia MKT-7 gia' fa dopo lo sgombero. In penuria il prezzo interno resta p* <= C_b / S, e con l'approccio A la moneta creata e' al piu' (Q / S)·C_b per tick: limite dichiarato (spec, D-10). Effetti: in penuria la domanda decresce con il prezzo e l'equilibrio e' interno, al prezzo a cui il contante dei compratori esaurisce l'offerta; i neonati senza contante non spingono piu' il prezzo; in eccesso d'offerta il bene resta libero (pavimento). Il salto al tetto resta solo per un bene con offerta zero e domanda positiva, che e' il ramo «bene non disponibile» di oggi (`market.py:122-131`), con lo stesso esito di oggi (il prezzo arriva al tetto, nessuno scambio).

**La radice per bene.** Per ogni bene la domanda aggregata D(p) e' non crescente in p; l'offerta S non dipende da p. Regole, in ordine: offerta e domanda nulle, il prezzo resta quello del tick precedente (nessun mercato, come oggi); offerta nulla e domanda positiva, prezzo al tetto (come oggi); D(pavimento) ≤ S, bene libero, prezzo al pavimento; D(tetto) ≥ S, penuria anche al tetto, prezzo al tetto con razionamento; se D(p_prev) = S si tiene p_prev; altrimenti la radice di D(p) = S in ln p con `brentq`, `xtol = 1e-9`, `rtol` predefinito, `maxiter = 96` (spec, FR-008 e D-09). Ogni passo e' deterministico. La domanda discrezionale ha una soglia minima di 0,01 unita' (`market.py:319`) che rende D(p) discontinua: `brentq` converge al punto di salto, dove il razionamento proporzionale gia' ratificato distribuisce l'offerta. Lo dichiaro.

**Gli ordini al prezzo di sgombero (D-C).** Dopo la radice richiamo `collect_supply_and_demand` ai prezzi di sgombero. Quindi gli ordini discrezionali spendono al piu' la quota del 10% del contante al prezzo effettivo, e la guardia MKT-7 resta come difesa per il solo caso in cui spesa essenziale e discrezionale insieme superano il contante (i due bilanci si sovrappongono, perche' la scomposizione per bene ignora il bilancio comune). Questo caso va dichiarato come semplificazione.

**La sussistenza nel mondo SC-006 (importante 7).** La correzione rende il pavimento immediato al tick 1 (oggi 0,1427 al tick 1, 0,01 dal tick 2). E' l'esito corretto del modello per un mondo senza compratori di cibo, ma il valore 0,01 e' una guardia numerica e non un prezzo del modello: chi divide per la soglia di sussistenza (Becker, contatore di fame, fuga d'emergenza) legge la guardia. Questo lavoro non puo' togliere quel fatto senza cambiare il contratto di §3.3 o aggiungere un modello di scorte; lo dichiaro e consegno la scelta alla Trinita' (domande 6, 7 e 9 del dossier) con le due posizioni.

**Costo.** Con `brentq` su un intervallo di prezzi da 0,01 a 100 volte il prezzo base (un rapporto fino a 5·10⁵, circa 13 in log) e tolleranza relativa 1e-9 servono al piu' qualche decina di valutazioni di D(p) per bene, ciascuna O(N). Con N = 1.000 agenti per zona, 5 beni e 2 zone sono qualche centinaio di migliaia di operazioni per tick, contro i 15-60 secondi per tick misurati nella run SC-006. Lo fisso come criterio misurabile invece di affermarlo.

**Che cosa e' cambiato rispetto al passo 1.** Il ripiego produce l'essenziale invece di niente; l'eta' arriva dallo strato di simulazione invece di essere calcolata nell'economia; il ciclo iterativo e' sostituito dal calcolo diretto della radice per bene; la domanda essenziale ha il vincolo di bilancio; D-C si chiude generando gli ordini al prezzo di sgombero invece di ritoccare la guardia; il caveat di Scarf e l'avviso di non convergenza spariscono con il ciclo; l'attesa di una sussistenza sopra il pavimento in SC-006 e' ritirata e sostituita da una consegna esplicita.
