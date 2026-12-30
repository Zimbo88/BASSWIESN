# BASSWIESN 6.0.0 · 🇹🇷 Türkçe

[🌐 28 dilin tümü](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Bose SoundTouch radyolarınızı telefonunuzdan veya bilgisayarınızdan yönetin. BASSWIESN ev ağınızda çalışır. Sunucuyu açık bırakın; tarayıcıyı kapatabilirsiniz. Bu proje Bose’dan bağımsızdır.

## Yeni kurulum

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

Sunucuyu ve radyoları aynı özel ağa bağlayın. Bağlantı noktalarını internete açmayın. Paketi indirmek ve Docker imajını oluşturmak için internet gerekir. Aşağıdaki bloğun tamamını Bash’e yapıştırın. Dosya açılmadan önce doğrulanır. Deneysel güncelleme hizmeti kapalı kalır.

**[Zaten kurulu mu?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** İkinci bir kopyayı çalıştırmayın. Hizmeti durdurun, `.env` + `data/` öğelerini yedekleyin ve güncelleme kılavuzunu izleyin.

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

## İlk radyonuzu ayarlayın

1. Başladıktan sonra örneğin `http://192.168.1.50:1328` adresini açın. Örnekteki IP yerine radyonun değil sunucunun adresini yazın.
2. Kurulum ekranından aramayı başlatın. Odayı ve cihaz profilini kontrol edin. Kritik değişiklikler için tam eşleşme gerekir: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Bilinmeyen birleşimlerde yalnızca okuma yapılabilir.
3. Ekran düzeni ve açılış logosu isteğe bağlıdır ancak uyumlu modellerde önceden seçilidir. Mevcut cihaz yazılımını korumak için iki seçimi de kaldırın. Bu işlem önceki değişiklikleri geri almaz.
4. Önizlemeyi inceleyin, onaylayın ve her radyonun sonucunu bekleyin. Komutun gönderilmesi değişikliğin uygulandığını göstermez.

## Müzik dinleyin

**Easy:** uzaktan kumandada odayı seçin, sesi kontrol edin ve bir istasyon açın. Altı hafıza tuşuna istasyon atayabilir veya Multiroom ile odaları gruplayabilirsiniz. Sonra ses düzeylerini tekrar kontrol edin.

**Standard → Medya/NAS:** [DLNA](../DLNA_GUIDE.md) kitaplığını etkinleştirin, medya sunucusunu bağlayın ve bir parçayı istasyonlara ekleyin. Kitaplık açıkken parçayı buradan Easy modunda da çalabilirsiniz. Dosya NAS’ta kalır.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) yalnızca süreli test oturumlarında çalışır; kalıcı bir alıcı oluşturmaz. Tarayıcıdan güncelleme kurulumu da deneyseldir.

Bir radyo eksik mi? Ağı kontrol edip tekrar arayın. Ses yoksa önce ses düzeyini ve kaynağı kontrol edin. Sayfayla ilgili yardım için **?** düğmesini seçin.

[Değişiklikler](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
