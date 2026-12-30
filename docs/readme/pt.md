# BASSWIESN 6.0.0 · 🇵🇹 Português

[🌐 Os 28 idiomas](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Controle os seus rádios Bose SoundTouch pelo telemóvel ou computador. O BASSWIESN funciona na rede doméstica. Mantenha o servidor ligado; pode fechar o navegador. O projeto é independente da Bose.

## Primeira instalação

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

Ligue o servidor e os rádios à mesma rede privada. Não exponha as portas à Internet. Para descarregar o pacote e criar a imagem precisa de Internet. Cole o bloco completo no Bash. O ficheiro é verificado antes da extração e o serviço experimental de atualização fica desativado.

**[Já está instalado?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Não inicie uma segunda instância. Pare o serviço, faça uma cópia de segurança de `.env` + `data/` e siga o guia de atualização.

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

## Configurar o primeiro rádio

1. Após o arranque, abra por exemplo `http://192.168.1.50:1328`. Substitua o IP do exemplo pelo do servidor, não pelo do rádio.
2. Inicie a pesquisa na configuração inicial. Confirme a divisão e o perfil exato. As alterações críticas exigem correspondência: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. As combinações desconhecidas ficam disponíveis apenas para leitura.
3. As alterações ao ecrã e ao logótipo de arranque são opcionais, mas vêm selecionadas nos modelos compatíveis. Desmarque ambas para manter o firmware atual. Isso não desfaz alterações anteriores.
4. Reveja a pré-visualização, confirme e aguarde o resultado de cada rádio. O envio de um comando não garante a sua execução.

## Ouvir música

**Easy:** escolha a divisão no comando, verifique o volume e inicie uma estação. Atribua estações aos seis botões de memória ou agrupe divisões com Multiroom. Volte a verificar os volumes.

**Standard → Multimédia/NAS:** ative a biblioteca [DLNA](../DLNA_GUIDE.md), ligue o servidor multimédia e adicione uma faixa às estações. Enquanto a biblioteca estiver ativa, pode ouvi-la a partir daí, mesmo em Easy. O ficheiro mantém-se no NAS.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) funciona em sessões de teste com duração limitada, sem recetor permanente. A instalação de atualizações pelo navegador também é experimental.

Falta um rádio? Verifique a rede e volte a pesquisar. Se não houver som, confirme o volume e a fonte. Selecione **?** para obter ajuda sobre a página atual.

[Novidades](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
