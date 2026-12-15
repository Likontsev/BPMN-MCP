# Spec Delta: объекты и хранилища данных (bpmn-data) - V1

Status: implemented

Модуль `bpmn-data` из карты SOP V2 (`Likontsev/SDD`, `spec/capability-map.md`). От него зависит модуль `process-spec`: SOP берёт входные и выходные документы процесса из объектов данных модели.

## Objective

Сейчас JSON-формат сервера не знает объектов данных (Data Object) и хранилищ данных (Data Store). `bpmn_render` не может их нарисовать, а `bpmn_import` чужого `.bpmn` теряет их молча (простой процесс) или падает целиком (пул, подпроцесс). После изменения сервер рисует, проверяет и импортирует объекты и хранилища данных и их связи с задачами, а то, что импорт всё-таки не может прочитать, называет в ответе, а не теряет молча.

Пользователь - Claude в Claude Code или Claude Desktop, который пишет JSON процесса, и человек, который открывает `.bpmn` в редакторе. Косвенно - скилл `sdd:SOP`: ему нужны документы процесса для раздела 7 SOP «Входные данные и документы».

## Assumptions

1. Связи с данными задаются полями задачи `data_inputs` и `data_outputs` (списки id), а не отдельными элементами-ассоциациями: в XML `dataInputAssociation` и `dataOutputAssociation` - дети задачи, а задачи бывают внутри веток, где артефакты сейчас запрещены.
2. Сами объекты и хранилища - элементы верхнего уровня своей области (процесс, процесс пула, раскрытый подпроцесс), как `textAnnotation`. В ветках их нет.
3. Связи бывают только у задач (8 типов `TaskType`) и у подпроцесса. У событий связей с данными в V1 нет.
4. В XML запись идёт в стиле bpmn-js и Camunda Modeler: у `dataObjectReference` соседний `<dataObject>`, у `dataStoreReference` - `<dataStore>` в `definitions`, у `dataInputAssociation` цель - `<property name="__targetRef_placeholder">` задачи.
5. Раскладку делает тот же `bpmn-auto-layout` 2.0.0-alpha.2: по его исходнику он знает `DataObjectReference`, `DataStoreReference` и `DataAssociation`. Это не проверено на практике, поэтому первая задача плана - прототип. Прототип и задача 3 показали ошибку пакета: связь данных у самого подпроцесса роняет раскладку (`findContainingArtifactContainers` считает подпроцесс контейнером его собственного артефакта). По решению пользователя пакет патчится, правка касается только объектов и хранилищ данных, аннотации раскладываются как раньше: исправленная копия `dist/index.js` лежит в `layout/vendor/bpmn-auto-layout/` с лицензией MIT и описанием правки, `layout.mjs` импортирует её; зависимости пакета (`bpmn-moddle`, `min-dash`) по-прежнему ставит `npm ci`.
6. Формат обратно совместим: любой JSON, который сервер принимал до изменения, рисуется так же.
7. Работа идёт в клоне `Likontsev/BPMN-MCP` на ветке `main`. Установленная копия сервера в `Documents\etc\bpmn-mcp` не меняется.

## Current Behavior

- Формат (`vendor/bpmn_assistant/core/schemas.py`, `prompts/bpmn_representation.jinja2`): узлы потока, `textAnnotation`, `association` (один конец обязательно аннотация), пулы и дорожки. Данных нет.
- `bpmn_import` чужого `.bpmn` (`services/bpmn_json_generator.py`): в простом процессе `dataObjectReference`, `dataStoreReference` и дети задачи `dataInputAssociation` / `dataOutputAssociation` пропадают без сообщения; в пуле и в подпроцессе импорт падает с «unsupported BPMN elements». Поля `warnings` в ответе нет.
- `bpmn_render` требует DI у всех типов из `DRAWABLE` (`server.py`); данных там нет.

## New Behavior

Формат JSON:

