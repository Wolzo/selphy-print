# SELPHY Print

Programma per Windows che prepara le foto per la stampante **Canon SELPHY CP1500**
(cartolina 100x148 mm): ritaglio nell'area che resta visibile dopo lo strappo delle linguette,
bordo bianco con angoli arrotondati opzionali, correzione colore con un profilo ICC misurato,
anteprima di come uscira' la stampa (soft proof) ed export in JPEG adatti alla stampante.

Pensato per chi sviluppa le foto (per esempio in darktable) e stampa da chiavetta o scheda SD.

## Funzioni
- Miniature della cartella, selezione per l'export, modifiche su una o piu' foto insieme.
- Ritaglio spostabile e ridimensionabile, sempre nel formato dell'area stampabile.
- Senza bordo (con sbordo di sicurezza sulle linguette) o con bordo bianco uguale sui quattro lati.
- Correzione colore con il profilo ICC della CP1500 e anteprima simulata della stampa, con zoom.
- Ritocchi per la stampa: luminosita', contrasto, ombre, saturazione, temperatura;
  pulsante "Prima" per il confronto.
- Avvisi di risoluzione bassa, Annulla/Ripeti, export con un clic nell'ultima cartella usata,
  espulsione sicura della chiavetta.
- File esportati compatibili con la stampante: niente "?" nell'elenco della SELPHY.

## Installazione
**Eseguibile**: scarica `SELPHY-Print-windows.zip` dalla pagina *Releases*, estrailo e avvia
`SELPHY Print.exe`.

**Da sorgente** (Python 3.10 o piu' recente): doppio clic su `avvia.bat`, che crea un ambiente in
`.venv` e installa le dipendenze. Per creare l'eseguibile in locale: `crea_exe.bat`.

### Profilo ICC
Il profilo colore non e' incluso. E' quello misurato da Farbenwerk e distribuito gratuitamente:
[articolo e download](https://www.farbenwerk.com/en/blogs/news/canon-selphy-cp1500-icc-profile)
(`ICC-Profile165-CP1500c.icc`). Il programma lo cerca in `%LOCALAPPDATA%\darktable\color\out`;
altrimenti si imposta in **Impostazioni**.

## Uso
1. **Apri** la cartella con le foto (JPEG, TIFF o PNG, con profilo colore incorporato).
2. Clic sulle miniature (anche Ctrl/Maiusc+clic, Ctrl+A) per scegliere le foto da modificare:
   i comandi a destra valgono per tutte quelle evidenziate.
3. **Ritaglio**: il riquadro giallo e' cio' che resta sulla stampa finita. Trascinalo, ridimensionalo
   dagli angoli o con la rotellina; dopo un clic sull'anteprima, frecce per spostarlo di poco
   (Maiusc: di piu') e + / - per la dimensione.
4. **Anteprima stampa**: il foglio come verra' stampato, con colori simulati; il tratteggio e'
   l'area visibile dopo lo strappo. Rotellina per lo zoom, doppio clic per 1:1.
5. **Ritocchi per la stampa** e pulsante **Prima** (o tasto `\`) per vedere la foto senza ritocchi.
6. La casella verde sulla miniatura (o Spazio) seleziona la foto per l'export;
   **Seleziona tutte** le seleziona o deseleziona tutte.
7. **Esporta**: la prima volta chiede la cartella, poi esporta li' con un clic; la freccia elenca
   le ultime destinazioni. **Espelli** rimuove la chiavetta in sicurezza.

Le scelte per ogni foto vengono salvate in `selphy.json` nella cartella delle foto.

## Sulla stampante
- Stampa sempre in modalita' **senza bordi**, anche le foto con il bordo bianco: il bordo e' gia'
  nel file.
- Disattiva **Ottimiz. Imm.**: correggerebbe i colori una seconda volta. Si riattiva a ogni
  spegnimento.

## File esportati
1748x1181 px a 300 dpi, JPEG baseline qualita' 98 senza sottocampionamento del colore, senza
profilo incorporato (la SELPHY tratta tutto come sRGB e la correzione e' gia' applicata), con
miniatura EXIF 160x120. Le foto verticali sono ruotate di 90 gradi.
Nome `NOME.JPG`, oppure `NOME_b5.JPG` con bordo da 5 mm.

## Calibrazione
I valori predefiniti (tagli 52/40/62/32 px, ingrandimento 1,0711 x 1,0670, sbordo 1 mm) sono
stati misurati su una CP1500. Per misurare la propria stampante: [calibrazione/CALIBRAZIONE.md](calibrazione/CALIBRAZIONE.md).

## Sviluppo
```
pip install -r requirements-dev.txt
set SELPHY_ICC=C:\percorso\ICC-Profile165-CP1500c.icc
python -m pytest tests
```
Senza `SELPHY_ICC` i test che usano il profilo vengono saltati. Un tag `v*` su GitHub crea
l'eseguibile per Windows e lo allega alla release.

## Crediti
- Profilo ICC della CP1500: [Farbenwerk](https://www.farbenwerk.com) (non incluso, da scaricare).
- Gestione del colore: LittleCMS tramite Pillow. Interfaccia: Qt (PySide6).

Licenza MIT. Canon e SELPHY sono marchi di Canon Inc.; questo progetto non e' affiliato a Canon.
