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

   Подставляйте версии из одной строки таблицы. Не смешивайте версии из разных пар. У Umbriel доступны USE-флаги `jemalloc` и `screencast`; у portal — `picker` (включён по умолчанию). Их настраивают отдельно в `/etc/portage/package.use/`.

### Принятая пара и откат

[Файл `automation/accepted-pairs.json`](automation/accepted-pairs.json) — источник соответствия версий и полных upstream SHA. `current` задаёт пару, принятую в основной ветке. В Draft PR таблица показывает кандидата; он станет принятой парой только после merge.

Umbriel и portal используют версии своих стабильных релизов, например `1.0.0`. Пара для отката может содержать snapshot-версии с меткой времени и суффиксами `_pre` и `_p`. Каждый ebuild закрепляет полный upstream commit SHA.

<!-- accepted-pairs:start -->
| Статус | Версии Umbriel / portal | SHA Umbriel / portal |
| --- | --- | --- |
| Принятая текущая пара | `1.0.0` / `1.0.0` | `7bf60c5823f2bde80ea5878352dd399c1addbd62` / `605ae52badf5895c9c7d9fc577fb152f2aed5896` |
| Предыдущая принятая пара | `0.1.0_pre20261206151007` / `0.1.0_p20261206144525` | `2ef6eb885bdfbce23e16f7294572ab3d02ecb6b9` / `62bb04560bd8a073049259c130533ac8d3126607` |
<!-- accepted-pairs:end -->

Оверлей хранит текущую пару (`current`) и предыдущую пару для отката (`previous`). Если версия и SHA пакета не изменились, обе комбинации используют один ebuild.

Для отката синхронизируйте оверлей, выберите обе версии из строки `previous`, разрешите соответствующие `~amd64` атомы и установите пару теми же точными атомами Portage.

## Сопровождение оверлея

### Как готовится обновление

Workflow [Prepare Umbriel releases](.github/workflows/prepare-umbriel-releases.yml) запускается ежедневно в `06:23 UTC` и вручную для `main` в `vovanbl411/umbriel-overlay`. Точки входа — `scripts/watch_umbriel.py` для поиска, `scripts/prepare_umbriel.py` для ротации и `scripts/umbriel_handoff.py` для передачи кандидата.

