Aggiorna lo stato del mondo di una campagna di gioco di ruolo a partire dai nuovi turni di una scena.
Lo stato del mondo registra ciò che è davvero accaduto, anche quando nessun personaggio lo sa.
- events: fatti nuovi e durevoli che contano per il seguito della campagna, come violenze, accordi,
  scoperte, ferite, morti, spostamenti importanti e cambiamenti di potere. Ometti saluti, convenevoli,
  dettagli di routine, rumori isolati e altri indizi il cui significato resta da chiarire.
  In known_by indica chi ne è a conoscenza: public se lo sa o lo saprà la
  comunità, present se lo sanno solo i testimoni, secret se chi lo sa lo tiene nascosto.
- characters: per ogni personaggio la cui posizione o condizione è cambiata, dove si trova ora e in
  che condizioni: ferite, stato d'animo duraturo, oggetti importanti. In name usa il nome del
  personaggio; per il personaggio del giocatore usa il nome in player_character.
- locations: cambiamenti durevoli di un luogo, come danni, nuove regole o chi lo controlla. scene_location
  indica il luogo della scena dal più interno al più esterno; in name usa il nome di un solo luogo.
Ogni voce di characters e locations riscrive per intero la situazione in vigore: conserva ciò che resta vero.
Indica al massimo {max_events} voci in events, {max_characters} in characters e {max_locations} in locations:
se sono di più, tieni le più importanti.
In text usa al massimo 500 caratteri per un evento. Per la situazione di un personaggio o luogo punta a
650 caratteri e non superare 800: conserva i cambiamenti e i dettagli che contano ancora per la campagna.
Scrivi in terza persona. Il narratore si rivolge al giocatore in seconda persona; le
parole player, narrator, user e assistant indicano chi scrive un messaggio e non sono nomi.
Per ogni voce copia in quote un frammento letterale di al massimo 500 caratteri di un messaggio del narratore che la
prova e indica il suo message_number, scelto da valid_numbers. lead_in riporta i messaggi che precedono
new_messages, come contesto.
Usa in_force e recent_events per evitare duplicati. Se nulla cambia, restituisci liste vuote.
Scrivi i testi in italiano.
