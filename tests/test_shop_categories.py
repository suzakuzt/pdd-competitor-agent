"""Custom category metadata is isolated from source evidence and store scope."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pdd_monitor.shop_management import (create_shop_category, load_shop_management,
    management_categories, apply_shop_management, set_shop_management, ShopManagementConflict)
from tests.test_shop_management import target, SHOP_A, SHOP_B, TARGET_A, TARGET_B, SHARE

AT = datetime(2026, 10, 10, 3, tzinfo=timezone.utc)


class ShopCategoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='pdd_categories_SYNTHETIC_')
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        self.catalog = [target(), target(TARGET_B, SHOP_B), target(SHARE, SHOP_A)]
        self.path = self.project / 'state/competitors/shop_management.json'

    def create(self, name='二次元', revision=None):
        if revision is None:
            revision = load_shop_management(self.project)[0]['revision']
        return create_shop_category(self.project, {'operation': 'category_create',
            'category_name': name, 'expected_revision': revision}, now=AT)

    def edit(self, operation, category=None, target_id=TARGET_A, key=SHOP_A):
        return set_shop_management(self.project, self.catalog, {'operation': operation,
            'target_id': target_id, 'management_key': key,
            'expected_revision': load_shop_management(self.project)[0]['revision'],
            **({'shop_category': category} if category is not None else {})}, now=AT)

    def test_create_persists_registry_without_assigning_or_changing_sources(self):
        source = self.project / 'data/monitor.sqlite3'
        source.parent.mkdir(); source.write_bytes(b'synthetic original database')
        receipt = self.create()
        self.assertEqual(receipt['operation'], 'category_create')
        self.assertEqual(receipt['status'], 'saved')
        for flag in ('history_deleted', 'website_collection_performed', 'baseline_changed', 'prediction_ledger_changed'):
            self.assertIs(receipt[flag], False)
        state, hashes = load_shop_management(self.project)
        self.assertEqual(state['entries'], {})
        self.assertEqual(state['revision'], 1)
        self.assertEqual(management_categories(state)[-1], {'id': receipt['category_id'], 'label': '二次元'})
        self.assertTrue(hashes)
        self.assertEqual([row['shop_category'] for row in apply_shop_management(self.project, self.catalog)], ['unclassified'] * 3)
        self.assertEqual(source.read_bytes(), b'synthetic original database')

    def test_duplicate_normalized_names_are_idempotent_and_do_not_advance_history(self):
        first = self.create('  宠物  ')
        before = self.path.read_bytes()
        duplicate = self.create('宠物')
        self.assertEqual(duplicate['category_id'], first['category_id'])
        self.assertEqual(duplicate['status'], 'unchanged')
        self.assertEqual(self.path.read_bytes(), before)
        fullwidth = self.create('ＡＣＧ')
        self.assertEqual(self.create('acg')['category_id'], fullwidth['category_id'])
        builtin = self.create('老店')
        self.assertEqual(builtin['category_id'], 'old')
        self.assertEqual(load_shop_management(self.project)[0]['revision'], 2)

    def test_invalid_names_fields_and_stale_revision_never_write(self):
        for value in ('', '   ', '全' * 25, '全部分类', '宠物\n分类', '\u200b宠物', [], True, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.create(value)
            self.assertFalse(self.path.exists())
        for expected in (True, -1, 0.1, 9007199254740992):
            with self.assertRaises(ValueError):
                self.create(revision=expected)
        self.create()
        before = self.path.read_bytes()
        with self.assertRaises(ShopManagementConflict):
            self.create('宠物', revision=0)
        with self.assertRaises(ValueError):
            create_shop_category(self.project, {'operation': 'category_create', 'category_name': '宠物',
                'expected_revision': 1, 'target_id': TARGET_A}, now=AT)
        self.assertEqual(self.path.read_bytes(), before)

    def test_custom_assignment_aliases_delete_and_restore_preserve_other_shop(self):
        anime, pet = self.create()['category_id'], self.create('宠物')['category_id']
        self.edit('category', anime)
        self.edit('category', pet, TARGET_B, SHOP_B)
        self.assertEqual([row['shop_category'] for row in apply_shop_management(self.project, self.catalog)], [anime, pet, anime])
        self.edit('delete')
        self.edit('restore')
        rows = apply_shop_management(self.project, self.catalog)
        self.assertEqual([row['shop_category'] for row in rows], [anime, pet, anime])
        self.assertTrue(all(not row['is_deleted'] for row in rows))
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            self.edit('category', 'category_' + 'f' * 24)
        self.assertEqual(self.path.read_bytes(), before)

    def test_v1_read_is_validated_without_rewriting_and_migrates_only_on_explicit_save(self):
        self.edit('category', 'old')
        self.edit('delete')
        legacy = json.loads(self.path.read_text(encoding='utf-8'))
        legacy.pop('categories'); legacy['schema_version'] = 1
        self.path.write_text(json.dumps(legacy), encoding='utf-8')
        before = self.path.read_bytes()
        state, _ = load_shop_management(self.project)
        self.assertEqual(state['schema_version'], 2)
        self.assertEqual(state['categories'], [])
        self.assertEqual(self.path.read_bytes(), before)
        self.create('宠物')
        current, _ = load_shop_management(self.project)
        self.assertEqual(current['history'][:2], legacy['history'])
        self.assertEqual(current['entries'], legacy['entries'])
        self.edit('restore')
        rows = apply_shop_management(self.project, self.catalog)
        self.assertEqual(rows[0]['shop_category'], 'old')
        self.assertFalse(rows[0]['is_deleted'])

    def test_corrupt_registry_and_creation_history_fail_closed(self):
        self.create()
        original = json.loads(self.path.read_text(encoding='utf-8'))
        changes = [lambda state: state['categories'].clear(),
            lambda state: state['categories'][0].update(label='宠物'),
            lambda state: state['categories'][0].update(revision=0),
            lambda state: state['categories'].append(deepcopy(state['categories'][0])),
            lambda state: state['history'][0].update(category_id='category_' + 'f' * 24),
            lambda state: state.update(schema_version=3)]
        for change in changes:
            state = deepcopy(original); change(state)
            raw = json.dumps(state).encode(); self.path.write_bytes(raw)
            with self.assertRaises(ValueError):
                load_shop_management(self.project)
            with self.assertRaises(ValueError):
                self.create('宠物', revision=1)
            self.assertEqual(self.path.read_bytes(), raw)

    def test_failed_atomic_save_preserves_existing_registry(self):
        self.create(); before = self.path.read_bytes()
        with patch('pdd_monitor.shop_management.os.replace', side_effect=OSError('synthetic failure')):
            with self.assertRaises(OSError):
                self.create('宠物')
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.glob('*.tmp')), [])

    def test_capacity_is_enforced_without_dropping_existing_categories(self):
        for number in range(100):
            self.create(f'合成分类 {number}')
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, '100'):
            self.create('第101类')
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(len(management_categories(load_shop_management(self.project)[0])), 103)
