# Umbriel overlay

[English](README.en.md)

Gentoo overlay с двумя пакетами [Umbriel](https://github.com/noctalia-dev/umbriel): Wayland-композитором и его [backend для XDG Desktop Portal](https://github.com/noctalia-dev/xdg-desktop-portal-umbriel). Синхронизация оверлея получает ebuild и Manifest.

## Для пользователя

### Подключение и установка

1. Создайте `/etc/portage/repos.conf/umbriel-overlay.conf`:

   ```ini
   [umbriel-overlay]
   location = /var/db/repos/umbriel-overlay
   sync-type = git
   sync-uri = https://github.com/vovanbl411/umbriel-overlay.git
   auto-sync = yes
   ```

2. Синхронизируйте оверлей:

   ```sh
   emerge --sync umbriel-overlay
   ```

   Эта команда получает файлы оверлея.

3. Обе версии имеют `KEYWORDS="~amd64"`. Добавьте точные атомы из таблицы принятой пары в `/etc/portage/package.accept_keywords/umbriel-overlay`, заменив обозначения версий значениями из `current`:

   ```text
   =gui-wm/umbriel-<Umbriel-version> ~amd64
   =gui-libs/xdg-desktop-portal-umbriel-<portal-version> ~amd64
   ```

4. Проверьте разрешение выбранной пары, затем установите её отдельной командой:

   ```sh
   emerge -pv '=gui-wm/umbriel-<Umbriel-version>' '=gui-libs/xdg-desktop-portal-umbriel-<portal-version>'
   emerge '=gui-wm/umbriel-<Umbriel-version>' '=gui-libs/xdg-desktop-portal-umbriel-<portal-version>'
   ```

   Подставляйте версии из одной строки таблицы. Не смешивайте версии из разных пар. У Umbriel флаг `jemalloc` включает соответствующий аллокатор и требует glibc, а `screencast` добавляет runtime-зависимость от portal. У portal флаг `picker` включает сборку приложения выбора источника на основе noctalia-ui и включён по умолчанию. Настройте флаги в `/etc/portage/package.use/`.

### Принятая пара и откат

[Файл `automation/accepted-pairs.json`](automation/accepted-pairs.json) — источник соответствия версий и полных upstream SHA. `current` задаёт пару, принятую в основной ветке. В Draft PR таблица показывает кандидата; он станет принятой парой только после merge.

Umbriel и portal используют версии своих стабильных релизов, например `1.0.0`. Пара для отката может содержать snapshot-версии с меткой времени и суффиксами `_pre` и `_p`. Каждый ebuild закрепляет полный upstream commit SHA.

<!-- accepted-pairs:start -->
| Статус | Версии Umbriel / portal | SHA Umbriel / portal |
| --- | --- | --- |
| Принятая текущая пара | `1.1.0` / `1.1.0` | `612abd99c7713c36c07567bd1126533b5c75dc48` / `dc36ea11c476aff7d25521b1f33c0f47949fcacf` |
| Предыдущая принятая пара | `1.0.0` / `1.0.0` | `7bf60c5823f2bde80ea5878352dd399c1addbd62` / `605ae52badf5895c9c7d9fc577fb152f2aed5896` |
<!-- accepted-pairs:end -->

Оверлей хранит текущую пару (`current`) и предыдущую пару для отката (`previous`). Если версия и SHA пакета не изменились, обе комбинации используют один ebuild.

Для отката синхронизируйте оверлей, выберите обе версии из строки `previous`, разрешите соответствующие `~amd64` атомы и установите пару теми же точными атомами Portage.

## Документация для сопровождающих

- [Релизная автоматизация](docs/AUTOMATION.md): источники, ротация, запуск и восстановление.
- [CI и безопасность](docs/CI_AND_SECURITY.md): проверки, настройки GitHub и принятие PR.
