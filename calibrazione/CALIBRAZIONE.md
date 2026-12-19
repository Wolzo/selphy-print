# Calibrare la propria SELPHY

Senza bordi la stampante ingrandisce il file di circa il 7% e ne taglia qualche millimetro per
lato, non in modo simmetrico. I valori predefiniti del programma sono quelli misurati su una
CP1500 il 19/12/2026; su un'altra stampante possono differire di qualche decimo di millimetro.

1. Stampa `griglia_selphy.jpg` cosi' com'e', senza passarla dal programma, **senza bordi** e
   dalla stessa strada che usi per le foto (SD, chiavetta o Wi-Fi).
2. Stacca le linguette.
3. Su ogni lato le tacche sono a 1, 2, 3... mm dal bordo del file. Stima in mm dove cade il bordo
   visibile del foglio: se l'ultima tacca visibile per intero e' la 5 e la 4 e' tagliata, il bordo
   e' tra 4 e 5 (per esempio 4,5).
4. Calcola i valori:
   ```
   python calcola.py SINISTRA SU DESTRA GIU
   ```
   ed esempio: `python calcola.py 4.4 3.4 5.25 2.7`
5. Inserisci tagli e ingrandimenti in **Impostazioni**.

Per una misura piu' precisa: scansiona il foglio a 600 dpi con le linguette ancora attaccate e
ricava le posizioni delle tacche rispetto a perforazioni e bordi della carta (cosi' sono stati
misurati i valori predefiniti, con un errore di circa 0,2 mm).

`griglia.py` rigenera l'immagine della griglia.
