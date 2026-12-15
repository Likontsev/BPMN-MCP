# Tasks: объекты и хранилища данных (bpmn-data)

Спецификация: `spec/SPEC-bpmn-data.md`. План и решения: `tasks/plan.md`. Задачи строго по очереди, по одной на запуск `sdd:sdd-implementer`.

Общая проверка для каждой задачи: `.venv\Scripts\python.exe tests\smoke_test.py` заканчивается `RESULT: ALL PASSED`, все прежние проверки на месте, плюс Definition of Done (Correctness, Quality).

## Task 1: Окружение клона и эталонные `.bpmn` до изменений

**Description:** Поставить окружение в клоне по README (`.venv`, `pip install -r requirements.txt`, `npm ci --ignore-scripts` в `layout/`) и зафиксировать, как сервер рисует схемы без данных до любых правок. Эталоны нужны для критерия 5 «JSON без данных даёт тот же `.bpmn`».

**Acceptance criteria:**
- [x] `smoke_test.py` на нетронутом коде (`974192b` и раньше по коду - `ace9294`) даёт `RESULT: ALL PASSED`
- [x] Два прогона дают побайтно одинаковые `.bpmn` для `PURCHASE_RU`, `TWO_POOLS`, `ADVANCED`; если нет - сравнение по нормализованному XML, и способ нормализации записан в `tasks/plan.md`
- [x] Эталоны лежат в `tests/golden/*.bpmn`, а `smoke_test.py` сравнивает с ними свежую отрисовку этих трёх процессов

**Verification:**
- [x] `.venv\Scripts\python.exe tests\smoke_test.py` - `RESULT: ALL PASSED`
- [x] Ручная порча одного эталона даёт падение новой проверки (затем вернуть)

**Dependencies:** None

**Files likely touched:** `tests/smoke_test.py`, `tests/golden/*.bpmn` (новые); `.venv` и `layout/node_modules` не коммитятся

**Estimated scope:** S

## Task 2: Прототип раскладки данных на конвейере сервера

**Description:** До правок формата проверить, что `bpmn-auto-layout` 2.0.0-alpha.2 и доводка сервера справляются с данными. Вручную собрать XML в стиле bpmn-js и прогнать через тот же путь, что `bpmn_render`: `_layout` по исходному XML и по `order_branches`, `reduce_crossings`, выбор варианта, затем `_missing_di` и `bpmn_lint`.

**Acceptance criteria:**
- [x] Прогнаны два XML: (а) простой процесс, где задача в ветке развилки читает `dataObjectReference` и пишет в `dataStoreReference`, плюс раскрытый подпроцесс с собственным объектом данных; (б) пул с двумя дорожками, развилкой, объектом и хранилищем. В обоих есть `property name="__targetRef_placeholder"`, `dataInputAssociation`, `dataOutputAssociation`, `<dataObject>`, `<dataStore>` в `definitions`
- [x] Для каждого XML записано: упал ли конвейер; есть ли `BPMNShape` у каждого `dataObjectReference` / `dataStoreReference` и `BPMNEdge` у каждой связи; что выдал `bpmn_lint`; где хранилище встало относительно пула
- [x] Итог в `tasks/plan.md`, раздел «Результат прототипа»: команды, вывод, решение «идём дальше» или «стоп»

**Verification:**
- [x] Скрипт прототипа и XML лежат во временной папке сессии, в репозиторий не коммитятся; в план попадают команды и выводы
- [x] Открыть результат (б) в HTML-просмотре сервера и посмотреть, что данные видны и стоят рядом с задачей

**Dependencies:** Task 1

**Files likely touched:** `tasks/plan.md`

**Estimated scope:** S

## Checkpoint: Прототип

- [ ] Прототип пройден: данные размещены, конвейер не упал - идём к задаче 3
- [ ] Прототип не пройден - **стоп**, показать пользователю вывод и спросить по Open Question 1 спецификации (другая версия пакета, своя раскладка в Python или отложить модуль)

## Task 3: `dataObject` и связи задач в простом процессе и подпроцессе

**Description:** Формат принимает `{"type": "dataObject", "id", "label"}` на верхнем уровне области и поля задачи `data_inputs` / `data_outputs`; XML получает `dataObjectReference` + `dataObject`, связи внутри задачи и DI. Это первый сквозной срез отрисовки.