```json
{"type": "dataObject", "id": "refund_form", "label": "Заявка на возврат"}
{"type": "dataStore",  "id": "crm",         "label": "CRM"}
{"type": "userTask", "id": "review_request", "label": "Рассмотреть заявку",
 "data_inputs": ["refund_form"], "data_outputs": ["crm"]}
```

- `dataObject` и `dataStore` стоят на верхнем уровне области рядом с узлами потока; в пуле - в `process` пула. `label` обязателен.
- `data_inputs` и `data_outputs` - необязательные поля задачи и подпроцесса; каждый id указывает на `dataObject` или `dataStore` той же области (для пула - того же пула).
- XML: `dataObject` → `<dataObjectReference>` + `<dataObject>`; `dataStore` → `<dataStoreReference>` + `<dataStore>` в `definitions`; связи → `<dataInputAssociation>` / `<dataOutputAssociation>` внутри задачи. У всех видимых элементов есть DI.
- `bpmn_import`:
  - `.json` сервера читается без потерь, как сейчас;
  - чужой `.bpmn`: объекты, хранилища и связи задач читаются в описанный формат в простом процессе, в пуле и в раскрытом подпроцессе;
  - всё из данных, что формат не выражает (связи событий, `dataInput`/`dataOutput` процесса, `dataState`, коллекции, связь с элементом другой области), импорт не теряет молча: в ответе появляется поле `warnings` со списком «что пропущено и где». Импорт при этом не падает.
- `bpmn_format_guide` описывает данные с примером. README обновлён: «Ограничения», «Отличия от bpmn-assistant».

## Success Criteria

1. `bpmn_render` процесса с пулом и дорожками, где есть один `dataObject` и один `dataStore`, а задача в ветке развилки читает объект и пишет в хранилище: ответ без ошибок, `warnings` пуст; в `.bpmn` есть `dataObjectReference` + `dataObject`, `dataStoreReference` + `dataStore` в `definitions`, `dataInputAssociation` и `dataOutputAssociation` внутри задачи, у всех видимых элементов есть `BPMNShape` / `BPMNEdge`; `elements` в ответе считает новые типы.
2. Round-trip: `bpmn_import` получившегося `.json` возвращает тот же JSON (`==`); `bpmn_import` получившегося `.bpmn` возвращает процесс с теми же объектами, хранилищами и полями `data_inputs` / `data_outputs`, а повторный `bpmn_render` даёт те же `elements`.
3. Импорт двух новых фикстур в стиле bpmn-js (простой процесс и пул с дорожками, в обеих объекты, хранилища и связи задач): данные прочитаны, `warnings` пуст. Импорт третьей фикстуры с `dataState`, связью события и `dataInput` процесса: процесс прочитан, в `warnings` названы все три пропуска с id.
4. Ошибки проверки возвращаются понятным текстом, а не падением: ссылка `data_inputs` на несуществующий id; `dataObject` внутри ветки; `data_outputs` у события; повтор id; ссылка на данные другого пула.
5. Обратная совместимость: `tests/smoke_test.py` заканчивается `RESULT: ALL PASSED`, все прежние фикстуры импортируются как раньше, а JSON без данных даёт тот же `.bpmn`, что до изменения.
6. `bpmn_lint` не выдаёт новых замечаний оформления на данных из критерия 1 (связи с данными не обязаны быть ортогональными, как ненаправленные ассоциации), а HTML-просмотр открывает такую схему. Ни связь с данными, ни поток сообщений не проходит сквозь фигуру данных: если раскладка поставила элемент данных на пути чужого ребра (прототип: задача в ветке с двумя элементами данных; задача 4: поток сообщений между двумя пулами сквозь объект и хранилище), линтер это замечает, а доводка раскладки отодвигает элемент на свободное место. Хранилище вне своего пула допустимо.
7. `bpmn_format_guide` содержит раздел о данных с примером; README описывает поддержку и ограничения.

## Boundaries

