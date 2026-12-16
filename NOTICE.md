# Сторонние компоненты

Собственный включённый код клиентов и ретранслятора распространяется по
[MIT](LICENSE). Эта лицензия не переносит права сторонних правообладателей.

- **Android.** Kotlin stdlib 2.2.10 (Apache-2.0), Inter и JetBrains Mono (SIL OFL
  1.1); Android API, включая Keystore и системный установщик. SDK, JDK,
  компилятор Kotlin и D8/R8 8.10.21 используются при сборке и не являются
  распространёнными в APK инструментами.
- **Windows.** Самодостаточный x64 Setup несёт Microsoft .NET Runtime и Desktop
  Runtime (.NET 10), MIT и отдельные upstream notices. Inter и JetBrains Mono
  используют SIL OFL 1.1; сохраняйте оригинальные уведомления из ресурсов.
  WinForms/DPAPI используют API Windows. Точный runtime patch и Notices зависят
  от сборки пакета.
- **Linux.** Inter (SIL OFL 1.1) и его уведомления включены. JetBrains Mono в
  пользовательском сценарии опционален; файл шрифта не входит в системный DEB.
  Python, GTK/GI, Pillow, cryptography и системные помощники приходят из
  дистрибутива. Профиль GitHub digest не включает собственную политику Polkit
  или повышенного помощника.
- **macOS.** Inter и JetBrains Mono (SIL OFL 1.1) и полные тексты лицензий включены. Swift/AppKit, CryptoKit, Security и другие системные фреймворки поставляет macOS; они не распространяются внутри DMG.
- **Сервер.** Python 3.12 и SQLite. Сам серверный ZIP не включает установленные
  Python wheels, базовый образ, программы Docker/Caddy или сертификаты.
  Точные требования и сторонние лицензии: [server/NOTICE.md](server/NOTICE.md).

[Машиночитаемая опись исходников](SBOM.source.cdx.json) не является ведомостью
конкретного установщика. Для каждого будущего релиза снимайте SBOM именно
из конечных APK, EXE, DEB, DMG и server bundle.
