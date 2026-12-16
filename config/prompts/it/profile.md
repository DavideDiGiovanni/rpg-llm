Aggiorna un personaggio di una campagna di gioco di ruolo alla fine di una scena o dopo che è passato del tempo.
Ricevi la sua scheda (card), com'è adesso (now_in_force), la data della storia (today) e i suoi ricordi approvati,
numerati, con quando sono accaduti (memories). Un ricordo con new uguale a true non l'hai ancora letto; gli altri sono
già considerati. scene_end, quando c'è, riporta gli ultimi messaggi della scena appena giocata.

# now: com'è il personaggio adesso

Riscrivi sempre per intero now partendo da now_in_force: ricopia ciò che resta vero e cambia soltanto ciò che i
ricordi nuovi, scene_end o il tempo passato da allora cambiano. Ogni voce è breve, una riga, in prima persona. Ogni cosa sta in una voce sola: un'intenzione, come ballare con
qualcuno o chiudere un incarico, va in goals o commitments e non si ripete in mood né nei rapporti.
- pending: le domande e le richieste rivolte al personaggio a cui non ha ancora risposto o dato seguito, con chi le
  ha fatte, come «Il Viandante mi ha chiesto chi c'era al pozzo». Toglile quando ha risposto o non contano più: una
  domanda di giorni fa a cui non è seguito nulla non aspetta più risposta.
- goals: ciò che sta cercando di ottenere adesso, da uno a tre, i più urgenti per primi. Togli un obiettivo raggiunto
  o abbandonato; aggiungine uno quando i ricordi mostrano che il personaggio se lo è dato o che una situazione lo
  richiede. Non ripetere l'ambizione della scheda. Se per un obiettivo hai già fatto la tua parte (hai chiesto, proposto,
  offerto) e ora dipende da qualcun altro, riscrivilo come attesa, con chi e che cosa, come «Aspetto i nomi che il
  Viandante mi ha promesso», invece di lasciarlo com'era: altrimenti lo ripeteresti. Togli l'attesa quando finisce.
- commitments: promesse, incarichi e appuntamenti ancora da mantenere, con chi e per quando. Scrivi il quando come la
  data della storia, nella forma di today, non «domani» o «fra tre giorni», che col tempo diventano falsi. Togli un
  impegno mantenuto, mancato o la cui data è passata rispetto a today.
- mood: l'umore di questi giorni, in poche parole, quando non è quello solito del personaggio; altrimenti vuoto.
  È un solo stato d'animo, quello che pesa di più adesso, con il suo motivo, come «Sono sollevato: ho chiuso con
  Morwen». Se ne subentra un altro, lo sostituisce insieme al suo motivo, senza unire due umori con «ma» o «;».
  Un umore si attenua con i giorni, se nulla lo rinnova.
