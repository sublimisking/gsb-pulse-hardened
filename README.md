# GSB Pulse Hardened

Türkçe | [English](README.en.md)

GSB Pulse Hardened, yurt Wi-Fi'sinin (`wifi.gsb.gov.tr`) giriş işini Windows'ta sizin yerinize yapar ve kalan kotanızı gösterir. Bağlantı düşerse yeniden bağlanır; başka bir cihazınız bağlıysa, varsayılan ayarda, onun bağlantısını kesmeden önce size sorar.

Gençlik ve Spor Bakanlığı'nın (GSB) resmi bir ürünü değildir ve bakanlıkla bir bağı yoktur. Yalnızca kendi hesabınız için kullanın.

![Sade görünüm: bağlı durumda kalan kota](docs/images/arayuz_sade_bagli.png)

![Gelişmiş görünüm: genel ve sosyal medya kotası, bağlantı bilgileri](docs/images/arayuz_gelismis_genel.png)

![İlk açılışta altı adımlık eğitici](docs/images/arayuz_egitici_1_hesap.png)

![Giriş sayfası yoğunken uygulamanın söylediği](docs/images/arayuz_sade_sorun_yogun.png)

Görüntülerdeki veriler örnek veridir.

Bu hâle nasıl geldiği: [neden böyle yapıldı](#neden-böyle-yapıldı), işe yaramayan yollar dahil, ve [yapay zekâ nasıl kullanıldı](#yapay-zekâ-nasıl-kullanıldı).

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

## Neden böyle yapıldı

Yurt Wi-Fi'si sık sık yeniden giriş ister. Giriş sayfası yoğunken yanıt vermez ve hesabınız başka bir cihazda açıksa sizi içeri almaz. [UruxUs/gsb-pulse](https://github.com/UruxUs/gsb-pulse) bu işi zaten yapıyordu. Bu sürüm aynı işi yalnız Windows'ta yapar. Şifrenin nereye ve kaç kez gönderileceği, başka bir cihazın bağlantısının ne zaman kesileceği burada daha sıkı kurallara bağlı.

Başta var olan kodu sadeleştirmeyi planlamıştık. Oturum hatalarının çoğu koda dağılmış durum bayraklarından çıkıyordu, bu yüzden çekirdeği baştan yazdık. Otomatik bağlanmanın bütün kararları artık tek dosyada (`pulse/intent.py`). Sayfa çözümleme ve modem puanlama iyi çalışıyordu, onları koruduk.

Sertifika denetimini kapatan bir ayar yok. Portalın sertifikası bozulursa uygulama sizi bağlayamaz, bunu bilerek kabul ettik.

Uygulama arka planda başka bir cihazınızın bağlantısını kesmez ve anketi sizin yerinize doldurmaz.

### Ne denendi, neden vazgeçildi?

| İlk yol | Neden bırakıldı | Yerine gelen |
|---|---|---|
| Yalnız yanıtı gelen şifre denemelerini saymak | Yoğun portalda sonuç sayfası hata verince deneme sayılmıyordu. Yayınlanmamış bir ara sürüm, sahte portala 3 saatte 601 kez yanlış şifre gönderdi | Yanıtsız kalanlar dahil her gönderim sayılır. Hiç kabul edilmemiş şifre kendiliğinden en çok 6 kez, araya anket girerse en çok 9 kez gönderilir |
| Sınıra ulaşan her şifrede tamamen durmak | Daha önce kabul edilmiş bir şifrede sorun büyük olasılıkla yoğunluktur, durmak kullanıcıyı internetsiz bırakır | Bu durumda uygulama durmaz, giderek daha uzun bekler |
| Wi-Fi durumunu Windows komutlarının yazısından okumak | Yazı Windows'un diline göre değişiyor | Durum doğrudan Windows'un kendi arayüzünden okunur |
| Özgün uygulamanın üstüne kurulmak | İki uygulama yan yana duramıyordu | 3.2.0'dan beri kendi adı ve klasörü var, eski veriler bir kez kopyalanır |
| "Yönetici olarak aç" düğmesi | Yalnız DNS için gereken yetkiyi bütün uygulamaya veriyordu | Yalnız DNS değişikliği izin ister |
| Yalnız kurulum dosyası | Kurmadan kullanmak da istendi | 3.1.1'den beri taşınabilir tek dosya da var |

### Neyle ölçüldü?

27.12.2026'da, pencere testleri hariç, 896 test geçti. Portal testleri sahte bir portala bağlanır. Sahte portalı ve uygulamanın portala bağlanan kısmını ayrı ajanlar aynı belgeden yazdı. Biri belgeyi yanlış anlasaydı ikisi uyuşmazdı ve test kırılırdı. Belge yanlışsa testler bunu göremez.

24.12.2026'da 3.1.1'i özgün uygulamayla (`2c9344b`) aynı bilgisayarda karşılaştırdık. Hesap yoktu, ağ yurt ağı değildi. Değerler 2-3 koşunun ortancası:

| Ölçüm | Özgün | Bu sürüm |
|---|---|---|
| Boşta CPU, WebView2 dahil | dakikada 3,67 CPU-saniye | 0,98 |
| Boşta başlatılan süreç | dakikada 22,7 | 2,7 |
| Açılıştan pencereye | 2,98 sn | 2,96 sn (fark yok) |
| Özel bellek | 281 MB | 286 MB (kazanç yok) |

Koşu sayısı az ve iki uygulama birebir aynı işi yapmıyor, o yüzden bu sayılardan kesin oran çıkarmayın. Diğer değerler [Bilinen sınırlar](#bilinen-sınırlar) bölümünde.

### Neresi hâlâ zayıf?

- Gerçek portalda, gerçek hesapla henüz denenmedi. En büyük eksik bu. Portal hakkındaki bilgiler özgün projeden ve tahminden geliyor ([docs/PORTAL.md](docs/PORTAL.md)).
- Portalın çok sayıda yanlış denemede hesabı kilitleyip kilitlemediği bilinmiyor. Sınırlar bu yüzden temkinli seçildi.
- Oturumu kapattıktan sonra uygulamayı yeniden açarsanız kendiliğinden yeniden bağlanabilir, çünkü bu tercih yalnız bellekte durur.
- Ad ve hesap etiketi diskte düz metin durur.

### Neresi geliştirilebilir?

- Gerçek yurtta deneme ve çıkan farkların sahte portala işlenmesi.
- Gerçek anket sayfası görülünce tanıma kurallarının düzeltilmesi.
- Oturumu kapatma tercihinin yeniden açılışta da hatırlanması.
- Kod imzası.

## Yapay zekâ nasıl kullanıldı?

Bu sürümdeki kodun çoğunu Claude Code ajanları yazdı.

Hangi özelliklerin kalacağına, eğiticiye, taşınabilir sürüme ve neyin ne zaman yayınlanacağına projenin sahibi karar verdi. Ajanlar kodu, testleri ve belgeleri yazdı, birbirinin işini inceledi. Çekirdeği baştan yazmak gibi bazı teknik kararları ajan önerdi.

Ajanların uyduğu kurallar [AGENTS.md](AGENTS.md) dosyasında, [CLAUDE.md](CLAUDE.md) de ona yönlendiriyor. Sürüm çıkarmak tekrarlanan bir iş olduğu için ayrı bir [talimatı](.claude/skills/new-version/SKILL.md) var. Üç dosya da İngilizce.

### Ajanın kodu nasıl doğrulandı?

Her değişiklikte testler GitHub'da kendiliğinden çalışır. Büyük değişiklikleri, kodu yazmamış başka ajanlar da inceledi.

Yukarıdaki 601 denemeyi bu incelemelerden biri buldu, o sırada bütün testler geçiyordu. Kayıt dosyasına sızan bir bilgiyi de birim testleri kaçırmıştı. Onu, tanınabilir sahte kişisel verilerle bir gün boyunca oynatılan bir deneme yakaladı. Bu deneme artık test takımında (`tests/engine/test_log_leak.py`).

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
