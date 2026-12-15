# Патч bpmn-auto-layout 2.0.0-alpha.2

`index.js` - копия `node_modules/bpmn-auto-layout/dist/index.js` пакета `bpmn-auto-layout@2.0.0-alpha.2` (MIT, bpmn.io contributors) с одной правкой. `layout/layout.mjs` импортирует эту копию, а не пакет. Зависимости копии, `bpmn-moddle` и `min-dash`, Node находит в `layout/node_modules`, их по-прежнему ставит `npm ci`.

## Что изменено

Функция `findContainingArtifactContainers` получила третий параметр `owner` и не считает его контейнером. Единственный вызов в `placeArtifacts` передаёт владельца только для объектов и хранилищ данных, для аннотации передаёт `null`:

```diff
-function findContainingArtifactContainers(elementBounds, shapes) {
+function findContainingArtifactContainers(elementBounds, shapes, owner) {
@@
-      return (
+      return element !== owner && (
         is(element, 'bpmn:Lane') ||
@@
-        ? findContainingArtifactContainers(ownerBounds, graphShapes)
+        ? findContainingArtifactContainers(ownerBounds, graphShapes, is(record.element, 'bpmn:TextAnnotation') ? null : owner)
```

Больше копия ничем не отличается: строка `//# sourceMappingURL=index.js.map` оставлена как есть, а `.map` не нужен, потому что `layout.mjs` запускается без `--enable-source-maps`. Концы строк в копии LF, в пакете они смешанные; сравнение их не учитывает.

## Зачем

Когда связь данных (`dataInputAssociation` / `dataOutputAssociation`) привязана к самому подпроцессу, функция ищет контейнеры артефакта по центру фигуры владельца. Центр подпроцесса лежит внутри него самого, и подпроцесс попадает в контейнеры своего же внешнего объекта данных. Пакет пытается поставить объект внутрь подпроцесса, не находит места и падает с `LayoutError: No collision-free artifact position could be found` (`ARTIFACT_PLACEMENT_FAILED`). Это случается и у раскрытого, и у свёрнутого подпроцесса. Соседний расчёт `enclosingSubProcesses` в `placeArtifacts` уже исключает владельца (`element !== owner`), правка делает то же самое здесь.

Аннотации правка не касается намеренно. Аннотация, привязанная к подпроцессу, и без правки ставится снаружи, но с исключением владельца отступ меняется на 20 px, и схема без данных перестала бы совпадать с прежней (критерий 5 спецификации `spec/SPEC-bpmn-data.md`). Если владелец - задача, её нет среди дорожек, пулов и подпроцессов, и результат тоже не меняется. Все прежние схемы из `tests/smoke_test.py` после правки дают побайтно тот же `.bpmn`.

## `package.json` рядом

`{"type": "module"}` нужен потому, что копия написана как ES-модуль, а `layout/package.json` тип модуля не задаёт. Без него Node 18 отказывается загружать `index.js`, а новые версии загружают с предупреждением `MODULE_TYPELESS_PACKAGE_JSON` в stderr. В пакете тот же `"type": "module"`.

## Лицензия

В npm-пакете файла лицензии нет, только `"license": "MIT"` в `package.json` и раздел License в README. `LICENSE` здесь - стандартный текст MIT с автором из `package.json` пакета (`bpmn.io contributors`), год не указан, потому что пакет его не называет.

## Как обновить при смене версии пакета

1. Обновить `bpmn-auto-layout` в `layout/package.json` и `package-lock.json` (по спецификации это решение пользователя), выполнить `npm ci --ignore-scripts` в `layout/`.
2. Проверить в исходнике новой версии, нужна ли правка: если `findContainingArtifactContainers` уже исключает владельца связи, удалить `vendor/bpmn-auto-layout/`, вернуть в `layout.mjs` импорт `'bpmn-auto-layout'` и убрать `LAYOUT_PATCH` и проверку «layout patch» из `tests/smoke_test.py`.
3. Иначе скопировать новый `node_modules/bpmn-auto-layout/dist/index.js` в `vendor/bpmn-auto-layout/index.js` и снова применить замены из `LAYOUT_PATCH` в `tests/smoke_test.py` (каждая должна найтись ровно один раз). Если код вокруг изменился, поправить и замены, и этот файл.
4. Прогнать `tests/smoke_test.py`. Проверка «layout patch» сверяет копию с установленным пакетом: если пакет обновили, а копию нет, или правка потерялась, она падает.
