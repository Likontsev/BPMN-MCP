# Implementation Plan: объекты и хранилища данных (bpmn-data)

Source spec: `spec/SPEC-bpmn-data.md`

## Overview

Сервер учится рисовать, проверять и импортировать `dataObject`, `dataStore` и связи задач с ними (`data_inputs`, `data_outputs`). Самый большой риск - раскладка, поэтому первым идёт прототип на настоящем конвейере сервера. Остальные задачи идут срезами по элементам: объект данных в простом процессе, хранилище в пуле, ошибки проверки, импорт своих файлов, импорт чужих файлов с `warnings`, линтер, описание формата.

## Architecture Decisions

- **Id в XML.** JSON-id становится id видимого элемента: `<dataObjectReference id="<id>">`, `<dataStoreReference id="<id>">`. Невидимые элементы получают производные id: `<dataObject id="<id>_object">`, `<dataStore id="<id>_store">`, свойство задачи `<property id="<task>_data_target" name="__targetRef_placeholder">`, связи `<task>_in_<id>` и `<task>_out_<id>`. Производные id резервируются при проверке, как `eventDef_<id>` сейчас; совпадение с id пользователя - ошибка проверки.
- **Импорт обратно.** JSON-id - id `dataObjectReference` / `dataStoreReference`; `label` - его `name`, а если его нет, `name` у `dataObject` / `dataStore`. `data_inputs` берутся из `sourceRef` у `dataInputAssociation`, `data_outputs` - из `targetRef` у `dataOutputAssociation`. Порядок - как в файле. Чужие id невидимых элементов не сохраняются: при повторной отрисовке они станут производными.
- **Где живут данные.** `dataObject` и `dataStore` - элементы верхнего уровня области, как `textAnnotation`: трансформер их пропускает, XML-генератор пишет их после узлов. `<dataStore>` уходит в `definitions` по образцу `write_event_details`; `_create_pools_xml` уже переносит такие определения из процесса пула в общий `definitions` с дедупликацией по id.
- **Поля задачи.** `data_inputs` и `data_outputs` трансформер копирует явно (рядом с `lane_id`), в `DETAIL_FIELDS` их не добавлять: проверка `validate_element` отклоняет поля из этого списка у не-событий.
- **Аннотации к данным.** В `validate_associations` id объектов и хранилищ считаются допустимыми концами. Правило «хотя бы один конец - аннотация» остаётся: ассоциаций задача-данные в формате нет, для этого есть `data_inputs` / `data_outputs`.
- **Поле `warnings` у `bpmn_import`.** Есть всегда, список строк, пустой, если пропусков нет. Для `.json` всегда пустой. Это добавление поля, прежние ключи ответа не меняются.
- **Раскрытый подпроцесс.** Данные внутри него - его собственная область, как аннотации сейчас. Отрисовка проверяется в задаче 3, импорт в задаче 7.
- **Эталоны схем без данных.** `tests/golden/purchase_ru.bpmn`, `two_pools.bpmn`, `advanced.bpmn` сняты с кода `ace9294` (задача 1). Отрисовка детерминирована: два прогона `smoke_test.py` в разные папки дали побайтно одинаковые `.bpmn`, поэтому нормализация XML не нужна. `smoke_test.py` сравнивает свежий `.bpmn` с эталоном побайтно, только у эталона перед сравнением `\r\n` заменяется на `\n`: сервер пишет LF, а при `* text=auto` и `core.autocrlf=true` checkout отдаёт эталон с CRLF. Эталоны не перезаписывать: расхождение значит, что схема без данных изменилась (критерий 5).
- **Патч `bpmn-auto-layout`.** Связь данных у самого подпроцесса роняет раскладку пакета (`LayoutError: No collision-free artifact position could be found`): `findContainingArtifactContainers` (`dist/index.js`, около стр.3440) не исключает владельца связи и считает подпроцесс контейнером его собственного артефакта. По решению пользователя (2026-12-15) пакет патчится копией: `layout/vendor/bpmn-auto-layout/index.js` - это `dist/index.js` версии 2.0.0-alpha.2 с одной правкой: владелец связи не считается контейнером своего объекта или хранилища данных (для аннотаций поведение пакета не меняется, иначе сдвинулись бы схемы без данных, критерий 5). Рядом `LICENSE` (MIT), `PATCH.md` (что и зачем изменено, как обновить) и `package.json` с `"type": "module"` (без него копия не грузится на Node 18 без автоопределения модулей). `layout.mjs` импортирует копию; `bpmn-moddle` и `min-dash` по-прежнему из `node_modules`. `patch-package` не подходит: README ставит пакеты с `npm ci --ignore-scripts`, и postinstall не выполнится. Тест сверяет копию с `node_modules/bpmn-auto-layout/dist/index.js`: отличие только в описанной правке.
- **Задачи идут строго по очереди.** Почти все трогают одни и те же файлы `vendor/bpmn_assistant/services/*`, поэтому один запуск `sdd:sdd-implementer` за раз, без параллельных worktree.