- Всегда: прогонять `tests/smoke_test.py` перед коммитом; сохранять обратную совместимость формата; называть пропущенное при импорте в `warnings`, а не терять молча.
- Сначала спросить: менять версию `bpmn-auto-layout` или добавлять зависимости; менять патч пакета сверх исправления связей подпроцесса (одобрено пользователем 2026-12-15); писать свою раскладку данных вместо пакета; перенаправлять регистрацию MCP-сервера `bpmn` в Claude Code на клон; пушить в `Likontsev/BPMN-MCP`.
- Никогда: менять установленную копию в `Documents\etc\bpmn-mcp`; ломать существующие JSON и фикстуры; молча отбрасывать данные при импорте.

## Diagrams

### Context

```mermaid
flowchart LR
  claude["Claude (JSON процесса)"] -->|"bpmn_render, bpmn_import"| server["server.py"]
  server -->|"проверка, JSON в XML, XML в JSON"| vendor["vendor/bpmn_assistant"]
  server -->|"XML через stdin"| layout["layout/layout.mjs (bpmn-auto-layout)"]
  server -->|"пишет .bpmn, .json, .html"| files[("папка схемы")]
  human["Человек"] -->|"открывает .bpmn, .html"| files
  sop["скилл sdd:SOP"] -->|"читает .json: объекты данных"| files
```

Новое: данные проходят через все три стрелки сервера и доходят до SOP через `.json`.

### Отрисовка с данными

```mermaid
sequenceDiagram
  participant C as Claude
  participant S as server.py
  participant V as vendor (проверка, XML)
  participant L as layout.mjs
  C->>S: bpmn_render(process с dataObject, dataStore, data_inputs)
  S->>V: проверить и собрать XML
  alt ошибка формата (нет id, данные в ветке, связь у события)
    V-->>S: ValueError
    S-->>C: ToolError с текстом ошибки
  else формат верный
    V-->>S: XML с dataObjectReference, dataStoreReference, связями
    S->>L: раскладка
    alt пакет не смог разместить данные
      L-->>S: код выхода не 0
      S-->>C: ToolError "Auto-layout failed"
    else раскладка готова
      L-->>S: XML с DI
      S->>S: reduce_crossings, place_data (данные с чужих рёбер)
      S->>S: bpmn_lint, drawing_problems
      S-->>C: файлы, elements, warnings (в том числе "drawing: ...")
    end
  end
```

### Импорт чужого .bpmn

```mermaid
sequenceDiagram
  participant C as Claude
  participant S as server.py
  participant J as bpmn_json_generator
  C->>S: bpmn_import(путь к .bpmn)
  S->>J: XML в JSON
  J->>J: узлы, потоки, объекты, хранилища, связи задач
  opt есть то, что формат не выражает
    J->>J: записать в warnings: что и где
  end
  J-->>S: process, warnings
  S-->>C: path, source, process, warnings
```

### Модель JSON

```mermaid
classDiagram
  class Task {
    type
    id
    label
    lane_id
    data_inputs: id[]
    data_outputs: id[]
  }
  class DataObject {
    type = "dataObject"
    id
    label
  }
  class DataStore {
    type = "dataStore"
    id
    label
  }
  class SubProcess {
    type = "subProcess"
    id
    label
    process
    data_inputs: id[]
    data_outputs: id[]
  }
  Task --> DataObject : data_inputs / data_outputs
  Task --> DataStore : data_inputs / data_outputs
  SubProcess --> DataObject : data_inputs / data_outputs
  SubProcess --> DataStore : data_inputs / data_outputs
```

Ссылки идут только на данные той же области; у подпроцесса это область, где он стоит, а его задачи ссылаются на данные внутри него.

### Поток данных и граница доверия

