# Как запустить новую серию

Это инструкция для отдельной репликации на Windows с Ubuntu 24.04 WSL2. Для чтения результата и проверки 12 программ достаточно [команд из README](../README.md). Повторная серия потребует подписки Codex и средств fal. Восемь заявок предыдущей серии стоили 2,640072 USD. Новая цена и доступность модели зависят от сервиса.

## 1. Проверить машину и исходники

Сохраните опубликованное исследование целиком. В инструкциях `DIST` обозначает каталог публикации, `STUDY` обозначает новую рабочую копию на диске Windows, `L` обозначает новый закрытый каталог на диске Linux. Используйте обычного пользователя в WSL. Нужны работающий systemd, доступ к nvidia-smi и запуск `python.exe` из Ubuntu. Понадобятся Git, curl, инструменты сборки, Mesa Vulkan, libvulkan1, libegl-mesa0, libseccomp2 и fonts-dejavu-core. Выполняйте следующие команды из корня публикации в Ubuntu.

```bash
export DIST="$PWD"
python3 -B analysis/verify.py
bash setup/checkout.sh
```

Сценарий checkout предназначен для первой установки и откажется менять существующее дерево. Для установленной среды достаточно сверить дерево и выполнить проверку окружений. Базовый коммит [GigaEvo-Robotics](https://github.com/CognitiveAISystems/GigaEvo-Robotics/tree/a17e222944011e20b37cdd7582ddb680a3fd27e1) дополнен 40 недостающими файлами [GigaEvo Core](https://github.com/FusionBrainLab/gigaevo-core/tree/2fccecc62481b4b9c5d4be9b2f1a6d2cf84769e4) по манифесту. Для каждого файла сверяется SHA-256 сначала с исходным, затем с нормализованным манифестом. В одном примере применяется правило замены локального пути из `scripts/dev/vendor_gigaevo.py`. Итоговое дерево Git должно быть `a4892570d89c844f0f46d1aff04f50b15b3f08a0`.

Установите пакеты Ubuntu по [инструкции установки](INSTALL.md), включая `python3.12-venv`. Сценарий `install-tools.sh --with-codex` устанавливает uv 0.14.0 и Codex CLI 0.178.0 либо сверяет хеши уже установленных файлов. Результат инвентаризации исходной машины находится в [environment.json](../configs/environment.json). Для полной серии требуется доступ к той же модели GPT-6.1 Sol Medium. Команды установки трёх сред и проверки выполняются из исходной публикации.

```bash
bash "$DIST/setup/install-tools.sh" --with-codex
bash "$DIST/setup/install-env.sh"
bash "$DIST/setup/install-env.sh" --check
```

## 2. Создать чистую копию

Укажите новую папку на Windows и новый путь в Linux. В этой оболочке задайте `IMAG_CODEX_HOME`, указывающий на каталог, где Codex уже авторизован. Не копируйте его содержимое в исследование. `new_study.py` копирует только проверенные входы исследования и служебные скрипты. Выходные файлы прежних поисков, программы, квитанции и допуски не переносятся.

```bash
export STUDY="$(dirname "$DIST")/GigaEvo_replica"
export L="$HOME/projects/gigaevo-replica"
WIN_PROFILE="$(cmd.exe /c 'echo %USERPROFILE%' 2>/dev/null | tr -d '\r')"
export IMAG_CODEX_HOME="$(wslpath -u "$WIN_PROFILE")/.codex"
test -f "$IMAG_CODEX_HOME/auth.json" && test ! -e "$L"
python3 -B "$DIST/setup/new_study.py" "$STUDY"
cd "$STUDY"
sudo bash src/docker-local.sh provision "$(id -u)"
sudo bash src/docker-local.sh start "$(id -u)"
export DOCKER_HOST=unix:///run/imagab-docker/docker.sock
export PATH="/var/tmp/imagab-docker-20261219/pkg/usr/bin:$PATH"
mkdir -p -m 700 "$L/provision"
cp configs/image-packages.json "$L/provision/"
python3 src/image.py
cp "$L/provision/image.lock" configs/image.lock
bash src/bootstrap.sh
wslpath -w "$STUDY"
wslpath -w "$L"
```

Сохраните два последних пути для PowerShell. Если используется готовый проверенный образ в локальном демоне, можно взять его `image.lock` вместо сборки. Скрипт bootstrap создаёт собственную инвентаризацию машины. Отсутствие пакета или несовпадение контрольных сумм требует выяснения причины. Любая замена версии должна быть явно отражена в новой регистрации.

## 3. Один ключ за пределами проекта

Откройте PowerShell в каталоге новой рабочей копии. В переменную `$Lab` вставьте путь, который напечатал `wslpath -w "$L"`. В примере имя дистрибутива — Ubuntu. Для доступа к fal используйте [панель ключей](https://fal.ai/dashboard/keys). Настройка запрашивает полное значение скрыто, без аргумента с ключом, и сохраняет его как общие учётные данные Windows под именем `robotics-kling`. При повторной настройке существующая запись заменяется. У процессов того же пользователя Windows есть к ней доступ.

```powershell
$Lab = Read-Host "Путь к каталогу L в Ubuntu для Windows"
python -I -S -B src/fal_broker.py --configure
python -I -S -B src/fal_broker.py --check
```

Первая команда нужна один раз для настройки действующего ключа. Обе обращаются к тарифам без заказа ролика. Для каждого платного запроса брокер заранее создаёт отдельную запись в `%LOCALAPPDATA%\GigaEvo-Imagination-K`. Эта папка не входит в проект. Авторизуйте новую серию в отдельном профиле Windows, если записи об этих идентификаторах уже существуют. Не стирайте активный журнал, чтобы не оплатить одну заявку дважды. При потере связи после отправки используйте тот же каталог и проверяйте идентификатор в истории fal.

## 4. Технические запуски и допуск

Выполните первую техническую сессию в исходной оболочке Ubuntu с установленными переменными.

```bash
bash src/study.sh pilot pilotA
```

Перед каждым из двух технических запусков с видео запустите в PowerShell соответствующий процесс ожидания заявки. Слева в таблице команда запускается первой. Вторая строка выполняется после завершения первой.

| PowerShell | Ubuntu |
|---|---|
| `python -I -S -B src/fal_broker.py --lab $Lab --tag pilotK --wait 3600` | `bash src/study.sh pilot pilotK` |
| `python -I -S -B src/fal_broker.py --lab $Lab --tag pilotToolK --wait 3600` | `bash src/study.sh pilot pilotToolK` |

Каждый технический поиск содержит одну мутацию. Ознакомьтесь с роликами, планами и результатами проверки в `pilot/` и `checks/`. Перед допуском укажите краткое описание фактически наблюдавшихся движений и физических ошибок. Не включайте в него секреты, ссылки с подписями и персональные данные.

```bash
bash src/study.sh prepare
bash src/study.sh verify
read -r -p "Наблюдения по двум видео и стратегиям: " REVIEW
bash src/study.sh admit --review "$REVIEW"
```

## 5. Зачётная серия

В PowerShell запустите ожидание шести видео. Процесс повторяет получение уже принятой заявки при некоторых временных сбоях сети, сохраняя исходный идентификатор.

```powershell
python -I -S -B setup/serve_series.py --lab $Lab --wait 28800
```

В Ubuntu начните 12 поисков. Оставляйте оболочки активными. Дождитесь записи `all_sessions_sealed`, затем экспортируйте данные и проверьте все записи. Команды создания таблиц ниже предназначены для обычной непрерывной серии.

```bash
bash src/study.sh run
bash src/study.sh release --check-media
MS="$HOME/projects/GigaEvo-Robotics/maniskill/bin/python"
"$MS" -B src/dataset.py
"$MS" -B src/results.py
```

Статус выводит `bash src/study.sh status`. Продолжение после подтверждённого технического сбоя выполняют только при остановленном предыдущем процессе. В экспортируемой переменной `RECOVERY_REASON` укажите причину и запустите `bash src/study.sh resume ИДЕНТИФИКАТОР`. Для технического поиска используйте `bash src/study.sh pilot ИДЕНТИФИКАТОР --resume`. Сбой, версия модели и любое изменение бюджета должны попасть в описание новой серии.

Сценарий [recover_tables.py](../analysis/recover_tables.py) относится только к [конкретному прерыванию опубликованной серии](../docs/RECOVERY.md). Он проверяет точные события и не заменяет штатный обработчик произвольного нового эксперимента. Для исходной серии он был использован вместо `src/dataset.py`. Затем выполнены `src/results.py`, `analysis/curate.py`, `analysis/compare.py --write` и `analysis/diagnostics.py --write`. Эти команды не обращаются к моделям.

Для завершения работы отдельной службы Docker используйте `sudo bash src/docker-local.sh stop "$(id -u)"`, когда она свободна. Локальную запись ключа удаляет `cmdkey.exe /delete:robotics-kling` в Windows. Для отзыва ключа на стороне fal используйте панель сервиса.