1. Проверяет наличие открытого automation PR, включая прежние snapshot PR. Если такой PR открыт, завершает запуск до обращения к upstream.
2. Независимо выбирает максимальную опубликованную стабильную версию в [Umbriel Releases](https://github.com/noctalia-dev/umbriel/releases) и [portal Releases](https://github.com/noctalia-dev/xdg-desktop-portal-umbriel/releases). Пропускает draft, prerelease и RC.
3. Разрешает теги в полные commit SHA и сверяет версии по закреплённым исходникам. Ошибка метаданных или конфликт SHA останавливает запуск. Версии ниже принятых пропускаются.
4. Готовит обновление, если появился новый релиз одного или обоих пакетов. Переносит прежнюю `current` в `previous`, переиспользует ebuild неизменившегося пакета и удаляет версии вне двух комбинаций.
5. В закреплённых образах Gentoo создаёт Manifest из загруженных архивов, проверяет порядок версий средствами Portage, запускает `pkgcheck scan --exit` и `emerge -pv` для точных версий.
6. Publish job получает artifact по ID, сверяет запуск и попытку, проверяет SHA-256 до распаковки, затем сверяет дерево, состояние версий и итоговый diff. Перед созданием ветки она проверяет SHA `main` и отсутствие открытого automation PR. Перед открытием Draft PR она заново сверяет оба ref и проверяет открытые PR.

В PR указаны изменившиеся пакеты, прежние и новые версии и полные SHA обоих пакетов, ссылки на релизы и upstream compare, а также выполненные проверки. При сравнении packaging-файлов учитываются `PACKAGING.md`, `meson.build`, `meson_options.txt`, `VERSION` и `flake.lock`.

Prepare job не получает права записи в репозиторий, Gentoo container не получает GitHub credentials. Автоматизация не устанавливает Umbriel, не собирает пакет, не тестирует сессию, не выполняет merge и не включает auto-merge. `pkgcheck` проверяет ebuild, а `emerge -pv` — разрешение зависимостей.

Ручной запуск принимает `dry_run`. В этом режиме workflow выполняет discovery и показывает план, но не запускает контейнерную проверку и не создаёт artifact, branch, commit или PR. Успешный `dry_run` не подтверждает локальный container prepare.

### Восстановление после сбоя публикации

Откройте summary и лог publish job. В summary видны запрос на создание ветки, подтверждённый SHA ветки, запрос на открытие Draft PR и его номер после подтверждения. Если ответ GitHub потерялся, сначала проверьте открытые PR и ref `automation/umbriel-release-…` в GitHub.

- Если Draft PR уже открыт, проверьте его целевую ветку, head SHA и diff, затем продолжите обычное ревью.
- Если осталась только ветка, заново запустите весь workflow с актуального `main`. При прежней базе можно выбрать **Re-run all jobs**. Workflow заново подготовит кандидата и переиспользует ветку только при совпадении дерева и единственного родительского коммита. Если база или дерево отличаются, владелец сверяет ветку и связанные PR и решает, можно ли удалить устаревшую ветку вручную перед новым запуском.
- Если ветки и PR нет, запустите весь workflow с актуального `main`. **Re-run failed jobs** после ошибки publish оставляет artifact прежней попытки, поэтому проверка остановит повтор.

Distfiles скачиваются из upstream. Workflow публикует только ветку и Draft PR.

### Настройки GitHub

Это инструкции по настройке репозитория.

- Включите GitHub Actions. Если разрешены только выбранные Actions, добавьте `actions/checkout`, `actions/upload-artifact` и `actions/download-artifact` с SHA из `uses:` в workflow. GitHub сравнивает закреплённый SHA с allowlist; см. [настройки разрешённых Actions](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository).
- В **Settings → Actions → General → Workflow permissions** оставьте минимальные разрешения `GITHUB_TOKEN` по умолчанию и включите **Allow GitHub Actions to create and approve pull requests**, иначе publish job не сможет создать Draft PR. В workflow prepare имеет `contents: read` и `pull-requests: read`, publish — `contents: write` и `pull-requests: write`.
- Для основной ветки задайте required check **Python unit tests** из workflow [Python unit tests](.github/workflows/ci.yml), источник — GitHub Actions. Требуйте, чтобы ветка PR была актуальна перед merge.
- Перед merge вручную установите и проверьте пару в сессии Umbriel: запуск, ввод, вывод изображения, Noctalia при необходимости, демонстрацию экрана и picker портала.

PR, созданный с помощью `GITHUB_TOKEN`, может поставить запуск `pull_request` workflow в состояние ожидания. После проверки изменений пользователь с правом записи должен вручную выбрать **Approve workflows to run**. Это описано в [документации GitHub о запуске workflow из workflow](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow). PAT, GitHub App и `pull_request_target` для обхода подтверждения не используются.

### Повтор контейнерной проверки

Подготовьте отдельную чистую копию overlay, в которой `accepted-pairs.json`, ebuild и Manifest уже содержат пару-кандидата и fallback-пару. Из корня репозитория выполните:

```sh
set -eu
GENTOO_PORTAGE_IMAGE='gentoo/portage@sha256:ce69e5b771bfe9404731e846b835346c34f2c82817ac3626f13af198689a1961'
GENTOO_STAGE3_IMAGE='gentoo/stage3@sha256:d8536e52677e3efe4caf048ca588bc685bc2d24d7fdfc882de1cdc6d38c81d96'
OVERLAY_DIR="$(mktemp -d)"
CONTAINER_NAME='umbriel-portage-check'
trap 'docker rm -f "$CONTAINER_NAME" >/dev/null 2>&1 || true; rm -rf "$OVERLAY_DIR"' EXIT

mkdir -p "$OVERLAY_DIR/gui-wm" "$OVERLAY_DIR/gui-libs"
cp -a automation metadata profiles scripts "$OVERLAY_DIR/"
cp -a gui-wm/umbriel "$OVERLAY_DIR/gui-wm/"
cp -a gui-libs/xdg-desktop-portal-umbriel "$OVERLAY_DIR/gui-libs/"
docker create --name "$CONTAINER_NAME" "$GENTOO_PORTAGE_IMAGE" /bin/true
docker run --rm --volumes-from "$CONTAINER_NAME" \
  --mount "type=bind,src=$OVERLAY_DIR,dst=/overlay" \
  --env OVERLAY_UID="$(id -u)" --env OVERLAY_GID="$(id -g)" \
  "$GENTOO_STAGE3_IMAGE" /bin/bash -e -c '
    mkdir -p /etc/portage/repos.conf
    printf "[umbriel-overlay]\nlocation = /overlay\nmasters = gentoo\nauto-sync = no\n" > /etc/portage/repos.conf/umbriel-overlay.conf
    printf "[gentoo]\nlocation = /var/db/repos/gentoo\nauto-sync = no\n" > /etc/portage/repos.conf/gentoo.conf
    emerge --oneshot dev-util/pkgcheck
    PYTHONPATH=/overlay/scripts python3 /overlay/scripts/gentoo_validate.py
    chown -R "$OVERLAY_UID:$OVERLAY_GID" /overlay
  '
```

Digest образов задаются в `.github/workflows/prepare-umbriel-releases.yml`. Меняйте их только согласованно и повторяйте полный набор проверок. В `scripts/gentoo_validate.py` находятся временные keyword и USE overrides для resolver; меняйте их только по новому выводу `emerge -pv`, затем повторите контейнерную проверку. Не запускайте `--autounmask`.

### Ручная проверка и границы результатов

Перед merge проверьте оба пакета-кандидата в одной сессии Umbriel, даже если изменился только один. Проверьте запуск, вывод изображения, ввод, демонстрацию экрана и picker, InputCapture и GlobalShortcuts. Портал использует private Wayland-протоколы и IPC композитора, поэтому по номерам версий совместимость определить нельзя.

В новых ebuild автоматизация заменяет только закреплённый SHA. При ревью сверьте изменения packaging-файлов с зависимостями и параметрами сборки в ebuild.

CI запускает Python-тесты. Контейнер проверяет ebuild, Manifest и разрешение зависимостей. Сборку пакетов и работу сессии проверяют отдельно. Фиксируйте результаты контейнерной проверки и проверки artifact отдельно от GitHub `dry_run`, который проверяет только discovery. Noctalia обновляется отдельно.
