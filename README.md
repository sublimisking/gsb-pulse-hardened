# GSB Pulse Hardened

Türkçe | [English](README.en.md)

GSB Pulse Hardened, yurt Wi-Fi'sinin (`wifi.gsb.gov.tr`) giriş işini Windows'ta sizin yerinize yapar ve kalan kotanızı gösterir. Bağlantı düşerse yeniden bağlanır; başka bir cihazınız bağlıysa, varsayılan ayarda, onun bağlantısını kesmeden önce size sorar.

Gençlik ve Spor Bakanlığı'nın (GSB) resmi bir ürünü değildir ve bakanlıkla bir bağı yoktur. Yalnızca kendi hesabınız için kullanın.

![Sade görünüm: bağlı durumda kalan kota](docs/images/arayuz_sade_bagli.png)

![Gelişmiş görünüm: genel ve sosyal medya kotası, bağlantı bilgileri](docs/images/arayuz_gelismis_genel.png)

![İlk açılışta altı adımlık eğitici](docs/images/arayuz_egitici_1_hesap.png)

![Giriş sayfası yoğunken uygulamanın söylediği](docs/images/arayuz_sade_sorun_yogun.png)

Görüntülerdeki veriler örnek veridir.

Projenin arkasındaki kararlar aşağıda: [bu sürüm neden var](#bu-sürüm-neden-var), [neler eksik](#eksikler-ve-sıradaki-işler).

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
| `api.github.com` (HTTPS) | Yalnız "Güncellemeye bak" ve "Güncelle" düğmelerine basınca |
| `github.com` sürüm dosyaları (HTTPS) | Yalnız "Güncelle"ye basınca. Kurulum dosyası, sürüm imzası tutmuyorsa çalıştırılmaz. İmza anahtarı GitHub'da değil, bende |
| `speed.cloudflare.com` | Yalnız hız ölçümünü siz başlatınca (en çok 10 MB) |
| `1.1.1.1`, `8.8.8.8`, `store.steampowered.com`, `wifi.gsb.gov.tr` (443) | Yalnız tepki süresi testinde |
| Listedeki açık DNS sunucuları (53) | Yalnız DNS karşılaştırmasında |

"Giriş sayfasını aç", "Anketi tarayıcıda aç", "GitHub'da bildir" ve "İndirme sayfasını aç" düğmeleri varsayılan tarayıcınızda sabit bir adres açar. Bildirim sayfasına yalnızca uygulama ve Windows sürümü yazılı gelir; göndermeden önce hepsini görürsünüz.

İlk açılışta, hiç hesap yoksa, uygulama Masaüstü, İndirilenler ve Belgeler altında eski sürümlerin `config.ini` dosyasını arar. Bulduğunu siz onaylamadan içeri almaz.

## Bu sürüm neden var

Yurt Wi-Fi'si sık sık yeniden giriş ister. Giriş sayfası yoğunken yanıt vermez ve hesabınız başka bir cihazda açıksa sizi içeri almaz. [UruxUs/gsb-pulse](https://github.com/UruxUs/gsb-pulse) bu işi zaten yapıyordu. Ben aynı işi yalnız Windows'ta yapan, şifre ve bağlantı konusunda daha sıkı davranan bir sürüm istedim.

Başta var olan kodu sadeleştirecektim. Oturum hatalarının çoğu koda dağılmış durum bayraklarından çıkıyordu, bu yüzden çekirdeği baştan yazdırmaya karar verdim. Otomatik bağlanmanın bütün kararları artık tek dosyada (`pulse/intent.py`). Sayfa çözümleme ve modem puanlama iyi çalışıyordu, onları korudum.

### Şifre kaç kez gönderilir?

En çok burada yön değiştirdim. Yayınlamadığım bir ara sürüm yalnız sonucu gelen denemeleri sayıyordu. Yoğun portalda sonuç sayfası hata verince sayaç ilerlemedi ve sahte portala 3 saatte 601 kez yanlış şifre gitti.

Şimdi her gönderim sayılıyor. Hiç kabul edilmemiş bir şifre kendiliğinden en çok 6 kez, araya anket girerse en çok 9 kez gönderilir. Daha önce kabul edilmiş şifrede ise sorun büyük olasılıkla yoğunluktur. Orada tamamen durmak sizi internetsiz bırakırdı, onun için uygulama durmak yerine giderek daha uzun bekler.

Sertifika denetimini kapatan bir ayar koymadım. Portalın sertifikası bozulursa uygulama sizi bağlayamaz, bunu bilerek kabul ettim.

### Windows tarafında neler değişti?

- Wi-Fi durumu önce Windows komutlarının yazısından okunuyordu. O yazı Windows'un diline göre değiştiği için durumu artık doğrudan Windows'un kendi arayüzünden alıyorum.
- "Yönetici olarak aç" düğmesini kaldırdım. Yalnız DNS için gereken yetkiyi bütün uygulamaya veriyordu, şimdi yalnız DNS değişikliği izin istiyor.
- İlk sürümler özgün uygulamanın üstüne kuruluyordu ve ikisi yan yana duramıyordu. 3.2.0'dan beri uygulamanın kendi adı ve klasörü var, eski veriler bir kez kopyalanıyor.
- Kurulum yapmadan da çalışsın diye 3.1.1'de taşınabilir tek dosyayı ekledim.

## Yapay zekâyla nasıl çalıştım?

Kodun ve testlerin çoğunu Claude Code ajanlarıyla yazdım. Güvenlik sınırlarını, hangi mimari kararın girip hangisinin reddedileceğini ve doğrulama sürecini ben yönettim. Ajanların uyduğu kurallar [AGENTS.md](AGENTS.md) dosyasında, [CLAUDE.md](CLAUDE.md) de ona yönlendiriyor. Sürüm çıkarmanın ayrı bir [talimatı](.claude/skills/new-version/SKILL.md) var. (Üçü de İngilizce.)

Gerçek portala bağlanmadan çalıştığım için doğrulamaya ayrıca uğraştım. Sahte portalı ve uygulamanın portala bağlanan kısmını iki ayrı ajana, aynı belgeden yazdırdım. Biri belgeyi yanlış anlasaydı ikisi uyuşmaz, test kırılırdı. Belgenin kendisi yanlışsa bu yöntem işe yaramaz.

Bitince kodu, onu yazmamış başka ajanlara denetlettim. 601 denemeyi bu denetim yakaladı, o sırada bütün testler geçiyordu. Kayıt dosyasına sızan bir bilgiyi de birim testleri kaçırmıştı. Onu, uygulamayı tanınabilir sahte kişisel verilerle bir gün boyunca oynatan bir deneme buldu. O deneme artık test takımında (`tests/engine/test_log_leak.py`).

27.12.2026'da, pencere testleri hariç, 896 test geçti.

## Özgün uygulamayla ölçüm

24.12.2026'da 3.1.1'i özgün uygulamayla (`2c9344b`) aynı bilgisayarda karşılaştırdım. Hesap yoktu, ağ yurt ağı değildi. Değerler 2-3 koşunun ortancası:

| Ölçüm | Özgün | Bu sürüm |
|---|---|---|
| Boşta CPU, WebView2 dahil | dakikada 3,67 CPU-saniye | 0,98 |
| Boşta başlatılan süreç | dakikada 22,7 | 2,7 |
| Açılıştan pencereye | 2,98 sn | 2,96 sn (fark yok) |
| Özel bellek | 281 MB | 286 MB (kazanç yok) |

Koşu sayısı az ve iki uygulama birebir aynı işi yapmıyor, o yüzden bu sayılardan kesin oran çıkarmayın. Diğer değerler [Bilinen sınırlar](#bilinen-sınırlar) bölümünde.

## Eksikler ve sıradaki işler

En büyük eksik, uygulamanın gerçek portalda ve gerçek hesapla denenmemiş olması. Portal hakkında bildiklerim özgün projeden ve tahminden geliyor ([docs/PORTAL.md](docs/PORTAL.md)). Çok sayıda yanlış denemenin hesabı kilitleyip kilitlemediğini de bilmiyorum, sınırları bu yüzden düşük tuttum. İlk iş gerçek bir yurtta denemek ve çıkan farkları sahte portala işlemek.

Sonra sırada şunlar var:

- Gerçek anket sayfasını görünce tanıma kurallarını düzeltmek.
- Oturumu kapattığınızı yeniden açılışta da hatırlamak. Şimdi yalnız bellekte duruyor, uygulamayı yeniden açarsanız kendiliğinden bağlanabilir.
- Diskte düz metin duran ad ve hesap etiketine bakmak.
- Kod imzası.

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
