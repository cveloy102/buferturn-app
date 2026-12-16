# Сторонние компоненты

[MIT](../LICENSE) распространяется на собственный код BuferTURN. Условия сторонних компонентов сохраняются. Здесь перечислены основные компоненты и способы их поставки. Точный состав, версии и полные уведомления смотрите в соответствующем пакете и сопровождающих его файлах.

| Часть | Компоненты |
| --- | --- |
| Android | Kotlin Standard Library (Apache-2.0), системные Android API для хранения ключей и установки пакетов |
| Windows | Microsoft .NET и Windows Desktop Runtime (MIT и отдельные уведомления Microsoft и сторонних правообладателей), системные Windows API |
| Linux | Системные Python, GTK, PyGObject, Pillow, cryptography и компоненты рабочего стола. Они устанавливаются менеджером пакетов и не становятся частью лицензии MIT на BuferTURN. |
| macOS | Apple system frameworks (Swift/AppKit, CryptoKit/Security) входят в ОС; Inter и JetBrains Mono с SIL OFL 1.1 включены в приложение. |
| Сервер | Python, SQLite, aiohttp и зависимости из `server/requirements-deploy.txt`. Системные службы, контейнерные образы и HTTPS-прокси имеют собственные условия. |

Inter и JetBrains Mono распространяются по SIL Open Font License 1.1. Конкретный набор встроенных и системных шрифтов зависит от платформы. Сохраняйте тексты лицензий и уведомления при распространении пакетов.

[Полные уведомления исходников](../NOTICE.md) · [Опись исходников](../SBOM.source.cdx.json) · [К приложению](../README.md)