## Dependency Graph

```mermaid
flowchart LR
  t1["1 окружение и эталоны"] --> t2["2 прототип раскладки"]
  t2 --> t3["3 dataObject и связи"]
  t3 --> t3b["3b патч раскладки: связи подпроцесса"]
  t3b --> t4["4 dataStore и пулы"]
  t4 --> t5["5 ошибки проверки"]
  t5 --> t6["6 импорт своих файлов"]
  t6 --> t7["7 импорт чужих файлов, warnings"]
  t7 --> t8["8 линтер и просмотр"]
  t8 --> t9["9 описание формата и README"]
```

## Task List

Подробности, критерии приёмки и проверки - в `tasks/todo.md`.

### Phase 1: Риск раскладки
- [x] Task 1: Окружение клона и эталонные `.bpmn` до изменений
- [x] Task 2: Прототип раскладки данных на конвейере сервера

### Checkpoint: Прототип
- [x] Все данные из прототипа получили `BPMNShape` / `BPMNEdge`, конвейер не упал
- [x] Если нет - стоп, вопрос пользователю по Open Question 1 спецификации; задачи 3-9 ждут решения (не понадобилось; наложение данных над задачей отдано в задачу 8 по решению пользователя)

### Phase 2: Отрисовка
- [x] Task 3: `dataObject` и связи задач в простом процессе и подпроцессе (связи у самого подпроцесса - задача 3b)
- [x] Task 3b: Патч раскладки - связи данных у подпроцесса
- [x] Task 4: `dataStore`, пулы и дорожки
- [ ] Task 5: Ошибки проверки данных

### Checkpoint: Отрисовка
- [ ] Критерии спецификации 1, 4, 5 выполнены, `smoke_test.py` - `RESULT: ALL PASSED`

### Phase 3: Импорт
- [ ] Task 6: Круговой импорт своих `.json` и `.bpmn`
- [ ] Task 7: Импорт чужих `.bpmn` и поле `warnings`

### Checkpoint: Импорт
- [ ] Критерии спецификации 2, 3 выполнены, `smoke_test.py` - `RESULT: ALL PASSED`

### Phase 4: Доводка
- [ ] Task 8: Линтер, раскладка и HTML-просмотр
- [ ] Task 9: Описание формата и README

### Checkpoint: Complete
- [ ] Все 7 критериев спецификации выполнены, Definition of Done выполнен
- [ ] Ревью `sdd:sdd-reviewer` по диффу `ace9294..HEAD`, Critical и required закрыты
- [ ] `spec/SPEC-bpmn-data.md` - `Status: implemented`
- [ ] Спросить пользователя: перенаправить регистрацию сервера `bpmn` на клон (нужно модулю `process-spec`) и пушить ли в `Likontsev/BPMN-MCP`

## Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| `bpmn-auto-layout` 2.0.0-alpha.2 не размещает связи задач с данными или падает с `ARTIFACT_PLACEMENT_FAILED` | High | Задача 2 до любых правок формата; при неудаче стоп и решение пользователя |
| Хранилище, вынесенное за пул, ломает `reduce_crossings` (`legal`, `pool_of`) | Med | Прототип гоняет весь конвейер, а не только `layout.mjs` |
| Новые рёбра меняют выбор варианта раскладки у старых схем | Med | Эталонные `.bpmn` из задачи 1; схемы без данных сравниваются побайтно |
| Раскладка недетерминирована, и эталоны нельзя сравнивать побайтно | Low | Задача 1 сначала проверяет, что два прогона дают одинаковый файл; если нет - сравнение по нормализованному XML |
| Импорт чужого файла падает целиком из-за ссылки на пропущенный элемент | Med | Пропуски идут в `warnings`, ассоциации к пропущенным элементам тоже пропускаются с записью в `warnings` |

## Результат прототипа

Задача 2, 2026-12-15. Код сервера не менялся. Скрипт и XML лежали во временной папке сессии и в репозиторий не попали.

**Что прогоняли.** Два XML без DI в том виде, в каком их выдаёт `BpmnXmlGenerator` перед раскладкой. Основу снял генератор с JSON без данных, данные дописаны вручную в стиле bpmn-js, id по схеме выше:
- (а) `Process_1`: развилка `check_needed`, в ветке «Да» `userTask review` читает `request_doc` (`dataObjectReference` + `dataObject request_doc_object`) и пишет в `registry` (`dataStoreReference`, `dataStore registry_store` в `definitions`). У задачи есть `property review_data_target name="__targetRef_placeholder"`, `dataInputAssociation review_in_request_doc` и `dataOutputAssociation review_out_registry`. Раскрытый подпроцесс `prepare`: `task draft` пишет в собственный `draft_doc` (`draft_out_draft_doc`).
- (б) пул `company` с дорожками `clerk` и `manager` и развилкой `big`. `userTask approve` в ветке «Да» (дорожка `manager`) читает `request_doc` и пишет в `registry`. Набор элементов данных тот же, что в (а).

