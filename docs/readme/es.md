# BASSWIESN 6.0.0 · 🇪🇸 Español

[🌐 Los 28 idiomas](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Guarda tu emisora favorita en el botón **1** de la radio de la cocina. Mañana, a la hora del desayuno, bastará con pulsarlo. Ni siquiera tendrás que sacar el móvil.

BASSWIESN te permite manejar tus radios Bose SoundTouch desde el navegador del móvil, la tableta o el ordenador. No necesitas instalar una aplicación en el móvil. Es un proyecto independiente de Bose.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Ejemplo con tres habitaciones"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Mando en el móvil con seis emisoras guardadas"></a>
</p>

## ¿Qué puedes hacer?

- **Easy:** elige la habitación, ajusta el volumen y escucha una emisora. Decide qué sonará al pulsar cada uno de los seis botones de la radio.
- **Multiroom:** agrupa la cocina y el salón para escuchar lo mismo en ambos. Comprueba después el volumen de cada radio.
- **Pantalla:** en los modelos compatibles puedes elegir qué mostrar, por ejemplo, la hora o el título y el artista si la emisora envía esos datos.
- **Tu música:** en **Standard → Medios/NAS**, activa la biblioteca [DLNA](../DLNA_GUIDE.md), conecta tu servidor multimedia y añade una canción a Emisoras. Podrás reproducirla desde allí en Easy mientras la biblioteca esté activa. El archivo se queda en tu disco de red.

## ¿Qué necesitas en casa?

Un Raspberry Pi o un ordenador con Linux en la misma red privada que las radios. Déjalo encendido mientras escuchas música. Puedes cerrar el navegador. Necesitas Internet para la instalación y las emisoras en línea. No abras puertos a Internet.

La configuración admite determinadas versiones de SoundTouch 20, 30 y Portable. Si BASSWIESN no reconoce la versión exacta, solo podrás consultar los datos de la radio, no modificarla.

**[¿Ya lo tienes instalado?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** No pongas en marcha una segunda copia. Detén BASSWIESN, haz una copia de seguridad de `.env` + `data/` y sigue la guía de actualización.

<details>
<summary>Primera instalación en el Raspberry Pi o el ordenador</summary>

Deja al menos 2 GiB de espacio libre. Requisitos: Linux (ARM64 / x86-64) · Docker Engine + Docker Compose v2 · Bash, curl, tar, sha256sum.

Copia el bloque entero en un terminal Bash de ese equipo. Los comandos comprueban el archivo antes de descomprimirlo. El servicio experimental de actualizaciones queda desactivado.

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

Versiones compatibles con los cambios de configuración: SoundTouch 20/30 (SCM, SM2) o Portable (SCM) con firmware `27.0.6.46330.5043500`.

</details>

## Escucha tu primera emisora

1. Abre `http://192.168.1.50:1328` en el navegador. Sustituye la IP de ejemplo por la del Pi o el ordenador, no la de la radio. Conserva el puerto 1328.
2. En la configuración inicial, inicia la búsqueda y comprueba la habitación y el modelo.
3. En los modelos compatibles, los cambios de pantalla y del logotipo de arranque vienen marcados. Para conservar el firmware actual de todas las radios seleccionadas, elige **Sin parches**. Se mantienen los cambios anteriores.
4. Revisa el resumen, confirma y espera el resultado de cada radio. En **Easy**, abre el mando, comprueba el volumen y elige una emisora.

**¿No se oye nada?** Comprueba la habitación, el volumen, el modo silencio y la fuente. Prueba otra emisora. Si no aparece la radio, comprueba que esté en la misma red que el Pi o el ordenador y repite la búsqueda. Pulsa **?** para ver la ayuda de esa pantalla.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) solo se puede probar en sesiones de duración limitada. No crea un receptor permanente. La instalación de actualizaciones desde el navegador también es experimental.

[Novedades](../../CHANGELOG.md) · [Guía de configuración](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
