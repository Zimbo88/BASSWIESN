# BASSWIESN 6.0.0 · 🇫🇷 Français

[🌐 Les 28 langues](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Pilotez vos radios Bose SoundTouch depuis un téléphone ou un ordinateur. BASSWIESN fonctionne sur votre réseau domestique. Laissez le serveur allumé, mais vous pouvez fermer le navigateur. Ce projet est indépendant de Bose.

## Première installation

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

Reliez le serveur et les radios au même réseau privé. N’ouvrez aucun port sur Internet. Le téléchargement et la création de l’image nécessitent Internet. Collez le bloc complet dans Bash. Il vérifie le fichier avant de l’extraire et laisse le service expérimental de mise à jour désactivé.

**[Déjà installé ?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Ne lancez pas de deuxième instance. Arrêtez le service, sauvegardez `.env` + `data/` et suivez le guide de mise à jour.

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

## Configurer la première radio

1. Après le démarrage, ouvrez par exemple `http://192.168.1.50:1328`. Remplacez l’adresse IP de l’exemple par celle du serveur, pas celle de la radio.
2. Dans la configuration, lancez la recherche. Vérifiez la pièce et le profil exact. Les modifications sensibles exigent une correspondance : SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Les autres combinaisons restent en lecture seule.
3. L’affichage et le logo de démarrage sont facultatifs mais présélectionnés sur les modèles compatibles. Décochez les deux pour conserver le micrologiciel actuel. Les modifications existantes ne seront pas annulées.
4. Vérifiez l’aperçu, confirmez et attendez le résultat de chaque radio. L’envoi d’une commande ne garantit pas son exécution.

## Écouter de la musique

**Easy :** choisissez une pièce dans la télécommande, vérifiez le volume et lancez une station. Affectez des stations aux six touches de présélection ou regroupez les pièces avec Multiroom. Revérifiez ensuite les volumes.

**Standard → Médias/NAS :** activez la bibliothèque [DLNA](../DLNA_GUIDE.md), connectez le serveur multimédia et ajoutez un morceau aux stations. Tant que la bibliothèque est active, vous pouvez le lire depuis les stations, même en mode Easy. Le fichier reste sur le NAS.

**LAB :** [AirPlay 2](../airplay-timed-runtime.md) fonctionne en sessions d’essai limitées dans le temps, sans récepteur permanent. L’installation de mises à jour depuis le navigateur est également expérimentale.

Radio introuvable ? Vérifiez le réseau et relancez la recherche. Si vous n’entendez rien, contrôlez le volume et la source. Le bouton **?** explique la page affichée.

[Nouveautés](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
