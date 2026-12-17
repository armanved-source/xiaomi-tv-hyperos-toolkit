# Xiaomi TV HyperOS Toolkit (Русский)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](pyproject.toml)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-stdlib%20only-brightgreen.svg)](pyproject.toml)

[English version (README.md)](README.md)

Безопасный, полностью обратимый Python-инструмент (без сторонних зависимостей) для поиска, диагностики, очистки и оптимизации китайских телевизоров **Xiaomi TV на HyperOS / Android 14** по локальной сети через ADB.

Проверено на реальных телевизорах 2025–2026 годов:
- **Xiaomi TV S Pro 98" Mini LED 2026** (`MiTV-MFFU0`, `finch`, Android 14, `arm64-v8a`)
- **Xiaomi TV S Pro 75" Mini LED** (`MiTV-MFTR0`, `freeguy`, Android 14, `armeabi-v7a`)

---

## Зачем нужен этот инструмент

Китайские Xiaomi TV отлично показывают, но «из коробки» (и после прилёта обновлений HyperOS) у всех одни и те же проблемы:
1. Китайский рабочий стол (`com.mitv.tvhome`) и автообновления (`com.xiaomi.mitv.upgrade`) возвращают заводское китайское меню — а на свежих сборках HyperOS 3 (`OS3.0.101.0+`) служба `MitvPowerManagerService.gotoSleepStayAliveProcess` при каждом выключении с пульта принудительно возвращает китайский лаунчер и прибивает сторонние фоновые программы.
2. Фоновые пуши, телеметрия и реклама (`tvpush`, `misightservice`, `webcontent` и др.) съедают сотни мегабайт оперативной памяти на 4 ГБ моделях.
3. Зашитый китайский DNS (`180.76.76.76`) замедляет открытие сервисов.
4. Голосовой поиск внутри приложений (SmartTube, Rutube, Lampa) молчит, потому что голосовому модулю не выдано разрешение `RECORD_AUDIO`.
5. У разных диагоналей одной линейки разные архитектуры (`arm64-v8a` на 98" и `armeabi-v7a` на 75") — неподходящие APK не ставятся.
6. Стандартные настройки кэша TorrServe приводят либо к долгому старту 4K HDR фильмов, либо к вылетам по памяти.

---

## Что умеет тулкит

- **Поиск телевизоров в сети (`scan`)** — находит Xiaomi TV по HyperDLNA UPnP (`49152`) и ADB (`5555`), показывает модель и статус отладки.
- **Диагностика (`audit`)** — read-only отчёт: модель, сборка HyperOS, архитектура `arm64-v8a`/`armeabi-v7a`, лаунчер, часовой пояс, DNS, ОЗУ/swap, статус микрофона и активного китайского мусора.
- **Безопасная очистка с откатом (`debloat` / `restore`)**:
  - Использует только обратимый `pm disable-user --user 0` (системный раздел не трогается).
  - **Защита от чёрного экрана на HyperOS 3**: по умолчанию оставляет `com.mitv.tvhome` включённым (на новых сборках HyperOS 3 вроде `OS3.0.101.0` его отключение может давать чёрный экран `FallbackHome` после перезагрузки). Вместо этого Projectivy перехватывает кнопку «Домой» через службу специальных возможностей + пункт «Переопределить текущий лаунчер».
  - **Защита от удаления без замены**: не отключит `com.mitv.tvhome` (даже с явным `--disable-stock-launcher`) и клавиатуру, пока на ТВ не установлен альтернативный лаунчер/клавиатура.
  - **Защищённые службы**: никогда не трогает голосовой пульт (`com.xiaomi.voicecontrol`), AirPlay/DLNA (`mi_connect_service`, `smartshare`) и настройки.
  - Делает JSON-бэкап состояния перед изменениями и откатывает всё одной командой `restore`.
