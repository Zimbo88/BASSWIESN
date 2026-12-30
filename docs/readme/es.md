# BASSWIESN 6.0.0 · 🇪🇸 Español

[🌐 Los 28 idiomas](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Controla tus radios Bose SoundTouch desde el móvil o el ordenador. BASSWIESN funciona en la red de casa. Deja el servidor encendido; puedes cerrar el navegador. Es un proyecto independiente de Bose.

## Primera instalación

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

Conecta el servidor y las radios a la misma red privada. No abras puertos a Internet. Para descargar el paquete y crear la imagen necesitas Internet. Pega el bloque entero en Bash. Se verifica el archivo antes de extraerlo y el servicio experimental de actualizaciones queda desactivado.

**[¿Ya lo tienes instalado?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** No inicies una segunda instancia. Detén el servicio, guarda una copia de `.env` + `data/` y sigue la guía de actualización.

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

## Configura la primera radio

1. Al terminar, abre por ejemplo `http://192.168.1.50:1328`. Sustituye la IP de ejemplo por la del servidor, no la de la radio.
2. En la configuración inicial, inicia la búsqueda. Comprueba la habitación y el perfil exacto. Los cambios críticos requieren coincidencia: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Las combinaciones desconocidas son de solo lectura.
3. La pantalla y el logotipo de arranque son opcionales, pero vienen seleccionados en los modelos compatibles. Desmarca ambos para conservar el firmware actual. Esto no revierte cambios anteriores.
4. Revisa la vista previa, confirma y espera el resultado de cada radio. Enviar una orden no demuestra que se haya aplicado.

## Escucha música

**Easy:** elige una habitación en el mando, comprueba el volumen y reproduce una emisora. Asigna emisoras a los seis botones de presintonía o agrupa habitaciones con Multiroom. Vuelve a comprobar los volúmenes.

**Standard → Medios/NAS:** activa la biblioteca [DLNA](../DLNA_GUIDE.md), conecta el servidor multimedia y añade una canción a Emisoras. Mientras la biblioteca esté activa podrás reproducirla desde allí, incluso en Easy. El archivo sigue en el NAS.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) funciona en sesiones de prueba de duración limitada, sin receptor permanente. La instalación de actualizaciones desde el navegador también es experimental.

¿Falta una radio? Comprueba la red y repite la búsqueda. Si no se oye nada, revisa el volumen y la fuente. Pulsa **?** para consultar la ayuda de la pantalla actual.

[Novedades](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