```mermaid
flowchart LR
  subgraph untrusted["Недоверенная зона: файл из чужого редактора"]
    file[("чужой .bpmn")]
  end
  subgraph server["Сервер bpmn (локально)"]
    parse["bpmn_json_generator: ET.fromstring (без внешних сущностей)"]
    skip["_skip_unsupported_data, _skip_data_links: пропуски в warnings, имена в кавычках, до 80 символов"]
    out["ответ bpmn_import: process, warnings"]
  end
  subgraph llm["Контекст Claude"]
    ctx["JSON процесса и строки warnings"]
  end
  file -->|"путь от пользователя"| parse
  parse --> skip --> out
  out -->|"тексты из файла: label, имена в warnings"| ctx
```

Тексты из чужого файла (метки элементов и имена в `warnings`) попадают в контекст модели как данные, а не как инструкции; имена в `warnings` выводятся в кавычках и обрезаются до 80 символов. Канал меток `label` существовал и до изменения.

## Business Processes (BPMN)

None: модуль меняет формат инструмента рисования, сам он не автоматизирует и не меняет ни одного бизнес-процесса.

## Commands

```
Установка:  python -m venv .venv
            .venv\Scripts\python.exe -m pip install -r requirements.txt
            cd layout; npm ci --ignore-scripts; cd ..
Тесты:      .venv\Scripts\python.exe tests\smoke_test.py
```

## Testing Strategy

- Сквозные тесты через настоящий MCP-клиент, в стиле существующего `tests/smoke_test.py`: новый раздел для данных и новые фикстуры `tests/fixtures/data_*.bpmn` (в стиле bpmn-js).
- Сначала падающий тест, потом код. Обратная совместимость - весь прежний `smoke_test.py` и все прежние фикстуры без изменений ожидаемых результатов.
- Риск раскладки проверяется первым: XML с данными, собранный вручную, прогоняется через `layout/layout.mjs` до любых правок формата.

## Out of Scope (Deferred)

- `dataState` (состояние объекта), коллекции (`isCollection`), `dataInput` / `dataOutput` процесса: импорт называет их в `warnings`.
- Связи с данными у событий.
- Ассоциации текстовых аннотаций с объектами и хранилищами данных: `bpmn-auto-layout` 2.0.0-alpha.2 их не рисует. Отрисовка отклоняет такую ассоциацию понятной ошибкой, импорт пропускает её с записью в `warnings`. Поддержка - расширением патча пакета, по согласию пользователя.
- Объекты данных внутри веток и ссылки на данные другой области.
- Своя раскладка данных, если `bpmn-auto-layout` с ними не справится: тогда отдельная дельта-спецификация.
- Поле `warnings` для других потерь импорта, кроме данных.
- Ускорение импорта больших файлов: поиск определений обходит всё дерево для каждой ссылки (2000 ссылок - около 1,25 с), нужен общий индекс по id.
- Кавычки и обрезка текста из файла в сообщениях `ToolError` импорта (сейчас только в `warnings`).
- `flowNodeRef` дорожки на хранилище из `definitions` или на данные вложенного подпроцесса по-прежнему валит импорт; ссылки на данные верхнего уровня пула пропускаются.
- Подпись хранилища в bpmn-js может наезжать на значок: подпись рисует просмотрщик шире рамки DI.
- Повтор id в одном списке (`"data_inputs": ["d", "d"]`) отклоняется как конфликт производного id `t_in_d`; прямой текст «'d' повторяется» понятнее.
- Связь со смешанными концами (свой и чужой `sourceRef`) и `transformation`: пропуск чужого конца назван, выражение при этом не названо. bpmn-js и Camunda Modeler таких связей не пишут.
- `ioSpecification` задачи (`dataInput` / `inputSet` задачи, стиль Camunda 7 и Signavio) молча игнорируется, связь с данными через неё читается.
- `property` на уровне процесса пула валит импорт (поведение базовой версии).
- Пустой `label` у данных принимается (нужен импорту безымянных ссылок bpmn-js); запрет пустой метки в `bpmn_render` - отдельное решение.

## Open Questions

1. Закрыт. Прототип (задача 2) показал, что пакет размещает данные; найденные ошибки пакета закрыты патчем (задача 3b) и доводкой `place_data` (задача 8).