- **Фикс сна и Power Off в HyperOS 3 (`standby-fix`)** — убирает сброс стороннего лаунчера и выгрузку фоновых сервисов при коротком выключении, полном **Power Off (STR)** и перезагрузке — без рута и без отключения `com.mitv.tvhome`:
  - Включает встроенный системный рубильник `settings put global disable_back_home_whitelist disable` (отключает принудительный `gotoHomeLauncher` + `killAllThirdApp` в `gotoSleepStayAliveProcess`).
  - Переводит короткое нажатие кнопки питания в штатный режим выключения экрана `settings put system mitv.short.power.action 0` (`SCREEN_OFF` вместо глубокого STR/выключения `1`/`2`).
  - Заполняет штатный белый список для глубокого сна `settings put system str_killbackgroud_pkg_white_list` (именно с опечаткой `backgroud`, как в `MitvActivityManagerService.systemReady()`) установленными open-source приложениями (`Projectivy`, `TorrServe`, `LeanKey`) + `com.xiaomi.mitv.light`, чтобы они переживали даже полное **Выключение / Power Off (STR)**.
  - Добавляет установленные open-source приложения (`Projectivy`, `TorrServe`) в исключения Doze (`deviceidle`) и фоновой работы (`appops`: `RUN_IN_BACKGROUND`, `RUN_ANY_IN_BACKGROUND`, а для Projectivy — также `SYSTEM_ALERT_WINDOW`).
  - *Важно*: после применения один раз перезагрузите ТВ, чтобы система подгрузила `str_killbackgroud_pkg_white_list` в память. На `OS3.0.101.0+` полная перезагрузка штатно выключает сам ADB (`adb_enabled=0`) ради безопасности, но защита лаунчера продолжает работать.
- **Установка официальных open-source приложений (`install`)** — качает свежие APK напрямую с официальных GitHub Releases (`Projectivy Launcher`, `SmartTube`, `Lampa`, `TorrServe`, `LeanKey Keyboard`), сам выбирает `arm64-v8a` или `armeabi-v7a` и проверяет целостность файла.
- **Быстрый Private DNS с автооткатом** — настраивает DoT (`yandex`, `adguard`, `google`, `cloudflare` или свой сервер) и автоматически откатывается, если ТВ не смог его свалидировать.
- **Починка микрофона для голосового поиска (`voice`)** — выдаёт `RECORD_AUDIO` голосовому модулю и ТВ-приложениям.
- **Тюнинг TorrServe под 4K (`torrserve`)** — через `adb forward` выставляет оптимальные параметры под 4 ГБ ОЗУ (кэш 96 МБ, предзагрузка 50%, опережающее чтение 95%, `ResponsiveMode=true`, 35 соединений).

---

## Быстрый старт

### 1. Включите ADB на телевизоре Xiaomi

На китайском HyperOS пункт **ADB调试 скрыт**, пока не открыть режим разработчика:
1. Откройте шестерёнку **Настройки** (`设置`) → **О телевизоре** (`关于`).
2. Наведите на **Модель продукта** (`产品型号`) и нажмите **«ОК» 7 раз быстро подряд**, пока внизу не появится уведомление (`您已处于开发者模式`).
3. Вернитесь в **Настройки** (`设置`) → **Аккаунт и безопасность** (`账号与安全`).
4. Включите **Установка из неизвестных источников** (`安装未知来源的应用`) и **Отладка по ADB** (`ADB调试`).

### 2. Установка

```bash
git clone https://github.com/armanved-source/xiaomi-tv-hyperos-toolkit.git
cd xiaomi-tv-hyperos-toolkit
pip install .
```

Если `adb` ещё не установлен на ПК:

```bash
xiaomi-tv-toolkit install-adb
```

### 3. Примеры использования

```bash
# Найти телевизоры в сети
xiaomi-tv-toolkit scan --subnet 192.168.0.0/24

# Полная диагностика без изменений (при первом подключении нажмите «Всегда разрешать» на экране ТВ)
xiaomi-tv-toolkit audit 192.168.0.5

# Посмотреть план изменений без записи на ТВ (--dry-run)
xiaomi-tv-toolkit --dry-run setup 192.168.0.19 --tz Europe/Moscow --dns yandex

# Применить комплексную настройку
xiaomi-tv-toolkit setup 192.168.0.19 --tz Europe/Moscow --dns yandex

# Обновить только выбранные open-source приложения с GitHub
xiaomi-tv-toolkit install 192.168.0.5 smarttube lampa torrserve

# Зафиксировать лаунчер и фоновые сервисы при выключении с пульта на HyperOS 3
xiaomi-tv-toolkit standby-fix 192.168.0.19

# Починить доступ к микрофону для голосового поиска
xiaomi-tv-toolkit voice 192.168.0.5

# Оптимизировать TorrServe под 4K
xiaomi-tv-toolkit torrserve 192.168.0.5

# Откатить все изменения назад (включая закрепление лаунчера, анимации и DNS)
xiaomi-tv-toolkit restore 192.168.0.19

# Или восстановить из конкретного JSON-бэкапа
xiaomi-tv-toolkit restore 192.168.0.19 --from-backup ~/.xiaomi-tv-toolkit/backups/backup_192.168.0.19_5555.json
```

---

## Проверка и тесты

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

Репозиторий **не содержит чужих APK и закрытых прошивок**. Лицензия: [MIT](LICENSE).
