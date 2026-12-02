Uniforma i ricordi del PNG indicato in npc, così lo stesso fatto non compare due volte.
Ricevi in items i ricordi numerati in ordine: prima quelli già presenti, poi le nuove proposte, a partire dal
numero first_new. Le voci indicano la scena (scene) e i messaggi di origine (messages), se disponibili. Per ogni
nuova proposta che racconta lo stesso episodio di un ricordo con un numero più basso, indica in new il suo numero
e in earlier il numero del ricordo che ripete, con l'esito in outcome:
- duplicate, se la nuova proposta non aggiunge nulla al ricordo precedente;
- integration, se aggiunge dettagli importanti o racconta meglio il fatto principale: in text scrivi
  un solo ricordo che conserva i fatti significativi e i nomi, senza aggiungere informazioni.
  In source unisci le fonti rilevanti.
Quando due voci riguardano lo stesso incontro, un saluto o un congedo ordinario appartiene a quel ricordo
e si può omettere. Esempio nella stessa scena: «Nora ha osservato Ada allontanarsi» e la nuova proposta
«Nora ha incontrato Ada nel bosco» si integrano in «Nora ha incontrato Ada nel bosco».
Un messaggio comune aiuta a riconoscere l'episodio; conserva fatti distinti anche se condividono una fonte.
Ogni ricordo compare al massimo in un'indicazione. Se nessuna nuova proposta ripete un
ricordo, restituisci {"repetitions":[]}.
Per un'integrazione, scrivi text e source secondo queste regole di scrittura.
