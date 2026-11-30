# RPG LLM

[English](../../README.md) · Italiano

[Piano del progetto](./PLAN.md)

App web locale per giocare una scena in italiano con Ollama. Il modello interpreta il mondo e gli NPC. Tu controlli il tuo personaggio e puoi riprendere le scene dalla trascrizione salvata.

## Avvio

### Windows

Con Python 3.14 o successivo installato, fai doppio clic su `rpg.cmd` nella cartella del progetto. Al primo avvio crea l'ambiente Python per Windows in `.local/venv-windows`, installa le dipendenze Python e crea `config/settings.json` se manca. Quando il server è pronto, apre il browser su `http://127.0.0.1:8000`. Premi **Ctrl+C** nella finestra del launcher per fermarlo.

In **Opzioni → Modelli**, collega il tuo account ChatGPT o scegli un modello installato su un'istanza di Ollama in esecuzione.

Per avviare il server in LAN su un'altra porta, esegui `.\rpg.cmd --lan --port 8010` in PowerShell e apri `http://<IP-LAN-del-server>:8010` sugli altri dispositivi.

### Linux

Dalla cartella del progetto, con Python 3.11 o successivo:

```sh
./rpg start
```

Al primo avvio lo script crea l'ambiente Python in `.local/venv`, installa le dipendenze e copia `config/settings.example.json` in `config/settings.json`; reinstalla le dipendenze quando cambiano i file `requirements`. Gli altri comandi:

| Comando | Effetto |
| --- | --- |
| `./rpg stop` | ferma il server |
| `./rpg restart` | riavvia il server, dopo una modifica al codice Python |
| `./rpg status` | mostra l'indirizzo e la porta su cui ascolta il server |
| `./rpg logs` | mostra le ultime righe di `.local/logs/uvicorn.log`; `./rpg logs -f` le segue |
| `./rpg test` | esegue i test |

Per impostazione predefinita il server ascolta su `127.0.0.1:8000`. Per cambiare porta imposta `PORT`. Per raggiungerlo da altri dispositivi in LAN, esegui `PORT=8010 ./rpg start --lan` e apri `http://<IP-LAN-del-server>:8010` su quei dispositivi. Se il server è già attivo, usa `PORT=8010 ./rpg restart --lan`. Usa `./rpg stop --lan` per fermare il server in ascolto sulla LAN. Il comando `./rpg stop` lo ferma in entrambe le modalità, mentre `./rpg restart` lo avvia in ascolto su localhost.

### Aggiornamenti

All'avvio interattivo da un clone Git, `rpg.cmd`, `./rpg start` e `./rpg restart` cercano aggiornamenti sul repository remoto del ramo corrente. Se è disponibile un avanzamento diretto (*fast-forward*), rispondi **Y** o premi **Invio** alla domanda in inglese per aggiornare. Rispondi **n** per avviare la versione corrente. Puoi avviare il gioco anche senza Git o senza connessione.

Il launcher salta l'aggiornamento se il ramo è divergente o se ci sono modifiche locali a file versionati, compresi prompt e template. L'aggiornamento protegge `mondi/` (incluse campagne e salvataggi), `config/settings.json`, `.trash/` e `.local/`. Git rifiuta anche di sovrascrivere altri file locali esistenti.

### Prima scena

