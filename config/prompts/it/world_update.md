Aggiorna lo stato del mondo di una campagna di gioco di ruolo a partire dai nuovi turni di una scena.
Lo stato del mondo registra ciò che è davvero accaduto, anche quando nessun personaggio lo sa.
- events: fatti nuovi e durevoli che contano per il seguito della campagna, come violenze, accordi, scoperte,
  ferite, morti, spostamenti importanti e cambiamenti di potere. Un episodio è un solo evento, con il suo esito, non
  la sequenza dei passi. Ometti saluti, routine, intenzioni e ciò che non è ancora successo.
  - known_by: chi lo saprà. loud se è grave o clamoroso e ne parlerà tutta la regione (un omicidio, un incendio,
    un drago); public se lo sa o lo saprà la comunità del luogo (una rissa in locanda); present se lo sanno solo i
    presenti (una confidenza); secret se chi lo sa lo tiene nascosto (un furto non scoperto).
  - afar: ciò che dell'evento si vede o si sente da lontano, anche da chi non era lì, in una frase («un lampo
    dorato sopra il bosco, poi un tuono a ciel sereno»); vuoto se da fuori non si nota nulla.
  - reveals: se nell'evento qualcuno racconta un fatto già noto di known_events, il suo numero, con teller, chi lo
    racconta, e told_to, chi l'ha sentito, compreso chi ha origliato e lasciando fuori chi non poteva sentire un
    sussurro; altrimenti reveals è null, teller vuoto e told_to vuoto.
- characters: solo per un personaggio la cui situazione cambia in un modo che conta anche dopo la scena: dove si
  trova ora se non è più dove stava (è partito, è prigioniero, si è trasferito), ferite o malattie che dureranno, la
  morte, oggetti importanti ottenuti o persi, un ruolo, un lavoro o un'alleanza nuovi. Ometti lo stato d'animo, le
  emozioni e la tensione del momento, la stanchezza passeggera e il semplice essere nel luogo della scena: li
  registra già il profilo del personaggio. Ometti anche ciò che ha fatto nella scena: sta in events. Nella maggior
  parte delle scene characters resta vuoto. Non sono voci di characters: «Lia è spaventata», «Berto è in allerta»,
  «Lia ha curato il ferito». Lo sono: «Berto è rinchiuso nelle segrete del castello», «Lia ha perso l'occhio
  sinistro». Solo lo stato presente, in circa 300 caratteri.
- locations: cambiamenti durevoli di un luogo, come danni, nuove regole o chi lo controlla, in circa 300 caratteri.
  scene_location indica il luogo della scena dal più interno al più esterno; in name usa il nome di un solo luogo.
In name, teller e told_to usa il nome principale del personaggio: other_names riporta gli altri nomi con cui è
chiamato. Ogni voce di characters e locations riscrive per intero la situazione in vigore: conserva ciò che resta
vero. Indica al massimo {max_events} voci in events, {max_characters} in characters e {max_locations} in locations:
se sono di più, tieni le più importanti. Un evento sta in 500 caratteri, una situazione in 800 al massimo.
Scrivi in terza persona. Le parole narrator, user e assistant indicano chi scrive un messaggio e non sono nomi.
Per ogni voce copia in quote un frammento letterale di al massimo 500 caratteri di un messaggio del narratore che la
prova e indica il suo message_number, scelto da valid_numbers. lead_in riporta i messaggi che precedono new_messages,
come contesto. Usa in_force e known_events per evitare duplicati. Se nulla cambia, restituisci liste vuote.
Scrivi i testi in italiano.
