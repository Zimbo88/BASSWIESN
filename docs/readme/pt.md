# BASSWIESN 6.0.0 · 🇵🇹 Português

[🌐 Os 28 idiomas](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Guarde a sua estação favorita no botão **1** do rádio da cozinha. Amanhã, ao pequeno-almoço, basta carregar nesse botão. Pode até deixar o telemóvel no quarto.

Com o BASSWIESN, o telemóvel, o tablet ou o computador servem de comando para os seus rádios Bose SoundTouch. Só precisa do navegador, sem instalar uma aplicação no telemóvel. O projeto é independente da Bose.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Exemplo com três divisões"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Comando no telemóvel com seis estações guardadas"></a>
</p>

## O que pode fazer

- **Easy:** escolha a divisão, regule o volume e ouça uma estação. Decida que estação quer guardar em cada um dos seis botões do rádio.
- **Multiroom:** agrupe os rádios da cozinha e da sala para ouvir o mesmo programa nas duas divisões. Confirme depois o volume de cada rádio.
- **Ecrã:** nos modelos compatíveis, escolha o que quer ver, por exemplo, a hora ou o título e o intérprete, se a estação enviar esses dados.
- **A sua música:** em **Standard → Multimédia/NAS**, ative a biblioteca [DLNA](../DLNA_GUIDE.md), ligue o servidor multimédia de casa e adicione uma faixa às estações. Pode ouvi-la a partir daí, mesmo em Easy, enquanto a biblioteca estiver ativa. O ficheiro fica no disco de rede.

## De que precisa em casa?

Um Raspberry Pi ou um computador com Linux ligado à mesma rede privada que os rádios. Mantenha-o ligado enquanto ouve música. Pode fechar o navegador. Precisa de Internet para a instalação e para ouvir estações online. Não abra portas para a Internet.

Pode configurar determinadas versões dos SoundTouch 20, 30 e Portable. Se o BASSWIESN não reconhecer a versão exata, pode consultar os dados do rádio, mas não alterar as definições.

**[Já está instalado?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Não inicie uma segunda cópia. Pare o BASSWIESN, faça uma cópia de segurança de `.env` + `data/` e siga o guia de atualização.

<details>
<summary>Primeira instalação no Raspberry Pi ou no computador</summary>

Reserve pelo menos 2 GiB de espaço livre. Requisitos: Linux (ARM64 / x86-64) · Docker Engine + Docker Compose v2 · Bash, curl, tar, sha256sum.

Cole todo o bloco no terminal Bash desse computador. Os comandos verificam o ficheiro antes de o extrair. O serviço experimental de atualização fica desativado.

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

Versões compatíveis com alterações à configuração: SoundTouch 20/30 (SCM, SM2) ou Portable (SCM) com firmware `27.0.6.46330.5043500`.

</details>

## Ouvir a primeira estação

1. Abra `http://192.168.1.50:1328` no navegador. Substitua o IP do exemplo pelo do Pi ou do computador, não pelo do rádio. Mantenha a porta 1328.
2. Inicie a pesquisa na configuração inicial. Confirme a divisão e o modelo.
3. Nos rádios compatíveis, as alterações ao ecrã e ao logótipo de arranque já vêm selecionadas. Para manter o firmware atual de todos os rádios selecionados, escolha **Sem alterações**. As alterações anteriores mantêm-se.
4. Reveja o resumo, confirme e aguarde o resultado de cada rádio. Em **Easy**, abra o comando, verifique o volume e escolha uma estação.

**Não há som?** Verifique a divisão, o volume e a fonte de áudio. Confirme que o som não está desligado e experimente outra estação. Se faltar algum rádio, confirme que está na mesma rede do Pi ou do computador e repita a pesquisa. O botão **?** explica a página atual.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) só funciona em sessões de teste por tempo limitado, sem recetor permanente. A instalação de atualizações pelo navegador também é experimental.

[Novidades](../../CHANGELOG.md) · [Guia de configuração](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
