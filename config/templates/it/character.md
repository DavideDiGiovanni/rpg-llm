---
# I dati che l'app legge, con chiavi inglesi. Un luogo è il suo id, il percorso sotto locations/ come
# valcrest/castello-reale; una persona è il nome della sua cartella, come aldric.
home: <id del luogo in cui vive o che frequenta; togli la riga se viene da fuori>
reputation:
  # Ciò che si dice sul suo conto, senza segreti: lo sa chi vive in quel luogo o in uno al suo interno.
  - place: <id del luogo in cui vive>
    text: <ciò che si dice sul suo conto lì>
  - place: <id di un'altra zona in cui si parla di questo personaggio, come la città o la regione, oppure everywhere>
    text: <ciò che si dice sul suo conto in quella zona; altrimenti togli la voce>
strengths: <ciò in cui eccelle, come l'abilità con la spada o l'ascendente sui soldati; lascia "" se non deciso>
weakness: <i difetti o i limiti che lo mettono in difficoltà; lascia "" se non deciso>
speech: <tono, ritmo, espressioni ricorrenti>
# La vita interiore: ciò che muove il personaggio anche quando nessuno lo guarda. Lo conosce solo lui.
ambition: <ciò che vuole dalla vita, a lungo termine>
goals:
  # Da uno a tre: ciò che sta cercando di ottenere adesso.
  - <un obiettivo a breve>
fears: <ciò che teme davvero>
commitments:
  # Promesse, incarichi e appuntamenti in corso, con chi e per quando; togli la chiave se non ce ne sono.
  - <un impegno>
relations:
  # Una voce per persona: character per un PNG, player per un personaggio giocante, name per chi non ha scheda.
  - character: <id del PNG>
    bond: <legame al singolare, in una o due parole senza articolo, come padre>
    feeling: <cosa prova per questa persona>
---

# [Nome con cui il narratore lo chiama]

[Nome completo e titolo, età, ruolo: una riga di presentazione.]

## Aspetto

[Corporatura, volto, capelli, occhi, abiti ed equipaggiamento.]

## Carattere

[Indole, valori, abitudini.]
