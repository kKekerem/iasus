# ASUS Vivobook F1502ZA ve X1502ZA için Tahoe

İlk deneme için hedef sürüm macOS Tahoe 26.7.3 (`25G342`) ve OpenCore 1.0.8 x64. ASUS her iki model ailesinde i5‑1240P seçeneğini listeliyor. X1502ZA destek sayfasında birden çok WLAN yongası var. Kesin CPU, ekran kartı, kablosuz kart ve diğer çevre birimleri hedef ASUS üzerinden tespit edilecek. [F1502ZA teknik özellikleri](https://www.asus.com/mx/laptops/for-home/vivobook/vivobook-15-f1502-12th-gen-intel/techspec/) · [X1502ZA teknik özellikleri](https://www.asus.com/laptops/for-home/vivobook/vivobook-15-x1502/techspec/) · [ASUS sürücü listesi](https://www.asus.com/sg/supportonly/x1502za/helpdesk_download/)

## Donanım bilgilerini alma

ASUS’un Windows’unda, `Get-AsusHardware.ps1` dosyasının bulunduğu klasörde PowerShell açıp şu komutu çalıştır. Betik Windows’un yerleşik CIM ve PnP komutlarıyla donanım kimliklerini okur. JSON çıktısını `asus-donanim.json` olarak paylaş. Betik ağ kullanmaz, yönetici yetkisi istemez ve seri numarası veya MAC adresi alanlarını toplamaz.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Get-AsusHardware.ps1 | Set-Content -Encoding UTF8 .\asus-donanim.json
```

## WhateverXe GPU portu

GPU önceliği için harici monitör çıkarılmışken şu komut yeterli. Çıktı GPU’nun PCI kimliğini, alt sistemini, revizyonunu ve aktif panel kimliğini içerir. Windows panel EDID’sini sağlarsa bildirilen renk derinliğini de verir. [Windows panel bağlantısı ve EDID](https://learn.microsoft.com/en-us/windows/win32/wmicoreprov/wmimonitorraweedidv1block)

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Get-AsusHardware.ps1 -GpuOnly | Set-Content -Encoding UTF8 .\asus-gpu.json
```

WhateverXe 0.8.7, Alder Lake-P `46A6` ve `4626` için fiziksel PCI kimliğini otomatik tanıyor. Aynı i5‑1240P ile HDMI üzerinden Metal raporlanmış. Benzer `46A6` dizüstülerde ise panel devri için ayrı düzeltmeler gerekmiş. 0.8.3 ve sonrasında bazı port modu ve renk derinliği düzeltmeleri ana sürüme girdi. Başlangıç noktası 0.8.7 ve Graphics 0.4.6 çifti. [Cihaz tablosu](https://github.com/b00t0x/WhateverXe/blob/0.8.7/docs/device-selection.md) · [i5‑1240P HDMI raporu](https://github.com/b00t0x/WhateverXe/issues/57) · [eDP devri ve düzeltmeler](https://github.com/b00t0x/WhateverXe/issues/14)

ASUS’ta Tahoe masaüstü veya terminal açılıyorsa, aynı açılıştan aşağıdaki çıktıyı da al. `WhateverXeFirmwarePanel` ve `N97NativeBootSource` ile firmware’in seçtiği paneli ve sürücünün görüntüyü devraldığı aşamayı karşılaştırmak mümkün. `IntelAccelerator` ve `system_profiler` çıktıları Metal’in devreye girip girmediğini gösterir. [WhateverXe: eDP tanısı](https://github.com/b00t0x/WhateverXe/issues/14)

```sh
{
  sw_vers
  system_profiler SPDisplaysDataType
  ioreg -lw0 | grep -E 'WhateverXeFirmwarePanel|N97NativeBootSource|WEXDisplay13BootReady|N97NativeStartAllowed|IOAccelerator'
} > asus-tahoe-gpu.txt
```

## Sürücü adayları

| Bileşen | Tahoe için izlenecek yol |
| --- | --- |
| Intel Xe-LP ve dahili ekran | Lilu, WhateverXe 0.8.7 ve kurulum sonrası WhateverXe Graphics 0.4.6. Fiziksel GPU kimliğini eşleştir. `46A6` ve `4626` gibi kimlikler proje tablosunda var. Dahili panel, HDMI, parlaklık, Metal ve uyku dönüşü ayrı ayrı denenmeli. Başka modeldeki eDP düzeltmesi ancak aynı başlatma hatası görülürse değerlendirilebilir. [Cihaz tablosu](https://github.com/b00t0x/WhateverXe/blob/0.8.7/docs/device-selection.md) · [Dahili panel hata kaydı](https://github.com/b00t0x/WhateverXe/issues/14) · [Grafik paketi](https://github.com/b00t0x/WhateverXe-Graphics/releases/tag/v0.4.6) |
| Intel Wi‑Fi ve Bluetooth | Desteklenen AX201/AX211 gibi bir kart çıkarsa Tahoe derlemeli ForbiddenItlwm Wi‑Fi adayı. Bluetooth için USB kimliğine göre Tahoe uyumlu IntelBluetoothFirmware, IntelBTPatcher ve BlueToolFixup değerlendirilir. Wi‑Fi bağlantısı, Bluetooth eşleştirme ve uyku dönüşü sınanmalı. [ForbiddenItlwm](https://github.com/retropineaple/ForbiddenItlwm/releases) · [Intel Bluetooth Tahoe çalışması](https://github.com/OpenIntelWireless/IntelBluetoothFirmware/issues/505) |
| MediaTek Wi‑Fi ve Bluetooth | `MT7921` veya `MT7922` çıkarsa MtkWireless, Tahoe için Wi‑Fi ve Bluetooth adaylarını birlikte sunuyor. Fiziksel PCI ve USB kimlikleriyle eşleştir. [MtkWireless](https://github.com/Dino-VN/MtkWireless) |
| Realtek Wi‑Fi ve Bluetooth | Realtek PCIe kartta `RTL88xx` için RTW88 veya `RTL89xx` için RTW89 seçimi kart kimliğine bağlı. Bluetooth desteği ayrı USB kimliği üzerinden kontrol edilir. [Realtek AirPort cihaz tablosu](https://github.com/xnoah222/Realtek-AirPort-Family) · [RTW89](https://github.com/FranciumOS-org/Airport_RTW89) |
| Ses ve mikrofon | Codec kimliği bir HDA düzeniyle eşleşirse SimpleHDA ve AppleALC değerlendirilebilir. Hoparlör, kulaklık ve dahili mikrofonun yolu ayrı ayrı doğrulanır. [SimpleHDA](https://github.com/laobamac/SimpleHDA/blob/main/README.en.md) · [AppleALC](https://github.com/acidanthera/AppleALC) |
| Klavye ve touchpad | PS/2 klavye için VoodooPS2, `PNP0C50` uyumlu touchpad için VoodooI2C ve VoodooI2CHID aday. Touchpad ACPI yolu ve kesme modu ASUS üzerinden doğrulanır. [VoodooPS2](https://github.com/acidanthera/VoodooPS2) · [I²C eklentileri](https://github.com/VoodooI2C/VoodooI2C/blob/master/Documentation/Satellites.md) |
| USB, kamera ve Bluetooth’un dahili USB portu | Her fiziksel bağlantı noktasının USB 2 ve USB 3 eşleşmelerini, kamera ve Bluetooth’un dahili portlarını hedef ASUS üzerinde haritala. `UTBMap.kext` bu ölçümden üretilir. [USBToolBox](https://github.com/USBToolBox/tool) |
| Pil, sensörler, NVMe, uyku ve kapak | VirtualSMC tabanını kullan. Pil için `SMCBatteryManager` ve gerekirse cihazın EC/ACPI tablolarını, NVMe için diskin modelini ve VMD durumunu incele. Uyku, kapak ve açılış ayrı çalıştırmalarla doğrulanır. [VirtualSMC](https://github.com/acidanthera/VirtualSMC) · [NVMeFix](https://github.com/acidanthera/NVMeFix) |

WhateverXe için Lilu önce yüklenir. Grafik paketi hedef macOS kurulduktan sonra uygulanır. WhateverXe dokümantasyonundaki AMFIAnchor ve SIP gereksinimleri grafik denemesi sırasında uygulanır. WhateverGreen ile WhateverXe’nin aynı anda etkinleştirilmesi proje tarafından desteklenmiyor. [WhateverXe kurulum talimatları](https://github.com/b00t0x/WhateverXe/tree/0.8.7#installation)

## Disk, ekran ve ses güncellemesi

`Measure-ASUSTahoe.command` Tahoe masaüstünde çalışır. Ekran modu, boşta ve pencere sürüklerken WindowServer yükü, GPU sayaçları, NVMe bağlantısı, ses codec bilgileri ve dahili APFS birimindeki önbelleksiz 128 MiB sıralı yazma/okuma hızını bir rapora kaydeder. Sıralı testi pencere ölçümü bittikten sonra çalıştırır ve geçici dosyayı kaldırır. Raporu betiğin bulunduğu birime, o konum yazılamazsa Masaüstü’ne yazar.

12 Aralık ölçümünde dahili Intel SSDPEKNU512GZ, PCIe 3.0 x4 bağlantıda önbelleksiz 128 MiB testinde 1665,5 MiB/sn yazma ve 1913,9 MiB/sn okuma verdi. Ölçüm düşük sıralı SSD hızını göstermedi. Başka bir kopyalama yolu yavaş kalırsa kaynağı ve hedefi o işlem sırasında ayrıca ölç. NVMeFix adayı yalnızca NVMe duraklaması veya güç durumu sorunu doğrulanırsa denenebilir. `SetApfsTrimTimeout` açılışta APFS TRIM işlemini etkiler. [NVMeFix 1.1.3](https://github.com/acidanthera/NVMeFix/releases/tag/1.1.3) · [OpenCore TRIM ayarı](https://github.com/acidanthera/OpenCorePkg/blob/1.0.8/Docs/Configuration.tex)

Panel 1920×1080, 60,001 Hz ve Metal 2 ile çalışıyordu. Panel zamanlaması, WindowServer’ın her yenilemede yeni kare sunabildiğini tek başına doğrulamaz. Bir saniyelik örnekte WindowServer %54 CPU kullandı. `Measure-ASUSTahoe.command --graphics` disk hız testini atlar, tam görsel ayarlarda boşta ve pencere sürüklerken WindowServer yüküyle sunum sayaçlarını kaydeder. macOS izin verirse sürükleme sırasında WindowServer çağrı yığınını da örnekler. ASUS’un standart SSH oturumunda WindowServer çağrı yığını için izin verilmedi.

`Measure-ASUSTahoe.command --launch com.apple.TextEdit`, uygulama kapalıysa arka planda başlatır ve macOS’un açılışı tamamlandı olarak bildirmesine kadar geçen süreyi ölçer. İlk ölçüm 1811 ms. Sonraki karşılaştırmayı aynı uygulamayla, benzer sistem yükü ve yeniden başlatmadan sonraki benzer sürede yap.

`Measure-ASUSTahoe.command --thermal`, simülatör çalışırken CPU yükünü, takas alanını ve macOS’un termal hız sınırlarını kaydeder. SMC sensörleri erişilebiliyorsa sıcaklığı ve fan devrini de örnekler. RPM satırının eksik olması fan devrinin bilinmediği anlamına gelir. ASUS, X1502ZA için MyASUS Fan Profile ve AIPT desteğini listeliyor. ROG’da denenmiş bir macOS fan sürücüsünü kullanmadan önce bu BIOS’un Vivobook termal profil arayüzü ve devir okuması doğrulanmalı. [ASUS X1502 özellikleri](https://www.asus.com/laptops/for-home/vivobook/vivobook-15-x1502/techspec/) · [Linux ASUS WMI sürücüsü](https://github.com/torvalds/linux/blob/master/drivers/platform/x86/asus-wmi.c)

WhateverXe Graphics 0.4.6’da `renderPass → dladdr → findClosestSymbol` zinciri başka makinelerde ölçülmüş. ASUS’un çağrı yığınında aynı zinciri, sürücü yeniden başlatma kayıtlarını ve sunum sayaçlarını kontrol et. Hata kaydındaki önerilen kullanıcı alanı düzeltmesi yayımlanmış Graphics paketine henüz girmedi. [WhateverXe hata kaydı](https://github.com/b00t0x/WhateverXe/issues/147) · [Yayımlanmış Graphics paketi](https://github.com/b00t0x/WhateverXe-Graphics/releases/latest)

ASUS’un 12–13 Aralık 2026 tarihli üç panic raporunda `SimMetalHost`, `AppleIntelTGLGraphics` içindeki `blt2d_source_copy → submitToRing` yolunda aynı iş kuyruğu hatasıyla durdu. Çalışan WhateverXe 0.8.7’de `TGLSchedulerPushWaitReady` etkin. Aynı imza, bu düzeltmenin etkin olduğu başka bir sistemde de raporlandı. ASUS’un WindowServer örneğinde ayrıca `impostor.dylib → dladdr → findClosestSymbol` zinciri görüldü. [GPU iş kuyruğu hata kaydı](https://github.com/b00t0x/WhateverXe/issues/40) · [WindowServer raporu](https://github.com/b00t0x/WhateverXe/issues/147)

`Apply-ASUSQueueProfile.command`, ASUS’ta derlenen WhateverXe 0.8.7 adayını ve `ASUSVivobookProfile` paketini doğrulayıp EFI’ye ekler. `-wex-asus-3d-copy`, sürücünün otomatik seçiminde 3D kopyalamaya uygun olduğu doğrulanan ve hızlı 2D kopyalamaya uygun bulunmayan işlemleri mevcut 3D yola yönlendirir. Tahoe donörünün UUID’si ve dallanma imzaları doğrulandı. BOE0903 panel düzeltmesi yeniden derlenen sürücüde aynı VBT seçimini koruyacak biçimde güncellendi. WhateverXe’nin kuyruk ve kopyalama testleri geçti. [WhateverXe 0.8.7](https://github.com/b00t0x/WhateverXe/releases/tag/0.8.7) · [İş kuyruğu hata kaydı](https://github.com/b00t0x/WhateverXe/issues/40)

`ASUSVivobookProfile.cpp`, DSDT’deki `WMNB` çağrısının argüman sayısını okur ve VivoBook profilinin firmware’de mevcut olduğunu `DSTS` ile denetler. `asus-aipt=2` ayarı yalnızca AC adaptörü firmware tarafından algılandığında Performans profilini ister. Sonraki açılışta `--verify` ile `TGLAutoSourceCopy3DReady`, `ASUSVivobookProfileSupported` ve `ASUSVivobookProfileAccepted` değerleri okunabilir. Performans profilinin güç sınırına etkisi aynı CPU yüküyle tekrar ölçülmeli. [Linux ASUS WMI profil eşlemesi](https://github.com/torvalds/linux/blob/master/drivers/platform/x86/asus-wmi.c) · [ASUS AIPT](https://www.asus.com/support/faq/1044771/)

Grafik ve firmware adayları TAHOE-REC EFI’sine eklendi ve OpenCore 1.0.8 doğrulaması geçti. Önceki çalışan yapılandırma `config.pre-ASUS-queue-profile-20261213-132033.plist` adıyla yedeklendi.

Yeniden başlatmanın ardından adaptör bağlıyken ASUS firmware’i Performans profili isteğini kabul etti. Açılışta fan 2.100 RPM okundu. 16 iş parçacığıyla ilk yük testinde paket gücü kısa süre 24,9 W’a çıktı. İkinci testte etkin sınır `PL1` idi ve CPU paket gücü 14,4–15,5 W, sıcaklık 57–60 °C aralığında kaldı. Güç sınırının platformda nereden uygulandığı henüz doğrulanmadı.

WhateverXe kuyruk düzeltmesi yüklendi. Dahili ekran 1920×1080, GPU 1.536 MB ve Metal 2 olarak raporlandı. iPhone 17 Pro Max simülatörü açıldı ve altı ekran görüntüsü başarıyla alındı. Ayrı Metal testinde 96 çizim ve kopyalama işleminin sonucu doğrulandı. Bu testlerde yeni kernel panic oluşmadı. Uzun Xcode oturumundaki sonuç henüz doğrulanmadı.

CPU için `HybridPM` kaynak derlemesi `235a2f619fd2088c7dffea80a40c0cd7185ba912` tabanından hazırlandı. Tahoe `25G342` çekirdeğinde HWP yazıcısının tek imza eşleşmesi `_xcpm_enable_pstate_ctrs+0x1190`. ASUS derlemesi P çekirdeğine gönderilen maksimum ve hedef frekans değerlerini dönüştürüyor. XCPM enerji tercihleri, turbo politikası ve paket güç sınırları korunuyor. Derleme ve çekirdek imzası doğrulandı. Çalışan sürücüyü ve yük altındaki saat hızlarını görmek için sonraki açılışta `debug.hybridpm.route`, `debug.hybridpm.enabled` ve paketteki `hpmstat` ölçümü alınmalı. [HybridPM kaynak kodu](https://github.com/yusufklncc/intel-gpu-macos-driver/tree/235a2f619fd2088c7dffea80a40c0cd7185ba912/kernel/HybridPM)

`Apply-ASUSCPU.command`, ASUS’ta önceden derlenen paketin özetini kontrol eder, EFI’yi yedekler ve OpenCore yapılandırmasını doğrular. Bu oturumdaki EFI yedeği `config.pre-HybridPM-20261213-125657.plist`. `--verify`, açılıştan sonra sürücünün durumunu ve üç saniyelik CPU telemetrisini okur.

Yeniden başlatmanın ardından HybridPM `route=1`, `enabled=1` raporladı ve 16 mantıksal işlemcinin tamamı çalıştı. İlk kısa örnekte paket gücü yaklaşık 15 W’tı ve `PL1` etkindi. Arka plan işlemleri sakinleştikten sonraki 12 saniyelik CPU testinde paket gücü 24,8–24,9 W düzeyine oturdu, sıcaklık en fazla 65 °C oldu ve etkin sınır `PL2` olarak raporlandı. Bu yükte 16 iş parçacığı test sonucu önceki kısa ölçüme yakın kaldı. Test GPU ve simülatör iş yüklerini içermiyor. [Intel i5‑1240P özellikleri](https://www.intel.com/content/www/us/en/products/sku/132221/intel-core-i51240p-processor-12m-cache-up-to-4-40-ghz/specifications.html) · [ASUS AIPT](https://www.asus.com/support/faq/1044771/)

`prepare_asus_tahoe_update.py` mevcut EFI’den yeni bir aday kopyası oluşturur. Paket sürümünü ve kimliğini, yayımlanmışsa zip dosyasının SHA-256 özetini denetler. Çıktıyı kaynak EFI’nin OpenCore sürümüyle eşleşen `ocvalidate` ile doğrular. Disk ve ses adayları için `--nvme` veya `--audio generic` kullanılır. Yerleşik yönlendirme doğrulanırsa `--audio DÜZEN` ile SimpleHDA’nın yerleşik AppleALC düzeni seçilebilir.

`--cpu-topology`, i5-1240P’nin 4 P çekirdeği ve 8 E çekirdeği için ayrı bir CpuTopologyRebuild 2.0.2 deneme EFI’si hazırlar. Başlangıç ölçümünde macOS 16 mantıksal işlemcinin tamamını fiziksel çekirdek olarak raporluyordu. Yeni EFI ile CpuTopologyRebuild 2.0.2 yüklendi ve 16 mantıksal işlemcinin tamamı kullanılabilir durumda. Prizde düşük güç modu kapalı, işlemci hız ve zamanlayıcı sınırları %100. Başlangıç ve sonraki oturumda alınan tekil TextEdit ölçümleri, farklı önbellek ve oturum koşulları nedeniyle doğrudan karşılaştırılamıyor. Geri dönüş için `config.pre-CPU-topology-*.plist` yedeği duruyor. [CpuTopologyRebuild 2.0.2](https://github.com/b00t0x/CpuTopologyRebuild/releases/tag/2.0.2)

ASUS’un ses denetleyicisi Intel `8086:51c8`. Windows donanım kaydı Realtek ALC256 `10ec:0256`, ASUS alt sistem kimliği `1043:153f` gösterdi. `Prepare-ASUSAudio.command`, Tahoe içinde çalıştırıldığında bu donanımı kontrol eder ve SimpleHDA’nın genel HDA sürücüsünü bir sonraki açılış için EFI’ye ekler. Paket özetleriyle OpenCore yapılandırmasını doğrular ve etkin dosyanın yedeğini alır. Hoparlör, kulaklık ve mikrofon bir sonraki açılışta sınanmalı. [SimpleHDA 1.0.3](https://github.com/laobamac/SimpleHDA/releases/tag/v1.0.3)

`Prepare-ASUSTouchpad.command`, `I2C1@15,1` üzerindeki Intel `8086:51e9` denetleyicisini ve `ASUE1200` I²C-HID aygıtını doğrular. İlk VoodooI2C derlemesi PCI denetleyicisiyle eşleşti. Açılan Tahoe oturumunda I2C1 altında `VoodooI2CControllerNub` oluştu, ancak `VoodooI2CControllerDriver` ve `VoodooI2CHIDDevice` oluşmadı. [VoodooI2C Alder Lake desteği](https://github.com/VoodooI2C/VoodooI2C/pull/586) · [I2C1 hata kaydı](https://github.com/VoodooI2C/VoodooI2C/issues/593)

Bir sonraki açılış için ASUS’ta VoodooI2C `0d3ad7541c63d20e5df567f2a2643fedbae61e88` Release olarak derlendi. `controller-polling` ve `force-polling` özellikleri `PciRoot(0x0)/Pci(0x15,0x1)` adresine eklendi. OpenCore 1.0.8 doğrulaması geçti. Bir sonraki Tahoe açılışında I2C1 altında `VoodooI2CControllerDriver`, `ETPD` ve `VoodooI2CHIDDevice` zincirini, ardından imleç ve tıklamayı kontrol et. Önceki EFI dosyası `config.pre-ASUE1200-controller-poll-20261212-184349.plist` adıyla duruyor. [Derleme ve donanım test kaydı](https://github.com/Yuuenn/VoodooI2C/blob/0d3ad7541c63d20e5df567f2a2643fedbae61e88/GU603ZM-TESTING.md)

## Kurulum medyası

- **Tam kurucu.** Apple sunucusundaki `InstallAssistant.pkg` dosyası Tahoe 26.7.3 (`25G342`) için. Uyumlu bir Mac’te paketi çalıştırınca kurucu uygulaması Uygulamalar klasörüne eklenir. USB ortamı Apple’ın `createinstallmedia` yöntemiyle hazırlanır. ASUS’a özel OpenCore `EFI` klasörü USB’nin EFI bölümüne ayrıca konur. [Apple tam kurucu paketi](https://swcdn.apple.com/content/downloads/02/21/142-54128-A_OWMUBNYT6S/xlorkwl2msc8dgn34ayr8dk2jm8xka68z3/InstallAssistant.pkg) · [Apple USB kurulum kılavuzu](https://support.apple.com/tr-tr/101578)
- **Windows üzerinden internetli kurtarma.** İndirmeye izin verilen bilgisayarda OpenCore 1.0.8’in `Utilities/macrecovery` klasöründe aşağıdaki komut çalıştırılır. Çıktıdaki `.dmg` ve `.chunklist` dosyaları USB’nin FAT32 bölümündeki `com.apple.recovery.boot` dizinine birlikte konur. Recovery aşamasında internet gerekir. [OpenCore 1.0.8](https://github.com/acidanthera/OpenCorePkg/releases/tag/1.0.8) · [Dortania Tahoe Recovery tarifi](https://github.com/dortania/OpenCore-Install-Guide/blob/master/installer-guide/mac-install-recovery.md)

```powershell
.\macrecovery.bat -b Mac-CFF7D910A743CAAF -m 00000000000000000 -os latest download
```

USB’ye eklenecek ASUS EFI’si için donanım raporundan sonra CPU ve ACPI ayarları ile sürücü eşleşmeleri tamamlanır. Derlenen `config.plist` aynı OpenCore sürümündeki `ocvalidate` ile, kurulum ise ASUS üzerinde doğrulanır.
