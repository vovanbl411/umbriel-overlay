# Релизная автоматизация

[English version](AUTOMATION.en.md) · [CI и безопасность](CI_AND_SECURITY.md)

## Workflows

| Workflow | Запуск | Назначение |
| --- | --- | --- |
| [CI](../.github/workflows/ci.yml) | Push в `main`, PR в `main` | Тесты автоматизации и сверка принятых пар с ebuild в рабочей копии и таблицами обоих README. |
| [Release watcher](../.github/workflows/release-watcher.yml) | Ежедневно в 06:23 UTC или вручную | Поиск пары-кандидата и вызов Release update. |
| [Release update](../.github/workflows/release-update.yml) | Вызывается Release watcher | Подготовка, проверка и публикация Draft PR. |

Для ручного запуска выберите **Actions → Release watcher → Run workflow**, ветку `main` и при необходимости включите `dry_run`. При открытом automation PR watcher останавливается до обращения к upstream. Если обновлений обоих пакетов нет, Prepare не запускается. Закрытые PR не мешают поиску. Dry-run выполняет discovery и описывает ротацию, не создавая Manifest, artifact и удалённых записей; он не подтверждает проверку кандидата.

## Источники и ротация

[`automation/accepted-pairs.json`](../automation/accepted-pairs.json) хранит соответствие версий полным upstream commit SHA. `current` — пара, принятая в `main`, `previous` — пара для отката. Watcher независимо выбирает максимальные опубликованные стабильные релизы [Umbriel](https://github.com/noctalia-dev/umbriel/releases) и [портала](https://github.com/noctalia-dev/xdg-desktop-portal-umbriel/releases), пропускает draft, prerelease и RC, разрешает lightweight и annotated tags и сверяет `VERSION` по commit. Ошибки discovery и конфликт SHA принятой версии останавливают запуск; более старый релиз не становится кандидатом на downgrade.

Prepare повторно проверяет изменившиеся релизы и сравнивает blob SHA файлов `VERSION`, `flake.lock`, `PACKAGING.md`, `meson.build` и `meson_options.txt` в старом и новом commit. `flake.lock` используется только для анализа изменений. Кандидат может обновить Umbriel, портал или оба компонента. Prepare переносит прежнюю `current` в `previous`, переиспользует неизменившийся ebuild, удаляет ebuild вне этих пар и обновляет таблицы с маркерами в обоих README. Пара становится принятой только после merge. Noctalia обновляется отдельно.

## Подготовка и передача

[`watch_release.py`](../scripts/watch_release.py) ищет релизы через `gh`; [`overlay_policy.py`](../scripts/overlay_policy.py) задаёт политику пар. [`prepare_release.py`](../scripts/prepare_release.py) клонирует точную базу во временную копию без remote, повторно проверяет upstream и выполняет ротацию. Архивы, закреплённые по SHA, загружаются по HTTPS и проверяются на целостность gzip/tar и встроенный commit ID. Prepare вычисляет размер, BLAKE2B и SHA512, создаёт Manifest через `pkgdev`, сверяет их с архивами и сохранёнными записями и запускает `pkgcheck`. На Ubuntu 26.04 используются pkgcore 0.12.51, pkgdev 0.2.19 и pkgcheck 0.10.49 в venv.

Закреплённые образы Portage и stage3 выполняют `vercmp` и `emerge -pv` для обоих точных атомов кандидата без сетевого доступа и GitHub credentials. Prepare проверяет допустимые изменения и формирует `candidate.patch` и `release.json` из проверенного дерева; сгенерированный `metadata/md5-cache/` исключается. Evidence содержит базу, дерево, запуск, попытку, пару, изменения источников, хеши архивов и результат resolver. [`release_handoff.py`](../scripts/release_handoff.py) и [`publish_release.py`](../scripts/publish_release.py) проверяют передачу и публикуют Draft PR. Владелец выполняет merge вручную.

## Восстановление

До повтора изучите лог задания и удалённое состояние. При ошибке Prepare устраните указанную причину и заново запустите watcher: проверенного artifact для публикации нет. После ошибки Publish можно выбрать **Re-run failed jobs** и повторно использовать artifact успешного Prepare из исходной попытки, пока он доступен, а `main` и upstream-идентичность не изменились. Publish снова проверяет ID, digest, запуск и исходную попытку artifact.

Если ветка создана без PR, повтор может использовать её только при совпадении дерева и единственного родителя с проверенным кандидатом. Если соответствующий Draft PR уже открыт, он будет указан без создания дубликата. При изменении базы запустите новый watcher от актуального `main`. Если artifact недоступен, PR или ветка конфликтуют либо результат неизвестен, остановитесь и проверьте ветку, PR и лог; способ восстановления выбирает владелец. Не перезаписывайте и не удаляйте неизвестную ветку.

Проверки, настройки GitHub и порядок принятия описаны в [CI и безопасности](CI_AND_SECURITY.md).
