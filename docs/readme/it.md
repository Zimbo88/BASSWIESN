# BASSWIESN 6.0.0 · 🇮🇹 Italiano

[🌐 Tutte le 28 lingue](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Salva la tua stazione preferita sul tasto **1** della radio in cucina. Domattina a colazione ti basterà premere **1**, anche se hai lasciato il telefono in camera.

Con BASSWIESN il telefono, il tablet o il computer diventano un telecomando per le tue radio Bose SoundTouch. Basta il browser, senza installare un’app sul telefono. Il progetto è indipendente da Bose.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Esempio con tre stanze"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Telecomando sul telefono con sei stazioni memorizzate"></a>
</p>

## Cosa puoi fare

- **Easy:** scegli la stanza, regola il volume e ascolta una stazione. Decidi quale stazione assegnare a ciascuno dei sei tasti della radio.
- **Multiroom:** raggruppa le radio della cucina e del soggiorno per ascoltare lo stesso programma in entrambe le stanze. Ricontrolla il volume di ciascuna radio.
- **Display:** sui modelli compatibili puoi scegliere cosa visualizzare, per esempio l’ora o il titolo e l’artista, se la stazione li trasmette.
- **La tua musica:** in **Standard → Media/NAS** attiva la libreria [DLNA](../DLNA_GUIDE.md), collega il server multimediale di casa e aggiungi un brano alle stazioni. Finché la libreria è attiva puoi ascoltarlo da lì anche in Easy. Il file rimane sul disco di rete.

## Cosa ti serve a casa

Un Raspberry Pi o un computer con Linux collegato alla stessa rete privata delle radio. Lascialo acceso mentre ascolti. Puoi chiudere il browser. Serve Internet per l’installazione e per ascoltare le stazioni online. Non aprire porte verso Internet.

Puoi configurare alcune versioni di SoundTouch 20, 30 e Portable. Se BASSWIESN non riconosce la versione esatta, puoi leggere le informazioni della radio ma non modificarne le impostazioni.

**[Già installato?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Non avviare una seconda copia. Ferma BASSWIESN, salva una copia di sicurezza di `.env` + `data/` e segui la guida all’aggiornamento.

<details>
<summary>Prima installazione sul Raspberry Pi o sul computer</summary>

Lascia almeno 2 GiB di spazio libero. Requisiti: Linux (ARM64 / x86-64) · Docker Engine + Docker Compose v2 · Bash, curl, tar, sha256sum.

Incolla tutto il blocco nel terminale Bash di questo computer. I comandi verificano il file prima di estrarlo. Il servizio sperimentale di aggiornamento resta disattivato.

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

Versioni compatibili con le modifiche alla configurazione: SoundTouch 20/30 (SCM, SM2) o Portable (SCM) con firmware `27.0.6.46330.5043500`.

</details>

## Ascolta la prima stazione

1. Apri `http://192.168.1.50:1328` nel browser. Sostituisci l’indirizzo IP di esempio con quello del Pi o del computer, non della radio. Lascia la porta 1328.
2. Avvia la ricerca nella configurazione iniziale. Controlla la stanza e il modello.
3. Sulle radio compatibili le modifiche al display e al logo di avvio sono già selezionate. Per mantenere il firmware attuale di tutte le radio selezionate, scegli **Senza patch**. Le modifiche precedenti rimarranno in vigore.
4. Controlla il riepilogo, conferma e attendi l’esito per ogni radio. In **Easy**, apri il telecomando, controlla il volume e scegli una stazione.

**Non senti nulla?** Controlla la stanza, il volume e la sorgente. Verifica che l’audio non sia disattivato e prova un’altra stazione. Se manca una radio, controlla che sia sulla stessa rete del Pi o del computer e ripeti la ricerca. Il pulsante **?** spiega la schermata che stai guardando.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) si può provare in sessioni a tempo, senza ricevitore permanente. Anche l’installazione degli aggiornamenti dal browser è sperimentale.

[Novità](../../CHANGELOG.md) · [Guida alla configurazione](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
