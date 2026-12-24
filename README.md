# golda-utils

Единый **BusyBox-совместимый multicall-бинарник** с реализацией **36 утилит в духе GNU coreutils**, написанный на языке **[Golda](https://github.com/understratum/golda67)** (v1.0.0, без внешних зависимостей, прямое взаимодействие с системными вызовами Linux x86-64 через runtime-интринсики Golda).

## Особенности

- **Один исполняемый файл** (`build/golda-utils`), поддерживающий оба режима BusyBox:
  - **По `argv[0]`** (symlink / hardlink): `ln -s golda-utils ls && ./ls -la`
  - **Подкомандой**: `./golda-utils ls -la`
- Встроенные multicall-команды: `--help`, `--version`, `--list`, `--list-full`, `--install [-s] [DIR]` (создаёт symlink через `/proc/self/exe` или hardlink для всех 36 апплетов).
- **Семантика GNU coreutils**, а не урезанного BusyBox:
  - Поддержка длинных и комбинированных коротких флагов (`-neE`, `-ra`, `--output-delimiter=...`, `--lines=-2`, `--size=+1K`, `--`).
  - Неограниченные буферы ввода для `sort`, `tac`, `uniq`, `cut`, `head -n -K`, `tail -n K` поверх линейного `OwnedBuf` (упакованные байты, 8 байт на слово, явный `free_buf` на всех путях).
  - Устойчивый итеративный bottom-up merge sort в `sort` с поддержкой `-r`, `-n`, `-g`, `-h`, `-f`, `-b`, `-d`, `-i`, `-u`, `-s`, `-c`, `-z`, `-t`, `-k` (включая модификаторы ключей вроде `-k2,2nr`) и безопасным `-o FILE FILE` in-place.
  - Точный POSIX CRC-32 в `cksum`, точная фиксированная десятичная арифметика без float-погрешностей в `seq`, POSIX-классы (`[:alnum:]`, `[:lower:]`, …) и `[c*n]`/`-cs`/`-t` в `tr`, разбор escape-последовательностей `\a \b \c \e \f \n \r \t \v \\ \0NNN \xHH` в `echo -e`, полные символьные и восьмеричные режимы в `chmod`.
  - Точные смещения Linux x86-64 `struct stat` (144 байта; проверены через C `offsetof`: `rdev=40`, а не `36` из комментария в `std_catalog.rs`).

## Список 36 апплетов

| Модуль | Команды |
| --- | --- |
| `src/cmds/trivial.gld` (10) | `true`, `false`, `yes`, `echo`, `pwd`, `basename`, `dirname`, `printenv`, `uname`, `sleep` |
| `src/cmds/text_basic.gld` (8) | `cat`, `head`, `tail`, `wc`, `tee`, `nl`, `cksum`, `seq` |
| `src/cmds/text_proc.gld` (5) | `cut`, `tr`, `uniq`, `tac`, `sort` |
| `src/cmds/fs_ops.gld` (8) | `mkdir`, `rmdir`, `rm`, `ln`, `chmod`, `truncate`, `cp`, `mv` |
| `src/cmds/fs_info.gld` (5) | `readlink`, `ls`, `stat`, `id`, `whoami` |

## Ограничения runtime Golda v1.0.0

При изучении `understratum/golda67` учтены реальные ограничения компилятора и Linux x86-64 runtime:

- `host_chmod` и `host_mkdir` принимают биты прав строго `0..0777` (`0..511`): при запросе `suid`/`sgid`/`sticky` (`> 0777`) утилиты честно возвращают ошибку вместо молчаливого обрезания битов.
- Отсутствуют `utimensat`, `SYS_SYNC` и регистрация обработчиков сигналов — поэтому `touch` и `sync` не включены.
- Нет прямого `stat(2)`: следование по symlink выполняется через цикл `host_lstat` + `host_readlink` с защитой от петель (до 40 переходов, `-ELOOP`).
- `host_truncate` работает по файловому дескриптору (`ftruncate(fd, len)`), поэтому `truncate` сначала открывает файл через `host_open(path, 3)` (`O_WRONLY | O_CREAT`).
- `host_read_dir` принимает 2 аргумента `(fd, buf)`, `host_readlink`/`host_symlink` — 3 аргумента с `AT_FDCWD = -100`, а идентификация реализована через `linux_host_identity`, `linux_host_groups_count` и `linux_host_groups(slots, &mut bytes)`.
- Не используется `utf8_is_valid` (не реализован на x86-64, `E0902`).

## Структура проекта

```text
src/
  main.gld          # BusyBox-диспетчер (argv[0] + подкоманды + --list/--install)
  common.gld        # I/O, errno, парсинг чисел/размеров/режимов, stat/dirent, /etc/{passwd,group}
  buf.gld           # Динамический байтовый буфер поверх линейного OwnedBuf
  cmds/
    trivial.gld     # true, false, yes, echo, pwd, basename, dirname, printenv, uname, sleep
    text_basic.gld  # cat, head, tail, wc, tee, nl, cksum, seq
    text_proc.gld   # cut, tr, uniq, tac, sort
    fs_ops.gld      # mkdir, rmdir, rm, ln, chmod, truncate, cp, mv
    fs_info.gld     # readlink, ls, stat, id, whoami
scripts/
  check_golda.py    # Статический валидатор под правила Golda v1.0.0 и bundle_local_imports
  install_symlinks.sh
tests/
  test_coreutils.py # Дифференциальный набор тестов против GNU coreutils (subcommand + symlink)
.github/workflows/ci.yml
Makefile
```

## Сборка, установка и тестирование

Требуется компилятор `golda` (собирается из [`understratum/golda67`](https://github.com/understratum/golda67) с Rust >= 1.82):

```sh
# 1. Собрать компилятор golda (если ещё не установлен)
git clone --depth 1 https://github.com/understratum/golda67.git /tmp/golda67
cargo build --release --manifest-path /tmp/golda67/Cargo.toml
export PATH="/tmp/golda67/target/release:$PATH"

# 2. Проверить исходники на соответствие правилам Golda
make check

# 3. Собрать единый бинарник build/golda-utils
make build

# 4. Запустить дифференциальные тесты против GNU coreutils
make test

# 5. Установить бинарник и симлинки для всех 36 апплетов
./build/golda-utils --install -s /usr/local/bin
# или через скрипт:
sh scripts/install_symlinks.sh build/golda-utils /usr/local/bin
```

## Статус проверки

В среде разработки отсутствовали `rustc`/`cargo` (>= 1.82) и готовый Linux-бинарник `golda` (у `understratum/golda67` нет релизов для Linux, только Windows-артефакты CI). Поэтому **нативная компиляция через `golda build` в этой песочнице не выполнялась** — её выполняет GitHub Actions workflow `.github/workflows/ci.yml` на `ubuntu-latest`.

Локально выполнено:
- Статическая проверка `python3 scripts/check_golda.py --strict-warnings src/main.gld` (симуляция `bundle_local_imports`, арность всех функций и интринсиков по `src/intrinsic_contracts.rs`/`src/stdlib.rs`, escape-последовательности, уникальность имён, ключевые слова, `OwnedBuf`, `new Struct`, запрещённые вызовы, одновыраженческие `if`-выражения, защита от `E0102`) — **0 ошибок, 0 предупреждений**.
- Проверка логики всех 36 команд из реальных файлов `src/*.gld` через временный механический транслятор Golda -> C11 с шимом системных вызовов Linux и сравнение с **GNU coreutils 9.1**:
  - `python3 tests/test_coreutils.py` — **32 / 32 passed** (оба режима: подкоманда и symlink `argv[0]`).
  - Стресс-прогон под **AddressSanitizer + UndefinedBehaviorSanitizer** (5000 строк `sort -n`, 200 КБ `cksum`/`wc`/`tac`/`head`/`tail`, `ls -lR/-li/-lh`, `stat`/`stat -L`, `chmod -R`, `id -Gn`/`-gn`, `sort -t: -k2,2nr` и `-s -k1,1`) — без ошибок и утечек памяти.