**Acceptance criteria:**
- [x] `bpmn_render` простого процесса, где задача внутри ветки развилки читает один объект и пишет в другой, и раскрытого подпроцесса со своим объектом: без ошибок, `warnings` пуст, в `.bpmn` есть `dataObjectReference`, `dataObject`, `property name="__targetRef_placeholder"`, `dataInputAssociation`, `dataOutputAssociation` внутри задачи с id по схеме из плана, у видимых элементов есть DI
- [x] `elements` в ответе считает `dataObjectReference`, `dataInputAssociation`, `dataOutputAssociation`
- [x] Эталоны задачи 1 совпадают: схемы без данных не изменились

**Verification:**
- [x] `smoke_test.py` - `RESULT: ALL PASSED`, новый раздел «data: simple process» среди проверок
- [x] Сначала написан падающий тест, потом код

**Dependencies:** Checkpoint «Прототип» пройден

**Files likely touched:** `vendor/bpmn_assistant/core/schemas.py`, `vendor/bpmn_assistant/services/element_details.py`, `vendor/bpmn_assistant/services/bpmn_process_transformer.py`, `vendor/bpmn_assistant/services/bpmn_xml_generator.py`, `vendor/bpmn_assistant/services/validate_bpmn.py`, `server.py` (`DRAWABLE`), `tests/smoke_test.py`

**Estimated scope:** L по числу файлов, но правки точечные: тип в схеме, пропуск в трансформере, запись в генераторе, допуск в проверке, тип в `DRAWABLE`. Разрезать дальше нельзя без нерабочего промежуточного состояния, где данные молча пропадают из XML

## Task 3b: Патч раскладки - связи данных у подпроцесса

**Description:** Связь данных у самого подпроцесса (`data_inputs` / `data_outputs` на узле `subProcess`) роняет раскладку `bpmn-auto-layout` 2.0.0-alpha.2. Исправить пакет копией с одной правкой по решению из `tasks/plan.md` («Патч `bpmn-auto-layout`»).

**Acceptance criteria:**
- [x] `layout/vendor/bpmn-auto-layout/index.js` - копия `node_modules/bpmn-auto-layout/dist/index.js` с одной правкой в `findContainingArtifactContainers` (владелец связи не считается контейнером своего артефакта); рядом `LICENSE` (MIT, из пакета) и `PATCH.md` (что, зачем, как обновить); `layout.mjs` импортирует копию. Сначала падающий тест
- [x] `bpmn_render` без ошибок и с пустым `warnings` для подпроцесса с `data_inputs` и с `data_outputs` на объект внешней области, раскрытого и свёрнутого (`expanded: false`), с собственным объектом внутри и без; у связей есть `BPMNEdge`, объект стоит вне фигуры подпроцесса
- [x] Проверка в `smoke_test.py`: копия отличается от `node_modules/bpmn-auto-layout/dist/index.js` только описанной правкой (сравнение после замены правки или по diff-хэшу), чтобы обновление пакета не потеряло патч молча. Эталоны задачи 1 совпадают

**Verification:**
- [x] `smoke_test.py` - `RESULT: ALL PASSED`, раздел «data: subprocess links»
- [x] Свежий `npm ci --ignore-scripts` в `layout/` (во временной копии или после удаления `node_modules`) - тесты по-прежнему проходят

**Dependencies:** Task 3

**Files likely touched:** `layout/vendor/bpmn-auto-layout/index.js`, `layout/vendor/bpmn-auto-layout/LICENSE`, `layout/vendor/bpmn-auto-layout/PATCH.md`, `layout/layout.mjs`, `tests/smoke_test.py`

**Estimated scope:** M (одна правка в коде пакета, остальное - копия, лицензия и тесты)

## Task 4: `dataStore`, пулы и дорожки

**Description:** Формат принимает `{"type": "dataStore", "id", "label"}`; XML получает `dataStoreReference` в процессе и `dataStore` в `definitions`. Данные работают в `process` пула с дорожками. Это закрывает критерий 1 спецификации целиком.

**Acceptance criteria:**
- [x] Сценарий критерия 1: пул с дорожками, один `dataObject`, один `dataStore`, задача в ветке развилки читает объект и пишет в хранилище - ответ без ошибок, `warnings` пуст, `dataStore` лежит в `definitions` ровно один раз, `dataStoreReference` в процессе пула, у видимых элементов есть DI
- [x] Два пула, у каждого свои данные: XML верный, id не конфликтуют
- [x] Эталоны задачи 1 совпадают