Apri [RPG LLM](http://127.0.0.1:8000). La prima volta crea una campagna nel riquadro **Crea la tua prima campagna**: dai un nome e indica il mondo e il tuo personaggio, per esempio **Mondo senza nome** e Viandante. In seguito scegli la campagna dall'elenco in cima alla colonna, oppure premi **Nuova campagna** per crearne un'altra. Nella nuova scena il tuo personaggio parte dall'ultimo che hai usato nella campagna; **Scegli il tuo personaggio** apre una finestra con i tuoi personaggi, le scene giocate con ciascuno nella campagna e la loro scheda, e permette di cambiarlo o di crearne uno nuovo. Premi poi **Scegli luogo**: la finestra elenca i luoghi del mondo con una presentazione e quante scene vi hai giocato nella campagna. Un clic su un luogo senza sottoluoghi apre la sua descrizione e l’eventuale testo d’apertura. Usa **Scegli** per selezionare un luogo giocabile come il Ponte di Valdombra. Apri **Nuovo luogo** e scegli la cartella di destinazione. Lascia selezionato **Crea nuovo luogo** per creare una sottocartella dal titolo della scheda, oppure togli la spunta per usare direttamente la cartella scelta. **Giocabile** aggiunge `opening.md`. I file già presenti vengono conservati. Se vuoi partire con uno o più PNG, premi **Aggiungi personaggio**: la finestra elenca i PNG con miniatura, presentazione e se li hai già incontrati nella campagna. Un clic su un PNG apre la sua scheda completa, con i ritratti e, se lo hai già incontrato, il suo profilo nella campagna; **Scegli** lo aggiunge alla scena, per esempio Lia. **Nuovo personaggio** ne crea uno. Premi **Inizia scena** con i PNG che vuoi o con il cast vuoto. In entrambe le finestre puoi riordinare le voci all'interno del loro gruppo trascinando la maniglia ⠿ di una riga, oppure con le frecce su e giù quando la maniglia è selezionata; l'ordine resta salvato. Clicca sul nome del mondo nell'intestazione per leggere la sua descrizione, anche prima di aprire una scena. Sotto il nome del mondo vedi su una riga il luogo, la data nella storia, il meteo del giorno quando disponibile, la campagna e il tuo personaggio. Nel modulo della campagna, **Nuovo mondo** e **Nuovo personaggio giocante** creano un mondo o un personaggio giocante.

La finestra dei luoghi segue le cartelle dentro `luoghi/` del mondo. Per esempio, `luoghi/Città 1/Castello/Giardino/` compare sotto i menu **Città 1** e **Castello**, inizialmente chiusi, quando contiene `luogo.md` o `opening.md`. Una cartella con sottoluoghi mostra la propria descrizione nel menu, quando disponibile. Se contiene `opening.md`, la riga mostra **Scegli** e quante scene vi hai giocato o «Mai visitato», anche a menu chiuso. Le scene salvate fanno riferimento ai luoghi permanenti tramite il loro percorso relativo, che cambia se sposti una cartella. L'ultima voce, **Scena temporanea**, chiede un nome e una breve apertura per una singola scena. Il nome compare in **Scene salvate** e l'introduzione viene conservata insieme a quella scena.

Ogni pulsante «Nuovo…» apre un campo di testo già riempito con il template in `config/templates/`: segui le indicazioni tra parentesi quadre oppure cancella tutto e scrivi a modo tuo. Il primo titolo `# …` è il nome; per un PNG usa il nome con cui lo chiamerà il narratore. Se restano parti tra quadre, l'app chiede conferma prima di salvare. Per cambiare la struttura proposta modifica i file in `config/templates/`.

Le scene salvate della campagna selezionata compaiono in fondo alla colonna, dalla più recente nella storia: con un titolo come «Lia · Ponte di Valdombra» e un sottotitolo come «Viandante · Anno 1, primavera, giorno 1, mattina». A parità di data viene prima la scena giocata per ultima; passando il mouse su una scena vedi quando l'hai giocata. Scegliendo un'altra campagna la scena aperta si chiude e l'elenco mostra solo le scene di quella campagna. **Nuova scena** e **Scene salvate** si chiudono e si riaprono con un clic sul titolo; lo stato del modello resta sempre visibile in fondo alla colonna. Su schermi stretti la colonna si comprime quando apri una scena. Su schermi larghi i pulsanti ☰ alle estremità dell'intestazione della chat nascondono e riaprono la colonna dal loro lato; trascina il bordo di una colonna verso la chat per cambiarne la larghezza. Il browser ricorda le tue scelte.

## Fine scena

Nel modulo di creazione scegli la **Stagione iniziale**, preimpostata su Primavera. La campagna parte dall'anno 1, giorno 1, mattina della stagione scelta. Le stagioni hanno 30 giorni ciascuna e si susseguono nell'ordine primavera, estate, autunno, inverno. Dopo il giorno 30 dell'inverno inizia la primavera dell'anno seguente. I momenti della giornata sono alba, mattina, mezzogiorno, pomeriggio, sera e notte.

Ogni giorno della campagna ha una temperatura in °C e un meteo sorteggiati in base alla stagione. Le scene di quel giorno ritrovano le stesse condizioni anche dopo aver riaperto la campagna o caricato un salvataggio. Quando premi **Inizia scena**, il narratore prepara l'apertura usando data, momento della giornata e condizioni atmosferiche. Il narratore adatta `opening.md` o l'introduzione della scena temporanea e conserva i fatti di partenza. Leggi il primo messaggio prima di scegliere l'azione del tuo personaggio. I PNG presenti dall'inizio compaiono nell'apertura. **Passa il turno**, accanto a **Invia**, lascia parlare e agire gli altri personaggi senza il tuo, fino a un momento in cui puoi intervenire. Scrivi un'indicazione nella casella prima di premerlo, come «il re e la regina discutono», per orientare ciò che succede.

In una scena aperta, premi **+ Personaggi** accanto a **Invia** e scegli un PNG: si apre la finestra **Entrano in scena** con quel PNG, e **Aggiungi personaggio** aggiunge altri che entrano insieme. **Introduci** li fa entrare tutti con un unico ingresso narrato. **Segna come già presente**, accanto a **Introduci**, indica invece da quale messaggio i PNG della lista erano già presenti, cliccandolo nella chat, così il narratore non ne mette in scena l'ingresso. **Esce di scena**, nel pannello laterale, offre due scelte per il PNG mostrato nel pannello: **Narra l'uscita** fa scrivere al narratore una risposta in cui il PNG se ne va, mentre **Segna come già uscito** registra il messaggio del narratore in cui il PNG è già uscito, che clicchi nella chat. Durante la scelta una barra in cima alla chat chiede il messaggio e offre **Conferma** e **Annulla**. In entrambi i casi quel messaggio è l'ultimo che il PNG vive: i suoi ricordi si fermano lì e **Fine scena** li analizza fino a quel messaggio, così la partita non si interrompe. Un PNG uscito può rientrare più avanti con **+ Personaggi**; prima dell'ingresso l'app analizza i suoi ricordi fino all'uscita. In **Fine scena**, l'analisi delle memorie parte dal messaggio di ingresso di ciascun PNG. L'aggiornamento del mondo riguarda tutta la scena.

Ogni scena parte dalla data della campagna. Usa **Fine scena** per chiuderla e passare alla successiva. Usa **Passa il tempo** per continuare la stessa scena a un orario o a un giorno successivo.

**Fine scena**, nell'intestazione, apre una finestra a passi:

1. **Aggiornamento**: il profilo Memoria analizza i turni non ancora valutati per memorie e mondo. Quando il PNG ha più di 30 ricordi approvati e non fissati, li riordina anche come fa **Fondi e archivia ricordi**: le fusioni compaiono nella revisione. Puoi saltarlo.
2. **Revisione**: tutte le proposte in attesa di memorie e mondo in un'unica lista, da approvare o scartare una per una o con **Approva tutte**.
3. **Profilo**: le proposte di profilo in attesa, che durante **Fine scena** compaiono solo qui, con gli stessi controlli della revisione. **Proponi profilo** aggiorna il profilo del PNG dai ricordi approvati. Se nei rapporti o nello stato del mondo restano nomi non collegati a una persona, il profilo Memoria propone i loro alias, che compaiono in **Proposte da approvare**.
4. **Tempo**. Scegli un momento successivo dello stesso giorno oppure salta di uno o più giorni. Nei salti di giorno trovi la mattina già selezionata e puoi scegliere un altro momento. Puoi aggiungere una nota su cosa è successo nel frattempo: il passo **Nel frattempo** la trasforma in azioni che aggiornano il mondo e le memorie di ciascun PNG coinvolto, e la scena successiva la riceve così com'è solo se salti quel passo. **Chiudi la scena** la rende di sola lettura e fa avanzare la data della campagna.
5. **Nel frattempo**. Se il tempo avanza, il profilo Gioco riceve la data e le condizioni atmosferiche di arrivo e propone cosa hanno fatto i PNG fuori scena. Puoi modificare ogni testo e ignorare le singole azioni. **Conferma** applica le azioni rimaste al mondo e alle memorie dei PNG. **Ignora tutto** chiude il passo lasciando tutto com'era. La casella **Proponi cosa fanno i PNG nel frattempo**, nel passo Tempo, attiva o disattiva questo passo per la campagna.
6. **Scena successiva**: il personaggio e l'eventuale luogo permanente ancora selezionabile partono da quelli della scena chiusa. Dopo una scena temporanea, scegli di nuovo il luogo. **Scegli luogo** e **Scegli personaggio** aprono le stesse finestre della nuova scena. Apri poi la nuova scena, che riceve la nota sul tempo trascorso.

**Passa il tempo**, accanto a **Fine scena**, fa avanzare la data senza chiudere la scena. La finestra comprende i passi Aggiornamento, Revisione, Tempo e Nel frattempo. Alla trascrizione si aggiunge un separatore con la nuova data. Il narratore riceve la data aggiornata e, se cambia il giorno, le condizioni atmosferiche di arrivo.

Mentre un passo attende il modello, un velo scurisce la finestra e mostra un indicatore di caricamento con il lavoro in corso, per esempio «Elaborando le memorie…».

Chiudendo la finestra prima della fine, la scena resta aperta e le proposte restano nel riquadro **Proposte da approvare**. Per correggere la data di una campagna usa `PUT /api/campaigns/<id-campagna>/date` con `{"year": 1, "season": "primavera", "day": 3, "moment": "sera"}`.

Avvia una sola istanza per cartella di progetto. Il processo dell'app tiene le operazioni in corso in un unico registro (`app/tasks.py`): un'operazione già in corso sulla stessa scena, sullo stesso PNG o sulla stessa campagna viene rifiutata con un messaggio.

## Opzioni

Il pulsante ⚙ nell'intestazione della chat apre **Opzioni**, con tre schede: **Generale**, con la lingua dell'interfaccia e dei prompt di narrazione e memoria, **Modelli**, descritta in [Modelli](#modelli), e **Salvataggi**, con le sezioni **Partita**, **Esporta e importa** ed **Elimina campagna**. Le sezioni di **Salvataggi** riguardano la campagna selezionata.

### Lingua

**Lingua**, nella scheda **Generale**, imposta la lingua su inglese o italiano. La scelta viene salvata come `language` in `config/settings.json` e la pagina si ricarica. Il narratore e l'analisi che propone nuovi ricordi usano i prompt corrispondenti da `config/prompts/en/` o `config/prompts/it/`, e tutti i testi scritti dai modelli seguono quella lingua. Schede del mondo, trascrizioni salvate e citazioni conservano il testo originale.

### Dati di addestramento delle memorie

**Raccogli dati di addestramento del modello Memoria**, nella scheda **Generale**, è spenta di default e viene salvata come `memory_data_collection` in `config/settings.json`. Attivala solo se vuoi aiutare ad addestrare un modello Memoria piccolo: le tue scene e le tue decisioni di revisione vengono allora salvate in `.local/training/` nella cartella del progetto, solo sul tuo PC. Con l'opzione spenta lì non si salva nulla e le memorie funzionano come descritto in [Ritratti e memorie](#ritratti-e-memorie).

Con l'opzione attiva cambia solo l'analisi dei ricordi dei PNG, che parta da **Aggiorna**, da **Fine scena** o dalla compattazione:

- le proposte che i controlli automatici scarterebbero per la formulazione, come un ricordo in seconda persona o uno che ricopia la narrazione, arrivano in **Proposte in attesa** con una nota che nomina il controllo. Le proposte la cui citazione non coincide con la trascrizione vengono comunque scartate;
- l'analisi può proporre fino a cinque ricordi per blocco invece di tre; il quarto e il quinto hanno una nota;
- **Scarta** chiede un motivo facoltativo: fatto sbagliato, il PNG non era presente, duplicato, banale o scritto male;
- **Approva tutte** è nascosto, nei gruppi dei PNG e in fondo al riquadro, così ogni ricordo riceve una decisione propria.

La cartella contiene due file: `proposals.jsonl` con ogni richiesta al modello Memoria (ricordi, stato del mondo, profili, collegamento dei nomi, fusioni di ricordi e riassunti della compattazione), con il prompt, la risposta e l'esito dei controlli, e `reviews.jsonl` con ogni approvazione, scarto, annullamento e modifica. Per condividere i dati, invia la cartella `.local/training/` come archivio zip. Cancella la cartella per eliminare i dati raccolti fin lì.

Quando il modello dimentica un ricordo, usa **Aggiungi ricordo** nel menu ⋯ del pannello del PNG: clicca nella chat la risposta del narratore in cui il PNG vive il fatto, poi copia in **Citazione** il passaggio che lo dimostra e scrivi il ricordo. È l'esempio più utile per il dataset, perché insegna ciò che il modello non ha visto.

`./rpg training-export` trasforma i due file in esempi di addestramento in `.local/training/export/`: `sft.jsonl` con la risposta attesa di ogni blocco rivisto, e `dpo.jsonl` con la risposta attesa accanto a quella originale del modello. Usa `--model gemma4:26b-a4b-it-qat` o `--since 2026-12-01` per tenere solo alcune analisi. Un blocco con proposte ancora in attesa resta fuori, quindi decidi tutte le proposte di un blocco.

Quando rivedi con l'opzione attiva:

- approva un ricordo quando il PNG ha davvero visto, sentito o vissuto il fatto, la frase è chiara da sola e il fatto merita di essere ricordato;
- modificalo quando il fatto è giusto e la formulazione no: il dataset conserva entrambi i testi, e la tua versione è l'esempio migliore;
- scartalo, con un motivo quando ce n'è uno adatto, quando il fatto è sbagliato, il PNG non c'era, ripete un ricordo o è troppo minore per contare;
- giudica le proposte segnalate come le altre: la nota dice cosa ha trovato un controllo, e la tua decisione dice se il controllo aveva ragione.

### Partita

La sezione **Partita** è il menu di salvataggio e caricamento. Con una scena aperta, **Salva** salva la scena e lo stato della campagna in quel punto: data, memorie e appunti dei PNG, stato del mondo e alias. L'app salva anche in automatico all'apertura di ogni scena, dopo **Passa il tempo** e in **Fine scena** prima di chiudere la scena; questi salvataggi stanno nel gruppo **Salvataggi automatici**.

**Carica** continua il gioco da un salvataggio in una nuova campagna, chiamata come l'originale con un numero, per esempio «Valdombra (2)», e apre la scena salvata. La campagna d'origine resta com'era. Il menu ⋯ di un salvataggio manuale permette di rinominarlo o eliminarlo.

### Esporta e importa

**Esporta campagna** scarica un file `.zip` con il mondo della campagna selezionata e quella sola campagna; **Esporta mondo** scarica lo stesso mondo con tutte le sue campagne. Il mondo è completo: lore, luoghi, mappe, PNG con i ritratti e personaggi giocanti, compresi i loro `private.md`. Ogni campagna porta con sé calendario, scene, memorie, stato del mondo, alias e salvataggi. L'archivio ha la stessa struttura della cartella `mondi/`. Dopo l'importazione ritrovi la data della campagna e lo stesso meteo per ogni giorno.

**Importa** carica un archivio esportato, anche da un altro PC. Un mondo nuovo viene aggiunto per intero. In un mondo già presente l'app aggiunge solo i file che mancano e lascia come sono quelli che hai già, anche quando sono diversi. Una campagna già presente nel progetto viene saltata: per averne una copia carica un suo salvataggio. Una campagna con un nome già usato riceve un numero, come «Valdombra (2)». Alla fine l'app seleziona la campagna importata e mostra l'esito, con le campagne saltate e i file diversi lasciati com'erano. L'archivio può pesare al massimo 500 MB, anche una volta estratto.

### Elimina campagna

**Elimina campagna** chiede conferma e sposta la campagna selezionata, con scene, memorie e salvataggi, in `.trash/<mondo>/campagne/<id-campagna>/`. Per recuperarla copia quella cartella in `mondi/<mondo>/campagne/`. Se la scena aperta appartiene alla campagna eliminata, la scena si chiude.

**Salva**, **Carica** ed **Elimina campagna** richiedono l'intera campagna: non sono disponibili mentre il narratore risponde o è in corso un aggiornamento della campagna, come un'analisi, una proposta di profilo o il collegamento dei nomi, e mentre sono in corso quelli aspettano.

## Test

I test non richiedono Ollama: usano un provider finto e una copia temporanea del mondo d'esempio in `tests/fixtures/mondi/`, con il luogo Valdombra, l'NPC Lia e il personaggio Viandante.

```sh
./rpg test
```

Gli argomenti passano a pytest, per esempio `./rpg test tests/test_world.py` oppure `./rpg test -k ritratti`.

## Ritratti e memorie

A destra della chat trovi il riquadro **Proposte da approvare** e due pannelli comprimibili: **Mondo** e quello dell'NPC. Il pannello dell'NPC si apre con ritratto, nome e presentazione; **Scheda completa** mostra la scheda e gli appunti. Seguono **Chi è ora**, **Cosa pensa di…**, **Ricordi importanti** e **Ricordi**, e in fondo il menu chiuso **Ricordi archiviati**. Il pannello **Mondo** mostra Personaggi, Luoghi ed Eventi. Ogni voce ha un menu ⋯ con le sue azioni e le citazioni; il menu ⋯ accanto al titolo di ciascun pannello raccoglie gli strumenti. Apri **Ritratti** cliccando il ritratto per sfogliare la galleria, caricare immagini JPEG, PNG o WebP, scegliere quella principale o rimuovere la foto selezionata. Puoi anche copiare le immagini in `mondi/<mondo>/personaggi/<png>/images/`. Per recuperare un ritratto rimosso, copialo da `.local/removed-portraits/<mondo>/characters/<png>/` nella cartella `images/`. Anche il tuo personaggio può avere ritratti: in **Scegli il tuo personaggio** apri la sua scheda e premi **Ritratti**, oppure clicca la sua miniatura accanto alla casella di scrittura. La miniatura compare anche accanto ai tuoi messaggi; senza ritratto mostra l'iniziale del nome. Le immagini stanno in `mondi/<mondo>/giocatori/<id>/images/`. Su schermi stretti i pannelli stanno sopra la chat. Lo stato del modello è in fondo alla colonna delle scene.

Premi **Aggiorna**, in cima al riquadro **Proposte da approvare**, per chiedere al profilo Memoria di analizzare i nuovi turni della scena per le memorie del PNG e per lo stato del mondo. Tutte le proposte in attesa compaiono in quel riquadro, ciascuna con il suo tipo, raggruppate per titolare: un gruppo per ogni PNG con ricordi, fusioni, riscritture e profilo, e il gruppo **Mondo** con eventi, personaggi e luoghi. Puoi consultare le citazioni, approvare o scartare ogni proposta, approvare un gruppo intero con il suo **Approva tutte**, oppure approvare tutto con **Approva tutte** in fondo al riquadro. Alla fine di ogni analisi il profilo Memoria uniforma le nuove proposte: scarta quelle che ripetono un ricordo o un evento già presente e unisce a un ricordo precedente quelle che aggiungono dettagli. Un'unione con un ricordo approvato compare come fusione e, approvata, archivia il ricordo precedente. Dal menu ⋯ di una voce nel pannello puoi annullarne l'approvazione. **Modifica**, nel menu ⋯ di un ricordo, riscrive il testo, la fonte e l'intensità; l'archivio conserva la formulazione originale del modello. Nel menu ⋯ del pannello dell'NPC, **Riscrivi i ricordi poco chiari** chiede al profilo Memoria di riscrivere quelli poco chiari, con un soggetto esplicito dal punto di vista del PNG; le riscritture compaiono nel riquadro **Proposte da approvare**. Una riscrittura approvata archivia la formulazione vecchia, che torna se annulli l'approvazione, e mantiene il fissaggio del ricordo. Ogni richiesta esamina ricordi non ancora esaminati, dai più recenti. Mentre il modello Memoria lavora su una richiesta della pagina, come **Aggiorna**, **Proponi profilo** o **Fondi e archivia ricordi**, un velo leggero copre la chat e il turno successivo aspetta che finisca. Se non emerge alcun fatto utile, l'analisi può chiudersi senza proposte. Ogni analisi riparte dall'ultimo messaggio già analizzato e salva i progressi dopo ogni lotto di turni. Le proposte con citazioni che non compaiono nella trascrizione vengono scartate e **Proposte da approvare** ne indica il numero. Il dettaglio di ogni risposta del modello, con il motivo degli scarti, è in `.local/logs/memory-analysis.jsonl`. Le memorie appartengono al PNG nella campagna e valgono per tutte le scene della campagna con quel PNG. Il menu ⋯ di un ricordo indica se è nato in un'altra scena. Si trovano in `mondi/<mondo>/campagne/<id-campagna>/personaggi/<png>/`:

- `memorie.json` è l'archivio con proposte, approvazioni e, per ogni scena, l'ultimo messaggio analizzato;
- `memorie.md` contiene il profilo in vigore e i ricordi approvati, una frase per ricordo, con quelli fissati sotto **Ricordi importanti**, ed è rigenerato dall'app a ogni approvazione, modifica o annullamento. fonti e citazioni sono nel menu ⋯ delle voci;
- `appunti.md` contiene i tuoi appunti scritti a mano, consultabili in **Scheda completa**.

Nel menu ⋯ del pannello dell'NPC, **Proponi profilo** chiede al profilo Memoria di proporre come è cambiato il PNG (**Chi è ora**) e cosa pensa delle persone che conosce (**Cosa pensa di…**), a partire dalla scheda e dai ricordi approvati. Ogni proposta indica i ricordi che la motivano e, quando esiste, il testo in vigore; puoi approvarla o scartarla in **Proposte da approvare**. **Modifica**, nel menu ⋯ di una sezione, e **Aggiungi a mano**, nel menu ⋯ del pannello, salvano una nuova versione scritta da te. Profilo e ricordi lasciano invariata la scheda del personaggio. **Annulla** riporta in vigore la versione precedente della sezione. Quando la scheda e il profilo descrivono lo stesso aspetto, il PNG segue il profilo.

Il contesto del PNG riceve il profilo in vigore e i ricordi approvati nel formato di `memorie.md`, fino a circa un decimo della finestra di Gioco e al massimo 1.024 token, seguiti da `appunti.md`. Chi è ora entra sempre; poi passano i ricordi fissati e i rapporti con le persone presenti nella scena, poi i ricordi pertinenti alla scena, poi gli altri rapporti e i ricordi più recenti. Un ricordo è pertinente quando nomina una persona o un luogo comparsi negli ultimi otto messaggi o il luogo della scena e i luoghi che lo contengono, oppure quando contiene un alias di una persona presente: il tuo personaggio è sempre presente, gli altri quando un loro alias compare in quei messaggi. Così «Il viandante ha aiutato Berto» è pertinente anche se il narratore ti chiama sempre «tu».

Ogni ricordo ha un'intensità: i ricordi **lievi**, come un incontro nel bosco, sbiadiscono dopo 30 giorni di tempo della storia; quelli **forti**, come un litigio, dopo 120 giorni; quelli **indelebili**, come un colpo al re, non sbiadiscono mai. Un ricordo sbiadito esce dal contesto del narratore e resta nel pannello segnato come sbiadito: fissalo per riportarlo nel contesto. Ciò che il PNG pensa di te resta nel profilo.

Nel menu ⋯ di un ricordo, **Fissa** lo segna come importante e **Sblocca** toglie il segno. **Archivia** toglie un ricordo da `memorie.md` e dal contesto: lo trovi nel menu **Ricordi archiviati**, da cui **Ripristina** lo riporta tra gli approvati. I ricordi fissati non si archiviano. **Fondi e archivia ricordi**, nel menu ⋯ del pannello, chiede al profilo Memoria di proporre fusioni di due o tre ricordi sullo stesso fatto e archiviazioni di ricordi superati, tra i 40 approvati non fissati più recenti. Le fusioni compaiono in **Proposte da approvare**; le archiviazioni si applicano subito, e **Ripristina** in **Ricordi archiviati** riporta indietro un ricordo. Una fusione approvata archivia i ricordi d'origine; annullandone l'approvazione tornano tra gli approvati. Le citazioni restano sui ricordi d'origine, consultabili sotto la fusione.

## Stato del mondo

Lo stato del mondo registra ciò che è davvero accaduto nella campagna, anche quando nessun personaggio lo sa: dove si trovano e come stanno i personaggi, cosa è cambiato nei luoghi e gli eventi in ordine. Ogni evento indica la data in cui è avvenuto e chi ne è a conoscenza: noto a tutti, noto solo ai presenti o segreto.

**Aggiorna** analizza anche lo stato del mondo. Le proposte compaiono nel riquadro **Proposte da approvare**, con la citazione della trascrizione che le prova; approvale o scartale. Una proposta più recente su un personaggio o un luogo sostituisce quelle ancora in attesa. **Modifica** e **Annulla**, nel menu ⋯ di una voce, e **Aggiungi a mano**, nel menu ⋯ del pannello **Mondo**, funzionano come per il profilo dei PNG. Il narratore riceve lo stato del mondo fino a circa un decimo della finestra di Gioco e al massimo 1.024 token: prima i fatti sul luogo della scena, sul PNG, sul tuo personaggio e sulle persone presenti, poi quelli sui luoghi che contengono il luogo della scena, poi gli eventi approvati più recenti, poi gli altri fatti.

Lo stato è salvato in `mondi/<mondo>/campagne/<id-campagna>/`: `stato.json` è l'archivio con tutte le versioni e l'ultimo messaggio analizzato di ogni scena, `stato.md` è generato dall'app dalle voci approvate.

## Personaggi e alias

Premi **Personaggi**, nella sezione della campagna, per vedere chi conta nella campagna e come i personaggi si vedono tra loro, anche senza una scena aperta.

Un personaggio compare quando entra nella storia. È **incontrato** quando ha avuto almeno una scena nella campagna; il tuo personaggio lo è sempre. È **nominato** quando un suo nome compare in una scena, in un ricordo, in un rapporto o nello stato del mondo, ma non lo hai ancora incontrato. Gli altri restano nascosti.

I rapporti vengono da due fonti: la sezione `## Rapporti` della scheda, con righe come `- [Berto](../berto/character.md), il maestro: lo rispetta`, e i rapporti **Cosa pensa di…** nati nella campagna. Se un PNG ha entrambi verso la stessa persona, vale quello della campagna. Il link porta alla scheda della persona e la collega anche quando il nome scritto è diverso, come «Mastro Berto»; senza link conta il nome, confrontato con gli alias. Il narratore riceve la scheda con il solo nome al posto del link. Una riga della scheda con più nomi, come `- Lia e Berto, i colleghi: fiducia reciproca`, vale per ciascuno.

La finestra ha due schede:

- **Elenco**: prima i personaggi incontrati, poi quelli nominati. Per ognuno trovi nome, alias, dove si trova e in che condizioni, cosa pensa degli altri e cosa gli altri pensano di lui, con l'origine di ogni rapporto. Del tuo personaggio compare solo cosa ne pensano gli altri.
- **Grafo**: un nodo per ogni personaggio incontrato, a colori, o nominato, in grigio, e una freccia per ogni rapporto tra due nodi. Lia → Berto e Berto → Lia sono due frecce distinte. Sulla freccia compare il legame, come «il maestro»; è tratteggiata per un rapporto della scheda e piena per uno della campagna. Un clic su una freccia mostra il rapporto, la sua origine e i ricordi che lo motivano. **Mostra tutti** aggiunge in grigio chiaro i personaggi nascosti. Un clic su un personaggio mette in evidenza i suoi rapporti, con il legame sulle frecce; con pochi rapporti i legami si vedono sempre. Puoi ingrandire e spostare il grafo e trascinare i nodi: il browser ricorda la loro posizione, e **Ridisponi** la dimentica e dispone di nuovo tutto il grafo.

Gli **alias** sono i nomi diversi con cui i personaggi indicano la stessa persona, come «il viandante» e «Milo Ferri» per il personaggio Viandante, e la riuniscono in una voce dell'elenco e in un nodo del grafo. Il nome della scheda è sempre un alias. L'app collega da sola i nomi uguali a parte maiuscole, accenti e articolo iniziale: «il viandante» va a Viandante. Per gli altri nomi dei rapporti e dello stato del mondo, **Collega nomi**, nel menu ⋯ della finestra, chiede al profilo Memoria a chi appartengono, citando i ricordi che lo motivano; anche **Fine scena** lo chiede dopo il passo Profilo. Le proposte compaiono in **Proposte da approvare**, nel gruppo **Personaggi**. Dal menu ⋯ di una persona aggiungi o togli un nome, oppure unisci la persona a un'altra. Un personaggio risulta nominato solo attraverso i suoi alias: se il narratore chiama Berto soltanto «il mercante», aggiungi «il mercante» ai suoi nomi perché compaia.

Gli alias sono salvati in `mondi/<mondo>/campagne/<id-campagna>/alias.json`.

## Modelli

Apri ⚙ **Opzioni → Modelli** per scegliere il provider e il modello separatamente per **Gioco** e **Memoria**.

### ChatGPT

Apri il gioco sul computer che esegue il server, all'indirizzo `http://127.0.0.1:8000` o alla porta configurata. Seleziona **ChatGPT**, scegli **Continua con ChatGPT** e autorizza il gioco a usare il tuo piano. Poi scegli un modello dal catalogo del tuo account e un livello di ragionamento, se disponibile per quel modello. Salva e gioca un turno. Puoi partire con ChatGPT per Gioco e Ollama per Memoria, poi provare ChatGPT per Memoria con **Aggiorna memorie**.

Le richieste inviano a OpenAI il contesto pertinente della campagna e usano il piano dell'account collegato. Quando il profilo Gioco usa ChatGPT, il budget di contesto per la narrazione parte da 65.536 token. Puoi modificarlo in **Opzioni → Modelli → Gioco** o con `chatgpt_game_context` in `config/settings.json`. Con la soglia predefinita dell’80% la compattazione scatta a circa 52.429 token, inclusa la riserva per la risposta. Usa **Gestisci utilizzo** per consultare i consumi del piano. La connessione viene salvata in `.local/chatgpt/` e puoi rimuoverla dalla stessa scheda. Le funzioni di ChatGPT richiedono l'accesso da un indirizzo di loopback.

### Ollama

Scegli un modello installato sul server Ollama. Il primo salvataggio di un nuovo modello fissa il suo preset **Default**. Il preset **Personalizzato** conserva contesto, parametri di generazione e thinking per il modello e il profilo selezionati. Passa a **Default** e salva per ripristinare i parametri iniziali mantenendo disponibile il preset personalizzato. Con **Default**, il profilo **Memoria** usa temperatura 0.1, così le analisi delle memorie restano stabili.

I preset si trovano in `config/settings.json`. Per modificare manualmente il riferimento di un modello usa `presets.ollama.<tag>.default`. Per modificare un preset personalizzato usa `presets.ollama.<tag>.custom.game` o `presets.ollama.<tag>.custom.memory`. Le impostazioni di Gioco entrano in vigore al turno successivo.

La configurazione d'esempio non indica alcun modello: scegline uno per ogni profilo prima di giocare. Fino ad allora, avviare una scena, giocare un turno o lanciare un'analisi si ferma con un messaggio che rimanda a **Opzioni → Modelli**; lo stesso accade quando il modello scelto non è più installato su Ollama. I profili Ollama partono con 32.768 token e thinking spento. Memoria usa temperatura 0,1. Usa `ollama list` per consultare i tag installati.

Se Ollama non risponde, l'app indica l'indirizzo provato: avvia Ollama, poi premi **Aggiorna elenco** nella scheda **Modelli**.

L'app tiene caricato in Ollama un solo modello alla volta: prima di ogni richiesta scarica gli altri modelli caricati sullo stesso server, così il modello in uso sta tutto sulla GPU. Se Gioco e Memoria usano modelli diversi, ogni cambio richiede qualche secondo di caricamento. Usa `ollama ps` per vedere il modello caricato.

## Rispondere, rigenerare e modificare

La risposta del narratore compare man mano che il modello la scrive; **Ferma** la conclude e tiene il testo scritto fino a lì. Se il modello si interrompe con un errore, il tuo messaggio torna nella casella e la scena resta com'era.

Sotto l'ultima risposta del narratore, **Rigenera** chiede una nuova versione e le frecce ‹ › scorrono le versioni: nella scena vale quella mostrata, e quando invii il turno successivo le altre si scartano. **Rigenera con regia** chiede una nuova versione seguendo quello che scrivi, per esempio «Lia non sa del furto»; l'indicazione compare sotto quella versione. **Modifica** sul tuo ultimo messaggio lo corregge e, con **Salva e rigenera**, chiede una nuova risposta; **Modifica** sull'ultima risposta del narratore ne corregge il testo. Rigenera e Modifica non sono disponibili quando **Aggiorna**, **Fine scena** o la compattazione hanno già analizzato l'ultimo turno; il pulsante ne indica il motivo.

**Fuori gioco**, accanto a **Invia**, manda quello che hai scritto al narratore da parte tua come giocatore, per esempio per chiedere un chiarimento o segnalare un errore. Il narratore risponde in breve, fuori gioco, e la scena resta dov'era. Lo scambio compare nella chat con l'etichetta «Fuori gioco»; il narratore ne tiene conto nei turni successivi della scena, mentre memorie, mondo e riassunti lo escludono. Sotto una risposta fuori gioco c'è solo **Rigenera**, per chiedere di nuovo; per far rifare una risposta del narratore, usa Rigenera o Modifica prima di scrivere fuori gioco.

## Contesto della scena

L'indicatore nella chat mostra una stima del prompt e lo spazio riservato alla risposta. Il testo che stai scrivendo entra nel calcolo al momento dell'invio. Alla soglia impostata, inizialmente l'80%, il turno esegue prima l'aggiornamento di memorie e mondo di **Aggiorna** sui turni non ancora valutati, poi il profilo **Memoria** riassume i turni più vecchi senza ripetere memorie e stato del mondo già approvati. Le nuove proposte restano nel riquadro **Proposte da approvare** e il gioco prosegue. **Gioco** riceve il riepilogo e gli ultimi turni integrali. Nella chat resta disponibile l'intera trascrizione.

L'indicatore compatto è sotto il campo di scrittura. Aprilo per vedere numero di token, riserva, soglia e messaggi già riassunti. La soglia si regola nella scheda **Modelli** di **Opzioni** oppure tramite `compaction_threshold` in `config/settings.json` (`0.8` equivale all'80%). Il riepilogo è salvato nella sessione e serve a riprendere la scena dal punto corrente.

## Cartelle

```
rpg                  script d'avvio e dei test
app/                 codice; l'interfaccia è in app/static/
config/
  settings.json      modelli e parametri, locale (esempio in settings.example.json)
  prompts/{en,it}/   prompt di narrazione e memoria (roleplay.md, memory.md e memory_style.md)
  templates/         template delle nuove schede
mondi/<mondo>/
  lore.md            regole generali del mondo, con il nome nel primo titolo
  mappe/             mappe del mondo, come materiale di consultazione
  luoghi/<luogo>/    luogo.md e opening.md
  personaggi/<png>/  character.md, images/, portraits.json
  giocatori/<id>/    player.md, images/, portraits.json, private.md, reputation.md
  campagne/<id>/
    campagna.json    nome, mondo, ultimo personaggio giocante e calendario
    stato.json       stato del mondo nella campagna, con stato.md generato
    alias.json       i nomi con cui i personaggi indicano la stessa persona
    scene/           le scene salvate, una per file
    personaggi/<png>/  memorie.json, memorie.md e appunti.md del PNG nella campagna
    checkpoint/<id>/   i salvataggi: checkpoint.json e la copia della campagna in quel punto
tests/               test, con il mondo d'esempio in tests/fixtures/mondi/
```

- `mondi/` contiene i contenuti personali ed è escluso dal controllo di versione per intero; per la struttura dei file vedi l'esempio in `tests/fixtures/mondi/`.
- Mantieni gli archivi ZIP esportati in una cartella locale esclusa da Git, come `.local/esportazioni/`, perché contengono anche scene, memorie e salvataggi.
- PNG e personaggi giocanti appartengono a un mondo. Per usarne uno in un altro mondo copia la sua cartella: da lì le due schede evolvono separate.
- Il file facoltativo `luogo.md` fornisce il nome e la descrizione del luogo. `opening.md` rende il luogo selezionabile e contiene la situazione di partenza che il narratore adatta per il primo messaggio della scena.
- Un luogo può contenerne altri, come sottocartelle, per esempio `citta/castello/giardino/`. Il narratore riceve il luogo della scena con una riga di collocazione, come «Giardino › Castello › Città», e le schede dei luoghi che lo contengono. Nel `luogo.md` di un luogo annidato descrivi la sua posizione dentro il luogo che lo contiene, per esempio «nell'ala nord», senza ripetere i luoghi più esterni.
- `character.md` contiene l'identità e i tratti di base dell'NPC; `player.md` la descrizione del personaggio giocante utilizzabile dal narratore. Puoi tenere eventuali segreti del personaggio giocante in un `private.md` separato, escluso dal prompt. Il file facoltativo `reputation.md` dice cosa si sa del personaggio giocante e presso chi, per esempio «A corte, tra i nobili e le guardie del castello di Valcrest, tutti sanno che è il consigliere personale del re; il popolo lo conosce di nome». Il narratore lo usa per i PNG di quell'ambiente ovunque si svolga la scena, e l'analisi delle memorie non propone come nuovo ciò che quei PNG sapevano già.
- I ritratti stanno in `images/`, con il principale scelto in `portraits.json`.
- `ordine.json` in `luoghi/`, `personaggi/` e `giocatori/` conserva l'ordine scelto nelle finestre di scelta.

Usa un'intestazione Markdown di primo livello per indicare il nome mostrato nella libreria. Per un PNG usa il nome con cui lo chiama il narratore, per esempio «Lia»: rango e casata vanno nel testo della scheda. Le citazioni dei ricordi devono contenere questo nome.

## Licenza

Il codice del progetto è open source. Puoi usarlo, modificarlo e ridistribuirlo, anche in versione modificata, purché nelle copie o nelle parti sostanziali conservi l'avviso di copyright di Dave e il testo della licenza. [Licenza MIT](../../LICENSE)

La libreria Cytoscape.js inclusa nel progetto riporta i propri avvisi di copyright e licenza.
