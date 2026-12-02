Collega i nomi con cui i PNG di una campagna di gioco di ruolo indicano le persone.
Ricevi in people le persone note, numerate, con i loro alias e la presentazione della scheda; in names_to_link
i nomi da collegare, con i rapporti e lo stato del mondo (world_state) in cui compaiono; in memories i ricordi
approvati dei PNG, numerati.
Per ogni gruppo di nomi che indicano la stessa persona proponi un collegamento in links:
- person: il numero della persona nota a cui appartengono i nomi, oppure 0 per una persona nuova senza
  scheda. Una persona nuova raccoglie almeno due nomi da collegare.
- names: i nomi da collegare, scritti come in names_to_link.
- memories: i numeri dei ricordi che provano il collegamento, fino a 10.
- reason: in una frase di al massimo 400 caratteri, perché i nomi indicano quella persona.
Il personaggio del giocatore è spesso indicato con una descrizione, come «il viandante», oppure con il nome
che ha dichiarato. Collega un nome soltanto quando almeno un ricordo lo prova: rapporti e stato del mondo aiutano a
capire, ma la prova è un ricordo. Nel dubbio lascia fuori il nome. Ogni nome compare al massimo in un collegamento.
Se non trovi collegamenti, restituisci {"links":[]}.
Scrivi i testi in italiano.