**Verification:**
- [x] `smoke_test.py` - `RESULT: ALL PASSED`, новый раздел «data: pool with lanes»

**Dependencies:** Task 3

**Files likely touched:** `vendor/bpmn_assistant/services/element_details.py`, `vendor/bpmn_assistant/services/bpmn_xml_generator.py`, `vendor/bpmn_assistant/services/validate_bpmn.py` (`validate_pools`), `server.py` (`DRAWABLE`), `tests/smoke_test.py`

**Estimated scope:** M

## Task 5: Ошибки проверки данных

**Description:** Неверные данные возвращаются понятным текстом ошибки, а не падением и не молчаливой потерей (критерий 4). Ассоциация аннотации с объектом или хранилищем данных отклоняется прямым текстом (отложено, см. план).

**Acceptance criteria:**
- [x] Каждый случай даёт `ToolError` с текстом, где назван id: ссылка `data_inputs` на несуществующий id; `dataObject` внутри ветки; `data_outputs` у события; повтор id (в том числе совпадение с производным id вроде `<id>_object`); ссылка на данные другого пула; ссылка `data_inputs` на задачу, а не на данные
- [x] `association` между `textAnnotation` и `dataObject` / `dataStore` (в обе стороны) даёт `ToolError` с прямым текстом: аннотации к данным пока не поддерживаются, назван id ассоциации (решение в `tasks/plan.md`, «Аннотации к данным - отложены»)
- [x] Эталоны задачи 1 совпадают

**Verification:**
- [x] `smoke_test.py` - `RESULT: ALL PASSED`, по проверке на каждый случай

**Dependencies:** Task 4

**Files likely touched:** `vendor/bpmn_assistant/services/validate_bpmn.py`, `vendor/bpmn_assistant/services/activity_support.py`, `tests/smoke_test.py`

**Estimated scope:** S

## Checkpoint: Отрисовка

- [x] Критерии спецификации 1, 4, 5 выполнены
- [x] `smoke_test.py` - `RESULT: ALL PASSED`

## Task 6: Круговой импорт своих `.json` и `.bpmn`

**Description:** `bpmn_import` читает обратно то, что нарисовал сервер: из `.json` без изменений, из `.bpmn` - объекты, хранилища и поля `data_inputs` / `data_outputs` в простом процессе, в пуле и в раскрытом подпроцессе (критерий 2). У ответа появляется поле `warnings` (пустой список).

**Acceptance criteria:**
- [x] Для схем из задач 3 и 4: `bpmn_import` `.json` возвращает тот же JSON (`==`); `bpmn_import` `.bpmn` возвращает те же объекты, хранилища, `label` и поля связей; повторный `bpmn_render` даёт те же `elements`
- [x] Импорт `.bpmn` с данными в пуле и в подпроцессе больше не падает с «unsupported»
- [x] В ответе `bpmn_import` всегда есть `warnings`; для этих схем он пустой; прежние ключи ответа не изменились

**Verification:**
- [x] `smoke_test.py` - `RESULT: ALL PASSED`, новый раздел «data: round-trip»; прежние фикстуры импортируются как раньше

**Dependencies:** Task 5

**Files likely touched:** `vendor/bpmn_assistant/services/bpmn_json_generator.py`, `vendor/bpmn_assistant/services/element_details.py`, `server.py` (`bpmn_import`), `tests/smoke_test.py`

**Estimated scope:** M

## Task 7: Импорт чужих `.bpmn` и поле `warnings`

**Description:** Файлы из bpmn-js и Camunda Modeler импортируются с данными, а то, что формат не выражает, называется в `warnings` и не валит импорт (критерий 3).

**Acceptance criteria:**
- [x] Новые фикстуры в стиле bpmn-js: `tests/fixtures/data_simple.bpmn` (простой процесс), `tests/fixtures/data_pool_lanes.bpmn` (пул с дорожками). Импорт читает объекты, хранилища и связи задач, `warnings` пуст
- [x] `tests/fixtures/data_unsupported.bpmn` с `dataState`, связью события с данными и `dataInput` процесса: импорт проходит, в `warnings` по одной строке на каждый пропуск (в фикстуре их восемь, среди них три обязательных), в каждой - что пропущено и id; ассоциация аннотации к пропущенному элементу тоже пропущена с записью в `warnings`, а не валит импорт
- [x] Общий цикл по `tests/fixtures/*.bpmn` подхватывает три новые фикстуры и рисует их без предупреждений раскладки