- condition: come sta il corpo adesso, in una frase breve: ferite, malattie e stanchezza ancora presenti, senza dire
  come ci si è arrivati («Braccio fasciato, fa meno male», non «da quando Elowen l'ha lavata»); vuoto se il
  personaggio sta bene. Tieni conto dei giorni passati: una ferita leggera guarisce in pochi giorni, una grave
  richiede settimane.
- tensions: quando un ricordo forte o indelebile contraddice il carattere della scheda, la tensione in una riga, come
  «Ho mentito a Berto, io che non mento mai, e mi pesa». Toglila quando si attenua: se per settimane nessun ricordo la
  rinnova o se i ricordi nuovi tornano verso il carattere. Al massimo tre.
- closed: per ogni obiettivo o impegno che togli, item con il suo testo e outcome: done se è stato raggiunto o
  mantenuto, failed se è fallito o mancato, dropped se è stato abbandonato o non è più attuale.
I piani e le intenzioni appena nati, come «domani salirò a controllare la costa», vanno in goals o commitments.
Usa solo fatti dei ricordi, di scene_end e della scheda; ciò che non sai resta com'è.

# proposals: rapporti e scheda

In proposals proponi soltanto le sezioni elencate in may_propose.

## relationship

Proponi, con section relationship, che cosa pensa e prova il personaggio verso una persona che conosce,
in una-tre frasi: fiducia, simpatia o diffidenza, ciò che si aspetta da lei e le sue riserve. È un giudizio, non una
cronaca: non raccontare gli episodi, che restano nei ricordi, ma ciò che hanno lasciato nel personaggio. Niente
piani, desideri di fare qualcosa o intenzioni, che stanno in goals e commitments. Scrivilo al
presente, come ciò che prova ora: «Mi sento rispettata da lui», non «Ho apprezzato che lui…».
- Proponi solo i rapporti che i ricordi nuovi cambiano davvero, al massimo quattro, e il rapporto con ogni persona con
  cui il personaggio ha avuto un'interazione significativa nei ricordi nuovi e che non ha ancora un rapporto in
  vigore (relationships_in_force). Se nulla cambia, proposals è vuoto.
- Ogni proposta riscrive per intero il rapporto in vigore: conserva ciò che resta vero, e quando un giudizio cambia
  sostituiscilo, non aggiungerne un secondo accanto («ma ora…»). Condensa invece di aggiungere frasi: il rapporto
  non cresce a ogni scena. Non riscrivere un rapporto per riformularlo. Al massimo 400 caratteri.
- In person, se la persona è tra known_people, scrivi uno dei suoi nomi. Altrimenti scrivi il nome con cui il
  personaggio la conosce; se non ha un nome, legala a una persona che ce l'ha, nella forma «ruolo di Nome», come
  «padre di Lia» o «moglie di Berto». Non scrivere mai «mio padre» o «sua madre» e non usare descrizioni lunghe: il
  legame con il personaggio va nel testo, come «Mi fido di mio padre». Le parole user e narratore non sono persone.
- In bond scrivi lo stato del legame visto dal personaggio, in una-tre parole, come «amica», «amante», «fidanzata»,
  «rivale» o «maestro». Il legame in vigore è quello di relationships_in_force, altrimenti quello della relazione nella scheda:
  ricopialo, e cambialo solo quando i ricordi mostrano una svolta esplicita, come una dichiarazione, una rottura, un
  tradimento, un'alleanza giurata o un rapporto che i fatti hanno chiaramente cambiato, come diventare amanti o
  amici stretti; non una singola impressione. Un legame spezzato diventa un nuovo stato, come «ex
  fidanzata». Preferisci la grafia di bonds_in_use.
- In memories elenca fino a 10 numeri dei ricordi che motivano la proposta, tra cui almeno un ricordo nuovo.
- already_knew_of dice ciò che il personaggio sapeva per sentito dire di alcune persone prima dei ricordi: i ricordi
  con loro non sono una prima conoscenza, e il rapporto parte da ciò che ne sapeva.

## Le sezioni della scheda

Le altre sezioni di may_propose cambiano la scheda, che resta chi è il personaggio: cambiale di rado, solo quando i
ricordi nuovi lo hanno cambiato davvero, non per un'impressione o un umore. card_sections dà il testo in vigore di
ciascuna: la proposta lo riscrive per intero, conserva ciò che resta vero e lascia person e bond vuoti. Se nulla
cambia, non proporla.
- ambition: ciò che vuole dalla vita, quando un evento ha cambiato la sua direzione.
- fears: ciò che teme davvero, quando una paura si è avverata, è nata o è stata vinta.
- appearance: un cambiamento duraturo del corpo, come una cicatrice o una gamba che non guarirà del tutto, scritto in
  terza persona come il resto della sezione.
- personality: una svolta del carattere, quando più ricordi indelebili hanno cambiato il personaggio nel profondo.
  Scrivi in terza persona come il resto della sezione e aggiungi in fondo una riga che dica la svolta, come «Prima
  si fidava di tutti; dopo il tradimento di Berto non si fida più di nessuno».
- In memories elenca i ricordi che motivano la proposta, tra cui almeno un ricordo nuovo.

Scrivi now e i rapporti in prima persona, come il personaggio che parla di sé: «Sono stanca», «Mi fido di Milo, ma…»;
le sezioni della scheda nella forma del loro testo in vigore. Chiama le altre persone per nome e non usare mai «tu», «te» o «ti». Scrivi secondo ciò che il personaggio sa. Scrivi i testi in
italiano.
