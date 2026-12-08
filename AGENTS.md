# Инструкции для этого репозитория

## Назначение и границы

Это Gentoo overlay для стабильных релизов Umbriel и `xdg-desktop-portal-umbriel`. Описание принятой пары и работы автоматизации находится в [README.md](README.md) и [README.en.md](README.en.md), соответствие версий и SHA хранится в [automation/accepted-pairs.json](automation/accepted-pairs.json).

При изменениях и ревью руководствоваться [Gentoo Overlay Standard v0.3](https://github.com/vovanbl411/gentoo-overlay-standard/blob/ae8680a9a0c5a32a6e50a46ea6324d96c3993e98/STANDARD.md). Решение владельца и результаты сверки указаны в [записи о принятии стандарта](.github/standard-adoption.md).

Разрешённая область изменений для этой автоматизации:

- `gui-wm/umbriel/` и `gui-libs/xdg-desktop-portal-umbriel/`, включая ebuild и Manifest;
- `automation/accepted-pairs.json`;
- `scripts/`, `tests/`, `.github/workflows/`;
- `README.md`, `README.en.md` и `AGENTS.md`.

Не менять другие оверлеи, пользовательскую конфигурацию, установленную систему или upstream. Не устанавливать пакеты локально. Не выполнять push, merge или реальную публикацию тестового Draft PR. Сохранять ebuild до тех пор, пока ротация не удаляет его как версию вне двух пар в состоянии.

## Источники и версии релизов

- Независимо выбирать максимальную опубликованную стабильную версию в GitHub Releases репозиториев `noctalia-dev/umbriel` и `noctalia-dev/xdg-desktop-portal-umbriel`. Пропускать draft, prerelease и RC.
- Проверять метаданные релиза, разрешать lightweight и annotated tags в полный commit SHA и сверять версию тега с `VERSION` по этому SHA. Все чтения исходников выполнять по закреплённому SHA. Ошибки discovery должны останавливать подготовку с указанием причины.
- Новые ebuild используют версию `X.Y.Z`. Состояние может содержать принятые snapshot-версии для перехода и отката. Исключать downgrade и подтверждать увеличение версии средствами Portage. При конфликте SHA для принятой версии останавливать подготовку. Не перезаписывать ebuild или distfile под прежней версией.
- Переиспользовать ebuild пакета, если его версия и SHA не изменились.
- Сверять зависимости ebuild с Meson dependencies и `umbrielfx`. Явно задавать Meson options для USE-управляемых и необязательных путей, чтобы сборка не зависела от случайно установленных библиотек. Не добавлять USE-флаги без необходимости.
- Сохранять EAPI 8, SLOT 0, KEYWORDS `~amd64` и назначение USE `jemalloc`, `screencast` и `picker`.
- Manifest генерировать в Gentoo container из фактически загруженных distfile архивов.

## Состояние принятых пар

- `automation/accepted-pairs.json` — единственный источник соответствия версий и SHA. Не выводить пары независимо из самых новых ebuild.
- `current` обозначает принятую пару в основной ветке. `previous` содержит предыдущую принятую пару либо `null` до первой ротации.
- В Draft PR обновлять state, ebuilds, Manifest и таблицы в обоих README атомарно. До merge состояние основной ветки остаётся прежним.
- Оба README используют маркеры `accepted-pairs:start` и `accepted-pairs:end`; автоматически менять разрешено только таблицу между ними. Заголовки таблицы локализуются, версии и SHA формируются из одного `automation/accepted-pairs.json`.
- При ротации переносить нынешнюю `current` в `previous`, удалять ebuild вне этих пар и добавлять кандидата. Один и тот же ebuild может входить в обе пары.
- Перед merge проверять совместимость обоих пакетов в одной сессии, в том числе private Wayland-протоколы и IPC. Закреплять зависимость от конкретной версии второго пакета только при подтверждённом требовании upstream. Для отката использовать обе точные версии из `previous`.
- Принятой считать только пару, попавшую в `main` после merge. Не приписывать паре проверки, которых не выполняли.
- Noctalia обновляется отдельно и в автоматизацию Umbriel не входит.

## Автоматизация и безопасность публикации

- Сохранять отдельные prepare и publish jobs. Prepare не получает repository write credentials. Gentoo container не получает GitHub credentials.
- Упаковывать только ограниченный artifact после подготовки и проверок. В publish повторно проверять состав файлов, allowlist diff и исходный base commit. При несовпадении base commit останавливать публикацию.
- Использовать только встроенный `GITHUB_TOKEN` с минимальными правами job. Не добавлять PAT, auto-merge, установку пакетов на целевой системе или действия, которые пишут в upstream.
- Закреплять GitHub Actions по полному commit SHA, container images — по digest.
- При ограничении разрешённых Actions оставлять только `actions/checkout`, `actions/upload-artifact` и `actions/download-artifact`.
- Проверять открытый automation PR до discovery upstream и перед публикацией. Учитывать legacy snapshot PR и релизные PR. При открытом PR завершать запуск без нового кандидата и не переписывать существующий PR.
- При отсутствии обновления завершать запуск без подготовки. `dry_run` не создаёт branch, commit, artifact или PR.
- Discovery отражает изменения `PACKAGING.md`, `meson.build`, `meson_options.txt`, `VERSION` и `flake.lock` обоих проектов. Использовать `flake.lock` только для анализа изменений. Указывать в PR прежние и новые версии и SHA, ссылки на релизы и upstream compare, а также фактически выполненные проверки.
- Комментарии в scripts/workflow писать по-русски, когда они объясняют нетривиальную логику, влияние изменяемых параметров, связанные настройки или security/correctness constraints. Очевидные операции не комментировать.

## Проверка

Локально выполнить:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
git diff --check
```

Тесты должны покрывать чтение пары, каждый сценарий обновления, переход со snapshot на релиз и откат, переиспользование ebuild, фильтрацию релизов, annotated tags, ошибки метаданных и SHA, конфликт версии и SHA, защиту от downgrade, открытый PR, `dry_run`, ротацию, конфликт base commit, artifact и allowlist diff.

В workflow, внутри закреплённого Gentoo container:

- генерировать Manifest из новых или повторно используемых архивов;
- проверять порядок версий средствами Portage;
- запускать `pkgcheck scan --exit` для обоих пакетов;
- запускать `emerge -pv` с точными кандидатными версиями.

`pkgcheck` и `emerge -pv` не подтверждают сборку или работу сессии. Перед merge нужна ручная проверка установленной пары в сессии Umbriel.
