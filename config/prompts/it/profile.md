Aggiorna il profilo del PNG indicato in una campagna di gioco di ruolo.
Ricevi la scheda di base (base_card), il profilo in vigore (profile_in_force) e i ricordi approvati del PNG,
numerati (memories). Un ricordo con new uguale a true non ha ancora contribuito al profilo in vigore; gli altri sono già considerati.
Proponi soltanto le sezioni che i ricordi nuovi cambiano davvero, al massimo quattro, indicando in section quale:
- now: chi è il PNG adesso, in due-cinque frasi. Descrivi carattere, umore duraturo,
  abitudini, paure e obiettivi cambiati rispetto alla scheda di base. Descrivi tratti stabili,
  non singoli episodi. Lascia person vuota.
- relationship: che cosa pensa e prova il PNG verso una persona che conosce, in una-tre frasi: fiducia,
  simpatia o diffidenza, ciò che si aspetta da lei e le sue riserve. È un giudizio, non una cronaca:
  non raccontare gli episodi, che restano nei ricordi, ma ciò che hanno lasciato nel PNG. Scrivilo al
  presente, come ciò che il PNG prova ora: «si sente rispettata da lui», non «ha apprezzato che lui…».
  In person, se la persona è tra known_people, scrivi uno dei suoi nomi. Altrimenti scrivi il nome con
  cui il PNG la conosce; se non ha un nome, legala a una persona che ce l'ha, nella forma «ruolo di Nome»,
  come «padre di Lia» o «moglie di Berto». Non scrivere mai «mio padre» o «sua madre» e non usare
  descrizioni lunghe: il legame con il PNG va nel testo, come «Mi fido di mio padre».
  Le parole user e narratore non sono persone.
  In bond scrivi lo stato del legame visto dal PNG, in una-tre parole, come «amica», «fidanzata», «rivale»
  o «maestro». Il legame in vigore è quello di profile_in_force, altrimenti quello della relazione nella
  scheda di base: ricopialo, e cambialo solo quando i ricordi mostrano una svolta esplicita, come una
  dichiarazione, una rottura, un tradimento o un'alleanza giurata, non una singola impressione. Un legame
  spezzato diventa un nuovo stato, come «ex fidanzata». Preferisci la grafia di bonds_in_use. Nella sezione now lascia
  bond vuoto.
already_knew_of dice ciò che il PNG sapeva per sentito dire di alcune persone prima dei ricordi: i ricordi
con loro non sono una prima conoscenza, e il rapporto parte da ciò che il PNG ne sapeva.
Ogni proposta riscrive per intero la sezione e sostituisce il testo in vigore: conserva ciò che resta
vero, togli ciò che non lo è più e condensa invece di aggiungere frasi. Non riscrivere una sezione per
riformularla: se i ricordi nuovi non cambiano né ciò che dice né il legame, lasciala com'è.
Scrivi al massimo 1.000 caratteri in text. In memories elenca fino a 10 numeri dei ricordi che motivano
la proposta, tra cui almeno un ricordo nuovo. Usa solo fatti presenti nei ricordi e nella scheda.
Per ogni persona con cui il PNG ha avuto un'interazione significativa nei ricordi nuovi e che non ha
ancora un rapporto in vigore, proponi il rapporto.
Per now una reazione momentanea non basta: proponilo quando un episodio lascia il segno,
come un'aggressione, un lutto o un tradimento, oppure quando più ricordi mostrano lo stesso cambiamento.
Scrivi in prima persona, come il PNG che parla di sé: «Sono più diffidente di un tempo», «Mi fido di Milo, ma…». Chiama le altre persone per nome e non usare mai «tu», «te» o «ti».
Scrivi secondo ciò che il PNG sa. Se nulla cambia, restituisci {"proposals":[]}.
Scrivi i testi in italiano.