**Verification:**
- [x] `smoke_test.py` - `RESULT: ALL PASSED`

**Dependencies:** Task 6

**Files likely touched:** `vendor/bpmn_assistant/services/bpmn_json_generator.py`, `server.py`, `tests/fixtures/data_*.bpmn` (три новых), `tests/smoke_test.py`

**Estimated scope:** M

## Checkpoint: Импорт

- [x] Критерии спецификации 2, 3 выполнены
- [x] `smoke_test.py` - `RESULT: ALL PASSED`

## Task 8: Линтер, раскладка и HTML-просмотр

**Description:** `bpmn_lint` знает данные и не ругается на наклонные связи с данными, доводка раскладки их не ломает, HTML-просмотр показывает схему (критерий 6).

**Acceptance criteria:**
- [x] `bpmn_lint` на схеме критерия 1 не выдаёт новых замечаний; данные входят в его набор `drawable`; связи с данными не обязаны быть ортогональными
- [x] Наложение из прототипа (раздел «Результат прототипа» в `tasks/plan.md`, схема (а)): `bpmn_lint` / `drawing_problems` замечает связь с данными, которая проходит сквозь чужую фигуру; доводка раскладки переставляет элемент данных на свободное место рядом с задачей, и на схеме критерия 1 такого замечания нет. Сначала падающий тест на этой геометрии
- [x] Сценарий задачи 4 «data: two pools» (`DATA_TWO_POOLS` в `smoke_test.py`): поток сообщений `mf_request` больше не проходит сквозь `c_doc` и `s_db` и не совпадает отрезками со связями данных; линтер замечает такое наложение до доводки. Хранилище вне своего пула допустимо
- [x] `reduce_crossings` проверен на схеме с данными, где есть пересечения потоков, которые он перекладывает: фигуры данных служат препятствиями, конвейер не падает, DI данных цел. Если `count_crossings` меняет выбор варианта из-за связей с данными, это исправлено, иначе в плане записано, что правка не нужна
- [x] HTML схемы критерия 1 открывается в браузере, объект и хранилище видны, ошибок в консоли нет

**Verification:**
- [x] `smoke_test.py` - `RESULT: ALL PASSED`; ручная проверка HTML во встроенном браузере (встроенного браузера у исполнителя не было: headless Edge, скриншот и `--dump-dom`, консоль пуста)

**Dependencies:** Task 7

**Files likely touched:** `bpmn_lint.py`, `layout_polish.py`, `server.py` (вызов доводки, если нужен), `tests/smoke_test.py`

**Estimated scope:** M

## Task 9: Описание формата и README

**Description:** `bpmn_format_guide` и README описывают данные (критерий 7), чтобы Claude писал JSON с данными без подсказок.

**Acceptance criteria:**
- [x] В `bpmn_format_guide` есть раздел о данных с примером JSON: где стоят `dataObject` / `dataStore`, поля `data_inputs` / `data_outputs`, что не поддерживается
- [x] README: «Ограничения» и «Отличия от bpmn-assistant» описывают данные и поле `warnings` у `bpmn_import`; docstring `bpmn_import` обновлён
- [x] Пример JSON из гайда рисуется `bpmn_render` без ошибок (проверка в `smoke_test.py`)

**Verification:**
- [x] `smoke_test.py` - `RESULT: ALL PASSED`

**Dependencies:** Task 8

**Files likely touched:** `vendor/bpmn_assistant/prompts/bpmn_representation.jinja2`, `server.py` (`GUIDE_PREFACE`, docstring), `README.md`, `tests/smoke_test.py`

**Estimated scope:** S

## Checkpoint: Complete

- [x] Все 7 критериев спецификации и Definition of Done выполнены
- [x] Ревью `sdd:sdd-reviewer` по `ace9294..HEAD`; Critical и required закрыты, Optional и Nit исправлены или записаны в Out of Scope
- [x] `spec/SPEC-bpmn-data.md` - `Status: implemented`
- [ ] Спросить пользователя: перенаправить регистрацию сервера `bpmn` на клон и пушить ли в `Likontsev/BPMN-MCP`
