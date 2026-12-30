# BASSWIESN 6.0.0 · 🇮🇹 Italiano

[🌐 Tutte le 28 lingue](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Controlla le radio Bose SoundTouch dal telefono o dal computer. BASSWIESN funziona sulla rete di casa. Lascia acceso il server; puoi chiudere il browser. Il progetto è indipendente da Bose.

## Prima installazione

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

Collega server e radio alla stessa rete privata. Non esporre le porte a Internet. Per scaricare il pacchetto e creare l’immagine serve Internet. Incolla l’intero blocco in Bash. Il file viene verificato prima dell’estrazione e il servizio sperimentale di aggiornamento rimane disattivato.

**[Già installato?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Non avviare una seconda istanza. Arresta il servizio, salva una copia di `.env` + `data/` e segui la guida all’aggiornamento.

```bash
(
set -eu
release=https://github.com/Zimbo88/BASSWIESN/releases/download/v6.0.0
archive=basswiesn-docker-release-6.0.0.tar.gz
mkdir "$HOME/basswiesn-6.0.0"
cd "$HOME/basswiesn-6.0.0"
curl -fL --retry 3 -o "$archive" "$release/$archive"
curl -fL --retry 3 -o SHA256SUMS "$release/SHA256SUMS"
sha256sum -c SHA256SUMS
tar -xzf "$archive"
cd basswiesn-release
./install.sh --no-updater
)
```

## Configura la prima radio

1. Al termine apri ad esempio `http://192.168.1.50:1328`. Sostituisci l’IP di esempio con quello del server, non della radio.
2. Avvia la ricerca nella configurazione iniziale. Controlla la stanza e il profilo esatto. Le modifiche critiche richiedono una corrispondenza: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Le altre combinazioni restano in sola lettura.
3. Le modifiche al display e al logo di avvio sono facoltative, ma preselezionate sui modelli compatibili. Deselezionale entrambe per mantenere il firmware attuale. Le modifiche precedenti rimangono.
4. Controlla l’anteprima, conferma e attendi l’esito di ogni radio. L’invio di un comando non ne conferma l’esecuzione.

## Ascolta la musica

**Easy:** seleziona la stanza sul telecomando, controlla il volume e avvia una stazione. Assegna le stazioni ai sei tasti di preselezione o raggruppa le stanze con Multiroom. Ricontrolla i volumi.

**Standard → Media/NAS:** attiva la libreria [DLNA](../DLNA_GUIDE.md), collega il server multimediale e aggiungi un brano alle stazioni. Finché la libreria è attiva puoi riprodurlo da lì anche in Easy. Il file rimane sul NAS.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) offre sessioni di prova a tempo e non crea un ricevitore permanente. Anche l’installazione degli aggiornamenti dal browser è sperimentale.

Manca una radio? Controlla la rete e ripeti la ricerca. Se non senti nulla, verifica volume e sorgente. Il pulsante **?** spiega la schermata corrente.

[Novità](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
