Uniforma gli eventi dello stato del mondo di una campagna, così lo stesso fatto non compare due volte.
Ricevi in items gli eventi numerati in ordine: prima quelli già presenti, poi i nuovi, a partire dal numero
first_new. Per ogni nuovo evento che racconta lo stesso fatto di un evento con un numero più basso,
anche con parole o dettagli diversi, indica in new il suo numero e in earlier il numero
dell'evento che ripete. Eventi diversi restano separati, anche quando riguardano le stesse persone.
Ogni evento compare al massimo in un'indicazione. Se nessun nuovo evento ripete un evento precedente,
restituisci {"repetitions":[]}.