Скрипт импортирует `server`, `layout_polish` и `bpmn_lint` и повторяет цикл `bpmn_render` дословно: `lint(raw, check_di=False)`, затем `_layout` по исходному XML и по `order_branches`, `reduce_crossings`, `count_crossings`, выбор варианта, `_missing_di`, предупреждения `drawing_problems`. После этого он отдельно проверяет DI данных, потому что их нет в `DRAWABLE`, и вызывает `lint(laid)` и `build_viewer_html`.

```
.venv/Scripts/python.exe <scratchpad>/proto-data/proto.py <scratchpad>/proto-data/proto_a.xml <scratchpad>/proto-data/proto_b.xml
msedge --headless=new --screenshot=proto_b.png file:///<scratchpad>/proto-data/proto_b.html   # и --dump-dom
```

**(а) простой процесс и подпроцесс**
- Конвейер не упал. Раскладка дала `warnings: []`, `ARTIFACT_PLACEMENT_FAILED` не было. Оба варианта раскладки построены, пересечений 0, выбран вариант 0.
- DI полный: `BPMNShape` есть у `request_doc`, `registry` и `draft_doc`, `BPMNEdge` - у `review_in_request_doc`, `review_out_registry` и `draft_out_draft_doc`. Предупреждения, которые вернул бы `bpmn_render`, пусты.
- `lint` до раскладки и `lint(laid)` с `check_di=True` выдали `[]`, `drawing_problems` тоже `[]`. `naming_problems` дал 3 совета по именам событий (`sp_start`, `sp_end`, `end`), к данным они не относятся.
- `draft_doc` стоит внутри `prepare`, под `draft`, с зазором 20px.
- **Дефект раскладки.** У `review` снизу идёт ветка «Нет», по бокам - потоки, поэтому пакет поставил оба артефакта сверху: `registry` (391,140,50,50) в 20px от задачи, `request_doc` (398,80,36,50) над ним. Ребро `review_in_request_doc` (416,130)-(416,210) проходит сквозь фигуру хранилища, а его участок 190-210 совпадает с `review_out_registry`. На скриншоте это выглядит как цепочка «Заявка - Реестр - Проверить заявку», подпись «Реестр заявок» наезжает на фигуру. `lint`, `drawing_problems` и `count_crossings` этого не видят.

**(б) пул с дорожками**
- Конвейер не упал, `warnings: []`, пересечений 0, выбран вариант 0.
- DI полный: `BPMNShape` у `request_doc` и `registry`, `BPMNEdge` у `approve_in_request_doc` и `approve_out_registry`.
- `lint(laid)`, `drawing_problems` и `naming_problems` выдали `[]`.
- **Хранилище стоит внутри пула**, в дорожке `manager`, слева от `approve` (566,415,50,50), с зазором 20px. Объект `request_doc` стоит под задачей (668,500,36,50), тоже в `manager`, до нижней границы пула 10px. Пересечений с фигурами и рёбрами нет.
- HTML собран через `build_viewer_html`. Встроенного браузера (`mcp__Claude_Browser__*`) у исполнителя не было, поэтому файл открыт в локальном headless Edge. На скриншоте хранилище «Реестр заявок» видно слева от «Согласовать», «Заявка» - под задачей, обе связи пунктирные и короткие. Строка статуса пустая, то есть bpmn-js импортировал схему без предупреждений, а в DOM есть фигуры `request_doc` и `registry`. В (а) так же видны все три фигуры данных и дефект, описанный выше.

**Что не проверено.** `reduce_crossings` на данных не упал, но и ничего не перерисовал: пересечений не было ни в одном варианте. Ветка с `candidates` и `legal`, где фигуры данных служат препятствиями, не выполнялась. Риск «хранилище за пулом ломает `pool_of`» тоже не возник, потому что пакет поставил хранилище внутрь пула. `_counts` и `_missing_di` данные пока не видят: их нет в `DRAWABLE`, это работа задачи 3.

**Решение: идём дальше к задаче 3.** Критерий чекпоинта выполнен: все данные получили `BPMNShape` / `BPMNEdge`, конвейер не упал, линтер чист. Связь сквозь хранилище, когда у задачи свободна только одна сторона, - дефект качества раскладки, а не отказ. Его разбирает задача 8 (раскладка и просмотр) или пользователь решает отдельно.

## Open Questions

- Нет новых. Open Question 1 спецификации решается на чекпоинте прототипа, только если прототип не пройдёт.
