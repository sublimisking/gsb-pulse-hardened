# GSB Pulse Hardened

Türkçe | [English](README.en.md)

GSB Pulse Hardened, yurt Wi-Fi'sinin (`wifi.gsb.gov.tr`) giriş işini Windows'ta sizin yerinize yapar ve kalan kotanızı gösterir. Bağlantı düşerse yeniden bağlanır; başka bir cihazınız bağlıysa, varsayılan ayarda, onun bağlantısını kesmeden önce size sorar.

Gençlik ve Spor Bakanlığı'nın (GSB) resmi bir ürünü değildir ve bakanlıkla bir bağı yoktur. Yalnızca kendi hesabınız için kullanın.

![Sade görünüm: bağlı durumda kalan kota](docs/images/arayuz_sade_bagli.png)

![Gelişmiş görünüm: genel ve sosyal medya kotası, bağlantı bilgileri](docs/images/arayuz_gelismis_genel.png)

![İlk açılışta altı adımlık eğitici](docs/images/arayuz_egitici_1_hesap.png)

![Giriş sayfası yoğunken uygulamanın söylediği](docs/images/arayuz_sade_sorun_yogun.png)

Görüntülerdeki veriler örnek veridir.

## Özellikler

- Sade ve gelişmiş görünüm, altı adımlık eğitici
- Otomatik bağlanma. Arka planda başka cihazın bağlantısını hiç kesmez
- Kalan kota, sosyal medya kotası ve dönemin bitişi
- Birden çok hesap
- Belli bir süre sonra oturumu kapatma
- Yurdun zorunlu anketini tanıyıp size söyleme. Anketi siz tarayıcıda doldurursunuz, uygulama doldurmaz
- Yakındaki yurt modemlerini puanlayıp seçme
- DNS seçenekleri, tepki süresi ve hız ölçümü
- Cloudflare WARP'ı giriş sırasında duraklatma
- Sistem tepsisi, bildirimler, Windows ile birlikte açılma

## Kurulum

Windows 10 veya 11 (64 bit) ve [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/) gerekir. Güncel Windows'ta WebView2 genelde kuruludur.

