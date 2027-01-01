# BASSWIESN 6.0.0 · 🇹🇷 Türkçe

[🌐 28 dilin tümü](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

**Yarın sabah radyonuzdaki 1 tuşuna basıp en sevdiğiniz istasyonu dinleyin.** BASSWIESN ile bugün o istasyonu Bose SoundTouch üzerindeki altı tuştan birine kaydedebilirsiniz. Telefonunuzun tarayıcısı yeterli, ayrıca bir uygulama kurmanıza gerek yok.

BASSWIESN, Bose'dan bağımsız bir projedir. Evinizdeki bir Raspberry Pi veya Linux yüklü bir bilgisayarda çalışır. Müzik dinlerken bilgisayar açık kalmalı, ancak tarayıcıyı kapatabilirsiniz.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Üç oda gösteren örnek ekran"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Telefonda altı kayıtlı istasyonu gösteren kumanda"></a>
</p>

## Neler yapabilirsiniz?

- **Easy:** Telefonunuzdan odayı seçin, istasyonu değiştirin ve ses düzeyini ayarlayın.
- **Multiroom:** Mutfakta ve salonda aynı programı dinleyin. Odaları grupladıktan sonra her birinin ses düzeyini kontrol edin.
- **Ekran:** Uyumlu modellerde şarkı adı, sanatçı veya saat gibi hangi bilgilerin görüneceğini seçin.
- **Kendi müziğiniz:** Şarkılarınız bir ağ diskinde (NAS) mi? **Standard → Medya/NAS** bölümünde [DLNA](../DLNA_GUIDE.md) kitaplığını açın, medya sunucusunu bağlayın ve istediğiniz parçayı istasyon listesine ekleyin. Kitaplık açıkken parçayı Easy modunda da çalabilirsiniz. Dosya diskte kalır.

## İlk kurulum

Telefonu, radyoyu ve bilgisayarı aynı ev ağına bağlayın. Kurulum ve internet radyosu için internet bağlantısı gerekir.

**[Zaten kurulu mu?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** İkinci bir kopyayı çalıştırmayın. Hizmeti durdurun, `.env` + `data/` öğelerini yedekleyin ve güncelleme kılavuzunu izleyin.

<details>
<summary>Raspberry Pi veya bilgisayara kurulum: gereksinimler ve komutlar</summary>

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · en az 2 GiB boş disk alanı · Bash, curl, tar, sha256sum

Sunucuyu ve radyoları aynı özel ağa bağlayın. Bağlantı noktalarını internete açmayın. Paketi indirmek ve Docker imajını oluşturmak için internet gerekir. Aşağıdaki bloğun tamamını Bash’e yapıştırın. Dosya açılmadan önce doğrulanır. Deneysel güncelleme hizmeti kapalı kalır.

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

</details>

<details>
<summary>Radyomun ayarlarını değiştirebilir miyim?</summary>

Temel ayarları değiştirmek için model ve yazılım sürümü tam olarak eşleşmelidir: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Tanınmayan bir model ve sürüm birleşiminde yalnızca bilgileri görüntüleyebilirsiniz.

</details>

## İlk istasyonunuzu dinleyin

1. Tarayıcıda BASSWIESN'in çalıştığı bilgisayarın adresini açın. Örnek: `http://192.168.1.50:1328`. Örnekteki IP adresi yerine radyonun değil, bilgisayarın IP adresini yazın.
2. Kurulum ekranından aramayı başlatın. Doğru odadaki radyoyu seçtiğinizden emin olun.
3. Uyumlu modellerde ekran ve açılış logosu değişiklikleri önceden seçilidir. Seçtiğiniz tüm radyoların mevcut yazılımını önceki değişikliklerle birlikte korumak için **Yamasız** seçeneğini kullanın.
4. Yapılacak değişiklikleri gözden geçirip onaylayın. Radyo yeniden başlayınca her cihaz için doğrulama sonucuna bakın.
5. **Easy** modunda ses düzeyini kontrol edin ve bir istasyon açın. Beğendiyseniz boş bir tuşa kaydedin.

**Ses gelmiyor mu?** Doğru odayı seçtiğinizi ve sesin kapalı olmadığını kontrol edin. Başka bir istasyon deneyin. Radyo listede yoksa ağ bağlantısını kontrol edip yeniden arayın. Bulunduğunuz sayfayla ilgili yardım için **?** simgesine dokunun.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) yalnızca süreli denemeler içindir. Kalıcı bir alıcı oluşturmaz. Tarayıcı üzerinden güncelleme kurulumu da deneme aşamasındadır.

[Değişiklikler](../../CHANGELOG.md) · [Kurulum kılavuzu](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
