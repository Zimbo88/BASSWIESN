# BASSWIESN 6.0.0 · 🇫🇷 Français

[🌐 Les 28 langues](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Ce soir, enregistrez votre station préférée sur la touche **1** de la radio de la cuisine. Demain matin, une pression sur **1** suffira, même si votre téléphone est resté dans la chambre.

BASSWIESN est une télécommande pour vos radios Bose SoundTouch. Elle s’ouvre dans le navigateur de votre téléphone, tablette ou ordinateur, sans application à installer sur le téléphone. C’est un projet indépendant de Bose.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Aperçu de trois pièces données en exemple"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Télécommande sur téléphone avec six stations mémorisées"></a>
</p>

## Au quotidien

- **Easy** : choisissez une pièce, réglez le volume et écoutez une station. Vous décidez quelle station associer à chacune des six touches de la radio.
- **Multiroom** : pour continuer à écouter en passant de la cuisine au salon, regroupez les deux radios. Vérifiez le volume dans chaque pièce après le changement.
- **Affichage** : sur les modèles compatibles, choisissez les informations à afficher, comme l’heure ou le titre et l’artiste si la station les communique.
- **Votre musique** : en mode **Standard → Médias/NAS**, activez la bibliothèque [DLNA](../DLNA_GUIDE.md), connectez le serveur multimédia de la maison et ajoutez un morceau aux stations. Vous pourrez le lancer depuis Easy tant que la bibliothèque est active. Le fichier reste sur votre disque réseau.

## Avant de commencer

Il vous faut un Raspberry Pi ou un ordinateur sous Linux sur le même réseau privé que les radios. Laissez-le allumé pendant l’écoute. Vous pouvez fermer le navigateur. Il faut une connexion Internet pour l’installation et la radio en ligne. N’ouvrez aucun port sur Internet.

La configuration prend en charge certaines versions des SoundTouch 20, 30 et Portable. Si BASSWIESN ne reconnaît pas la version exacte, vous pouvez consulter les informations de la radio, mais pas la modifier.

**[Déjà installé ?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Ne lancez pas une seconde copie. Arrêtez BASSWIESN, sauvegardez `.env` + `data/` et suivez le guide de mise à jour.

<details>
<summary>Première installation sur le Raspberry Pi ou le PC</summary>

Prévoyez au moins 2 Gio d’espace libre. Outils nécessaires : Linux (ARM64 / x86-64) · Docker Engine + Docker Compose v2 · Bash, curl, tar, sha256sum.

Copiez tout le bloc dans un terminal Bash de cet ordinateur. Les commandes vérifient le téléchargement avant de le décompresser. Le service expérimental de mise à jour reste désactivé.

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

Versions compatibles avec les changements de configuration : SoundTouch 20/30 (SCM, SM2) ou Portable (SCM), avec le micrologiciel `27.0.6.46330.5043500`.

</details>

## Écouter votre première station

1. Ouvrez `http://192.168.1.50:1328` dans le navigateur. Remplacez l’adresse IP de l’exemple par celle du Pi ou du PC, pas celle de la radio. Gardez le port 1328.
2. Dans la configuration, lancez la recherche et vérifiez la pièce et le modèle.
3. Sur les radios compatibles, les modifications de l’affichage et du logo de démarrage sont présélectionnées. Pour garder le micrologiciel actuel de toutes les radios sélectionnées, choisissez **Sans correctif**. Les modifications déjà en place sont conservées.
4. Relisez le récapitulatif, confirmez et attendez le résultat pour chaque radio. Dans **Easy**, ouvrez la télécommande, vérifiez le volume et lancez une station.

**Pas de son ?** Vérifiez la pièce choisie, le volume, le mode muet et la source, puis essayez une autre station. Si la radio manque, vérifiez qu’elle est sur le même réseau que le Pi ou le PC et relancez la recherche. Le bouton **?** explique la page affichée.

**LAB** : [AirPlay 2](../airplay-timed-runtime.md) est un essai à durée limitée, pas un récepteur permanent. L’installation des mises à jour depuis le navigateur reste expérimentale.

[Nouveautés](../../CHANGELOG.md) · [Guide de configuration](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