Bu deponun [Releases](https://github.com/sublimisking/gsb-pulse-hardened/releases) sayfasından birini indirin:

- `GSB-Pulse-Hardened-Setup.exe`: kullanıcı hesabınıza kurulur, yönetici izni istemez.
- `GSB-Pulse-Hardened-Tasinabilir.exe`: kurulum yapmadan tek dosya olarak çalışır.

Dosyalar kod imzalı değil. Windows SmartScreen "Windows bilgisayarınızı korudu" diyebilir. Çalıştırmadan önce SHA-256 değerini yanındaki `.sha256` dosyasıyla karşılaştırın (PowerShell):

```powershell
Get-FileHash .\GSB-Pulse-Hardened-Setup.exe -Algorithm SHA256
```

Değer aynıysa "Ek bilgi" ve "Yine de çalıştır" ile devam edebilirsiniz. Bu karşılaştırma dosyanın bozulmadan indiğini gösterir. Dosyayı kimin ürettiğini kanıtlamaz. Emin olmak isterseniz kaynaktan kendiniz derleyin.

### Eski GSB Pulse'tan geçiş

Bu uygulama özgün GSB Pulse'tan ayrı kurulur; onu kaldırmaz, güncellemez ve ayarlarını değiştirmez. İlk açılışta `%APPDATA%\GSBPulse` klasörü varsa hesaplarınız, ayarlarınız ve kota geçmişiniz bir kez kopyalanır ve bu size söylenir. Eski klasör yalnızca okunur, silinmez. Eski uygulamada DNS'i değiştirdiyseniz bu uygulama onu geri almaz; eski uygulamadan ya da Windows ağ ayarlarından "Otomatik" yapın.

İki uygulamayı aynı anda çalıştırmayın. Özgün GSB Pulse açıkken bu uygulama uyarı gösterir ve kendiliğinden giriş yapmaz.

## Güvenlik tasarımı

- Giriş sayfasına yalnız sertifikası doğrulanmış HTTPS ile bağlanılır. Bunu kapatan bir ayar yoktur. Doğrulama olmazsa şifre gönderilmez.
- Kimlik numarası ve şifre Windows DPAPI ile, o kullanıcı hesabına bağlı olarak şifrelenir. Hesap sahibinin adı, hesap etiketi ve kota geçmişi `%APPDATA%\GSBPulseHardened` içinde düz metin durur.
- Arayüz yalnızca izin listesindeki işlevleri çağırabilir, parametre türleri denetlenir. Sayfada Content-Security-Policy vardır ve pencere başka adrese gidemez.
- Kayıt dosyasından kimlik numarası, şifre, hesap sahibinin adı, hesap etiketi, çerezler, MAC adresleri, IP adresleri (bilinen açık DNS sunucuları hariç) ve Windows kullanıcı adı silinir.
- Şifre denemesi sınırlıdır: giriş onaylanmazsa uygulama giderek daha uzun bekler. Daha önce hiç kabul edilmemiş bir şifreyle birkaç denemeden sonra otomatik bağlanma durur.
- Kullanım verisi toplanmaz, uygulama geliştiriciye bir şey göndermez.

Korumadığı şey: kendi Windows hesabınızla çalışan zararlı bir yazılım kayıtlı bilgilerinizi okuyabilir. Yurt Wi-Fi'si açık bir ağdır ve uygulama bu ağ için Windows'ta kendiliğinden bağlanan bir profil oluşturabilir.

### Bağlanılan adresler

| Adres | Ne zaman |
|---|---|
| `wifi.gsb.gov.tr` (HTTPS) | Giriş, çıkış, kota |
| `clients3.google.com`, `connectivitycheck.gstatic.com`, `www.msftconnecttest.com` (HTTP) | Arka planda, internet var mı denetimi |
| `api.github.com` (HTTPS) | Yalnız "Güncellemeye bak" düğmesine basınca, tek istek. Hiçbir şey indirilmez |
| `speed.cloudflare.com` | Yalnız hız ölçümünü siz başlatınca (en çok 10 MB) |
| `1.1.1.1`, `8.8.8.8`, `store.steampowered.com`, `wifi.gsb.gov.tr` (443) | Yalnız tepki süresi testinde |
| Listedeki açık DNS sunucuları (53) | Yalnız DNS karşılaştırmasında |

"Giriş sayfasını aç", "Anketi tarayıcıda aç", "GitHub'da bildir" ve "İndirme sayfasını aç" düğmeleri varsayılan tarayıcınızda sabit bir adres açar. Bildirim sayfasına yalnızca uygulama ve Windows sürümü yazılı gelir; göndermeden önce hepsini görürsünüz.

İlk açılışta, hiç hesap yoksa, uygulama Masaüstü, İndirilenler ve Belgeler altında eski sürümlerin `config.ini` dosyasını arar. Bulduğunu siz onaylamadan içeri almaz.

## Mimari

`pulse/` çekirdek (portal istemcisi, oturum motoru, kasa, Windows işlemleri), `host/` pencere ve sistem tepsisi, `ui/` arayüz (HTML, CSS, JavaScript), `packaging/` derleme. Ayrıntı: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Portal protokolü: [docs/PORTAL.md](docs/PORTAL.md). (İkisi de İngilizce.)

## Testler

Python 3.13 ve [uv](https://docs.astral.sh/uv/) gerekir.

```powershell
uv sync --locked
uv run python -m pytest
```

Testler gerçek portala bağlanmaz, `tests/fakeportal` içindeki sahte portalı kullanır. Bir koruma katmanı testlerin Wi-Fi, DNS, kayıt defteri, gerçek veri klasörü ve dış ağa dokunmasını engeller. `tests/host` gerçek bir WebView2 penceresi açtığı için CI'da çalıştırılmaz.

## Derleme

Ek olarak [Inno Setup 6](https://jrsoftware.org/isinfo.php) gerekir.

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

Kurulum dosyası, taşınabilir EXE ve SHA-256 dosyaları `dist\` içine yazılır.

## Bilinen sınırlar

- Yalnız sahte portala karşı denendi. Gerçek bir yurtta, gerçek hesapla henüz denenmedi. Canlı portalın sertifika zinciri de denetlenmedi.
- Zorunlu anket sayfasını tanıma gerçek bir anketle denenmedi; sayfanın gerçek yapısı bilinmiyor. Tanınmazsa uygulama genel bir giriş hatası gösterir.
- Yalnız Windows. Arayüz Türkçe.
- Dosyalar kod imzalı değil.
- DNS değiştirmek Windows'ta yönetici onayı ister.

Ölçülen değerler (tek bilgisayar, kaynaktan çalıştırma, yurt ağı değil, hesapsız):

| Ölçüm | Ortanca (en düşük - en yüksek) |
|---|---|
| Açılıştan pencereye, 3 koşu | 2,96 sn (2,38 - 4,17) |
| Boşta CPU, WebView2 dahil, 2 koşu | dakikada 0,98 CPU-saniye (0,91 - 1,06) |
| Özel bellek, 2 koşu | 286 MB (282 - 289) |
| Sahte portala giriş, 2x10 | 23 ms (20 - 27), 3 istek |

Koşu sayısı az. Paketlenmiş EXE'nin açılış süresi ölçülmedi.

## Köken

Bu proje [UruxUs/gsb-pulse](https://github.com/UruxUs/gsb-pulse) üzerine kuruludur (MIT, commit `2c9344b`). Fikir ve ilk uygulama UruxUs'a aittir. Git geçmişi korunmuştur.

Bu sürümde değişenler: çekirdek baştan yazıldı, arayüz sadeleştirildi ve eğitici eklendi, sahte portallı bir test takımı ve kurulum paketi eklendi, Android ve Linux kodu çıkarıldı. O platformlar için özgün projeye bakın. Sürüm notları: [CHANGELOG.md](CHANGELOG.md).

## Güvenlik bildirimi ve lisans

Güvenlik açığı bildirmek için [SECURITY.md](SECURITY.md). Lisans [MIT](LICENSE). Paketlerdeki üçüncü taraf bileşenler: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
