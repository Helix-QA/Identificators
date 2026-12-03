# -*- coding: utf-8 -*-
"""Результаты сверки идентификаторов в формате Allure.

Сравнивает идентификаторы объектов метаданных в выгрузках релизного и рабочего хранилищ
(ConfigDumpInfo.xml) по тем же правилам, что и обработка ПроверкаКонфигурации.epf:
константы, документы, справочники, регистры сведений, перечисления, их реквизиты, измерения,
ресурсы, значения перечислений, табличные части и реквизиты табличных частей.

Каждый объект метаданных - отдельный тест Allure: passed - идентификаторы совпадают,
failed - есть расхождения (в сообщении и шагах - что именно разошлось).
Объекты, которые есть только в одном из хранилищ, не сравниваются (как и в обработке).

Запуск:
    python conf/allure_results.py <выгрузка релизного> <выгрузка рабочего> <каталог allure-results> <продукт> [xlsx]

Код возврата: 0 - расхождений нет, 2 - есть расхождения, 1 - ошибка.
"""
import hashlib
import json
import os
import shutil
import sys
import time
import uuid
import xml.etree.ElementTree as ET

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

SECTIONS = {
    'Constant': ('Константы', 'Константа'),
    'Document': ('Документы', 'Документ'),
    'Catalog': ('Справочники', 'Справочник'),
    'InformationRegister': ('Регистры сведений', 'РегистрСведений'),
    'Enum': ('Перечисления', 'Перечисление'),
}
CHILD_KINDS = {
    'Attribute': 'Реквизит',
    'EnumValue': 'Значение',
    'Dimension': 'Измерение',
    'Resource': 'Ресурс',
}
XLSX_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def read_ids(dump_dir):
    """name -> id всех элементов Metadata выгрузки."""
    path = os.path.join(dump_dir, 'ConfigDumpInfo.xml')
    ids = {}
    order = []
    for _, elem in ET.iterparse(path, events=('start',)):
        if elem.tag.rsplit('}', 1)[-1] != 'Metadata':
            continue
        name = elem.get('name')
        if name and name not in ids:
            ids[name] = elem.get('id') or ''
            order.append(name)
    return ids, order


def compared_children(name, parts):
    """Описание дочернего элемента объекта, если он участвует в сверке, иначе None."""
    kind = parts[0]
    if len(parts) == 4 and parts[2] in CHILD_KINDS and kind in ('Document', 'Catalog', 'Enum', 'InformationRegister'):
        return '%s %s' % (CHILD_KINDS[parts[2]], parts[3])
    if kind in ('Document', 'Catalog') and len(parts) >= 4 and parts[2] == 'TabularSection':
        if len(parts) == 4:
            return 'Табличная часть %s' % parts[3]
        if len(parts) == 6 and parts[4] == 'Attribute':
            return 'Реквизит %s.%s' % (parts[3], parts[5])
    return None


def main():
    if len(sys.argv) < 5:
        print(__doc__)
        return 1
    release_dir, work_dir, out_dir, product = sys.argv[1:5]
    xlsx = sys.argv[5] if len(sys.argv) > 5 else ''

    started = int(time.time() * 1000)
    release, order = read_ids(release_dir)
    work, _ = read_ids(work_dir)

    # объекты и их дочерние элементы
    objects = {}
    for name in order:
        parts = name.split('.')
        if parts[0] not in SECTIONS:
            continue
        if len(parts) == 2:
            objects.setdefault(name, [])
        elif len(parts) > 2:
            title = compared_children(name, parts)
            if title:
                objects.setdefault('.'.join(parts[:2]), []).append((name, title))

    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)

    total = failed = 0
    uuids = []
    stop = int(time.time() * 1000)
    for obj, children in objects.items():
        if not release.get(obj) or not work.get(obj):
            continue  # объекта нет в одном из хранилищ
        kind, short = obj.split('.', 1)
        section, prefix = SECTIONS[kind]
        diffs = []
        if release[obj] != work[obj]:
            diffs.append(('Объект', release[obj], work[obj]))
        for child, title in children:
            if release.get(child) and work.get(child) and release[child] != work[child]:
                diffs.append((title, release[child], work[child]))

        total += 1
        status = 'failed' if diffs else 'passed'
        if diffs:
            failed += 1
        steps = [{
            'name': '%s: релизное %s, рабочее %s' % (title, rel, wrk),
            'status': 'failed', 'stage': 'finished', 'start': started, 'stop': stop,
        } for title, rel, wrk in diffs]
        result = {
            'uuid': str(uuid.uuid4()),
            'historyId': hashlib.md5(('%s|%s' % (product, obj)).encode('utf-8')).hexdigest(),
            'testCaseId': hashlib.md5(obj.encode('utf-8')).hexdigest(),
            'name': '%s.%s' % (prefix, short),
            'fullName': obj,
            'status': status,
            'stage': 'finished',
            'start': started,
            'stop': stop,
            'labels': [
                {'name': 'parentSuite', 'value': 'Сверка идентификаторов'},
                {'name': 'suite', 'value': section},
                {'name': 'feature', 'value': section},
                {'name': 'tag', 'value': product},
            ],
            'parameters': [{'name': 'product', 'value': product}],
            'steps': steps,
        }
        if diffs:
            result['statusDetails'] = {
                'message': 'Идентификаторы не совпадают: ' + '; '.join(title for title, _, _ in diffs),
                'trace': '\n'.join('%s: релизное %s, рабочее %s' % d for d in diffs),
            }
        uuids.append(result['uuid'])
        with open(os.path.join(out_dir, result['uuid'] + '-result.json'), 'w', encoding='utf-8') as f:
            json.dump(result, f, ensure_ascii=False)

    # таблица обработки сверки - вложением в «Set up» каждого теста
    if xlsx and os.path.isfile(xlsx):
        source = str(uuid.uuid4()) + '-attachment.xlsx'
        shutil.copyfile(xlsx, os.path.join(out_dir, source))
        container = {
            'uuid': str(uuid.uuid4()),
            'name': 'Сверка идентификаторов',
            'children': uuids,
            'befores': [{
                'name': 'Таблица сверки (обработка ПроверкаКонфигурации)',
                'status': 'passed', 'stage': 'finished', 'start': started, 'stop': stop,
                'attachments': [{'name': os.path.basename(xlsx), 'source': source, 'type': XLSX_TYPE}],
            }],
            'start': started,
            'stop': stop,
        }
        with open(os.path.join(out_dir, container['uuid'] + '-container.json'), 'w', encoding='utf-8') as f:
            json.dump(container, f, ensure_ascii=False)

    with open(os.path.join(out_dir, 'environment.properties'), 'w', encoding='utf-8') as f:
        f.write('product=%s\nrelease=%s\nwork=%s\n' % (product, release_dir, work_dir))

    print('Сверено объектов: %d, с расхождениями: %d' % (total, failed))
    return 2 if failed else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:  # noqa
        print('Ошибка формирования результатов Allure: %s' % error)
        sys.exit(1)
