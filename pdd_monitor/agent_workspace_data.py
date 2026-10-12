"""Bounded, source-backed workspace reads and category-change proposals.

All catalog labels and product titles are untrusted data. This module neither
classifies products by keywords nor writes settings, starts collection, or calls
a model. The caller retains evidence server-side and chooses which bounded
summaries to send to its planner.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import re

from .shop_management import MANAGEMENT_KEY, SHOP_ID, TARGET_ID


MAX_SHOPS = 50
MAX_SUMMARY_BYTES = 40 * 1024
MAX_TITLE = 120
BEIJING = timezone(timedelta(hours=8))


def _args(arguments, allowed):
    if type(arguments) is not dict or set(arguments) - set(allowed):
        raise ValueError('工作区查询字段无效。')
    return arguments


def _text(value, name, maximum, *, empty=False):
    if (type(value) is not str or len(value) > maximum
            or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', value)
            or not empty and not value.strip()):
        raise ValueError(name + '无效。')
    return value.strip()


def _category(selector, categories):
    selector = _text(selector, '分类', 80, empty=True)
    if not selector:
        return None
    exact = [row for row in categories if selector in (row['id'], row['label'])]
    matches = exact or [row for row in categories if row['label'].endswith('分类')
                        and row['label'][:-2] == selector]
    if len(matches) != 1:
        raise ValueError('分类不存在或名称有歧义，请从当前分类中选择。')
    return matches[0]


def _date(value):
    if type(value) is not str:
        raise ValueError('完整采集日期缺失。')
    try:
        point = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if point.tzinfo is None:
            raise ValueError()
        return point.astimezone(BEIJING).date().isoformat()
    except (ValueError, OverflowError):
        raise ValueError('完整采集日期无效。') from None


def _bytes(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8'))


class WorkspaceData:
    def __init__(self, service):
        self.service = service

    def _catalog(self):
        directory, verified = self.service.operations.catalog()
        if (type(directory) is not dict or directory.get('status') != 'ok'
                or type(directory.get('management_revision')) is not int
                or directory['management_revision'] < 0 or type(verified) is not dict):
            raise ValueError('店铺目录暂不可用。')
        categories = []
        for row in directory.get('shop_categories', []):
            if type(row) is not dict or not isinstance(row.get('id'), str):
                raise ValueError('店铺分类目录无效。')
            categories.append({'id': _text(row['id'], '分类编号', 80),
                               'label': _text(row.get('label'), '分类名称', 40)})
        if len(categories) > 103 or len({row['id'] for row in categories}) != len(categories):
            raise ValueError('店铺分类目录无效。')
        labels = {row['id']: row for row in categories}
        groups = defaultdict(list)
        for row in directory.get('targets', []):
            if type(row) is not dict:
                raise ValueError('店铺目录条目无效。')
            key = row.get('management_key')
            tid, sid = row.get('target_id'), row.get('shop_id')
            if not isinstance(tid, str) or not TARGET_ID.fullmatch(tid):
                continue
            if not isinstance(key, str) or not MANAGEMENT_KEY.fullmatch(key):
                continue
            # A stable shop's aliases are one management entity. Unverified
            # source targets remain distinct even when their labels match.
            group = sid if isinstance(sid, str) and SHOP_ID.fullmatch(sid) else key
            groups[group].append(row)
        shops = []
        for members in groups.values():
            first = sorted(members, key=lambda row: row['target_id'])[0]
            sid = first.get('shop_id')
            sid = sid if isinstance(sid, str) and SHOP_ID.fullmatch(sid) else None
            keys = {row['management_key'] for row in members}
            category_ids = {row.get('shop_category') for row in members}
            category_rows = [deepcopy(labels[key]) for key in sorted(category_ids, key=str) if key in labels]
            deleted_states = {bool(row.get('is_deleted')) for row in members}
            conflict = (len(keys) != 1 or len(category_ids) != 1 or len(deleted_states) != 1
                        or any(row.get('identity_conflict') or row.get('status') == 'needs_identity' for row in members))
            is_deleted = deleted_states == {True}
            is_verified = bool(sid in verified and not is_deleted and not conflict)
            name = (verified.get(sid, {}).get('shop_name') or first.get('observed_shop_name')
                    or first.get('display_name') or '待核验店铺')
            shops.append({'shop_id': sid, 'shop_name': _text(name, '店铺名称', 200),
                          'current_category': category_rows[0] if len(category_rows) == 1 and len(category_ids) == 1 else None,
                          'categories': category_rows, 'is_deleted': is_deleted,
                          'identity_verified': is_verified,
                          'needs_review': conflict or not is_verified,
                          'management_key': first['management_key'], 'target_id': first['target_id']})
        return {'management_revision': directory['management_revision'], 'categories': categories,
                'shops': sorted(shops, key=lambda row: (row['shop_name'], row['target_id'])),
                'registry_entry_count': len(directory['targets']),
                'shop_verification': deepcopy(directory.get('shop_verification') or {})}

    def directory(self, arguments):
        args = _args(arguments, ('category', 'search', 'include_deleted', 'offset', 'for_collection'))
        include_deleted = args.get('include_deleted', False)
        for_collection = args.get('for_collection', False)
        offset = args.get('offset', 0)
        if type(include_deleted) is not bool or type(for_collection) is not bool:
            raise ValueError('店铺状态筛选无效。')
        if type(offset) is not int or not 0 <= offset <= 10000:
            raise ValueError('店铺名单页码无效，请重新读取名单。')
        search = _text(args.get('search', ''), '店铺搜索词', 200, empty=True).casefold()
        catalog = self._catalog()
        category = _category(args.get('category', ''), catalog['categories'])
        rows = [row for row in catalog['shops'] if (include_deleted or not row['is_deleted'])
                and (category is None or category in row['categories'])
                and (not search or any(search in str(row[key] or '').casefold()
                                       for key in ('shop_name', 'shop_id')))]
        raw_count = len(rows)
        by_id = {row['shop_id']: row for row in rows}
        hidden = set()
        for group in catalog['shop_verification'].get('groups', []):
            # This is a directory projection only. Explicit analysis, management
            # and collection tools retain every original shop identity.
            if (group.get('basis') != 'associated_share_source'
                    or group.get('source_evidence_verified') is not True
                    or group.get('same_store_identity_verified') is not False
                    or group.get('review_required') is not True):
                continue
            members, primary = group.get('shop_ids', []), group.get('primary_shop_id')
            if primary not in by_id or not set(members) <= set(by_id):
                continue
            selected = by_id[primary]
            if any(by_id[sid]['is_deleted'] or not by_id[sid]['identity_verified']
                   or (by_id[sid].get('current_category') or {}).get('id') != group.get('category_id')
                   for sid in members):
                continue
            selected.update(related_shop_ids=deepcopy(members), association_review_required=True)
            if not for_collection:
                hidden.update(sid for sid in members if sid != primary)
            else:
                for sid in members:
                    by_id[sid].update(related_shop_ids=deepcopy(members), association_review_required=True)
        rows = [row for row in rows if row['shop_id'] not in hidden]
        if offset > len(rows):
            raise ValueError('店铺名单已变化，请从第一页重新核对。')
        shown = rows[offset:offset + MAX_SHOPS]
        next_offset = offset + len(shown) if offset + len(shown) < len(rows) else None
        return {'status': 'ok', 'tool': 'workspace_directory',
                'management_revision': catalog['management_revision'], 'categories': catalog['categories'],
                'shops': shown, 'total': len(rows), 'truncated': next_offset is not None or offset > 0,
                'offset': offset, 'next_offset': next_offset, 'returned_count': len(shown),
                'for_collection': for_collection,
                'raw_shop_record_count': raw_count, 'associated_entry_count': len(hidden),
                'untrusted_data': True, 'website_collection_performed': False, 'business_data_written': False}

    def verify_shops(self, arguments):
        args = _args(arguments, ('category',))
        catalog = self._catalog()
        category = _category(args.get('category', ''), catalog['categories'])
        labels = {row['id']: row['label'] for row in catalog['categories']}
        names = {row['shop_id']: row['shop_name'] for row in catalog['shops']}
        groups = [group for group in catalog['shop_verification'].get('groups', [])
                  if category is None or group.get('category_id') == category['id']]
        rows = [dict(shop_id=group['primary_shop_id'], shop_name=names.get(group['primary_shop_id'], '待核验店铺'),
                     category=labels.get(group['category_id'], '分类待核对'),
                     source_count=len(group['target_ids']), related_shop_ids=deepcopy(group['shop_ids']),
                     review_required=group['review_required'],
                     same_store_identity_verified=group['same_store_identity_verified'],
                     source_evidence_verified=group['source_evidence_verified']) for group in groups]
        associated = sum(group['basis'] == 'associated_share_source' for group in groups)
        pending = catalog['shop_verification'].get('needs_review_count', 0)
        return dict(status='ok', tool='verify_shops', rows=rows[:MAX_SHOPS], total=len(rows),
                    registry_entry_count=catalog['registry_entry_count'], entry_group_count=len(rows),
                    associated_groups=associated, truncated=len(rows) > MAX_SHOPS,
                    needs_review_count=pending,
                    management_revision=catalog['management_revision'],
                    message=f'同分类重复入口已自动归并，共 {len(rows)} 组；其中 {associated} 组分享来源关联，实际同店身份仍待核验。当前目录另有 {pending} 个入口资料需复核。',
                    website_collection_performed=False, business_data_written=False)

    def shop_evidence(self, arguments):
        args = _args(arguments, ('shop_ids', 'category', 'limit_per_shop'))
        limit = args.get('limit_per_shop', 12)
        if type(limit) is not int or not 12 <= limit <= 20:
            raise ValueError('每店代表商品数量须为12至20。')
        catalog = self._catalog()
        category = _category(args.get('category', ''), catalog['categories'])
        rows = [row for row in catalog['shops'] if row['identity_verified'] and not row['is_deleted']]
        if category is not None:
            rows = [row for row in rows if category in row['categories']]
        if 'shop_ids' in args:
            ids = args['shop_ids']
            if (type(ids) is not list or not 1 <= len(ids) <= MAX_SHOPS
                    or any(type(sid) is not str or not SHOP_ID.fullmatch(sid) for sid in ids)
                    or len(set(ids)) != len(ids)):
                raise ValueError('请选择不重复的已核验店铺，最多50家。')
            if not set(ids) <= {row['shop_id'] for row in rows}:
                raise ValueError('部分店铺不在当前已核验范围或指定分类中，请重新选择。')
            by_id = {row['shop_id']: row for row in rows}
            rows = [by_id[sid] for sid in ids]
        total = len(rows)
        rows = rows[:MAX_SHOPS]
        query = self.service.query() if rows else None
        result = {'status': 'ok', 'tool': 'shop_evidence', 'management_revision': catalog['management_revision'],
                  'categories': catalog['categories'], 'snapshot': deepcopy(query._snapshot) if query is not None else None,
                  'shops': [], 'total': total, 'covered_shop_ids': [], 'pending_shop_ids': [],
                  'truncated': total > MAX_SHOPS, 'untrusted_data': True,
                  'sampling_note': '只核对完整参考轮，按原卡位置均匀抽样；不是全店商品或唯一商品统计。分类是待核验标签，不是判断依据。',
                  'website_collection_performed': False, 'business_data_written': False}
        # Reserve space for every pending identifier before appending evidence.
        reserve = _bytes([row['shop_id'] for row in rows]) + 128
        for number, shop in enumerate(rows):
            item = {key: deepcopy(shop[key]) for key in ('shop_id', 'shop_name', 'current_category')}
            item.update(status='needs_review', reference=None, population_count=0, sampled_count=0,
                        evidence=[], sampling_note='暂无可核对的完整商品记录，保留原分类待核验。')
            profile = query._shops.get(shop['shop_id'])
            if profile is not None:
                run = query._runs.get(profile['reference_run_id'])
                if (run and run.get('shop_id') == shop['shop_id'] and run.get('status') == 'complete'
                        and run.get('end_boundary_observed') is True):
                    date = _date(run.get('observed_to'))
                    cards = sorted((row for row in query._cards.values() if row['shop_id'] == shop['shop_id']
                                    and row['run_id'] == run['run_id']), key=lambda row: (row['view_order'], row['observation_id']))
                    population = len(cards)
                    count = min(limit, population)
                    indices = [0] if count == 1 else [(i * (population - 1)) // (count - 1) for i in range(count)] if count else []
                    evidence = []
                    for index in indices:
                        card = cards[index]
                        title = str(card.get('title') or '').strip()
                        evidence.append({'observation_id': card['observation_id'], 'title': title[:MAX_TITLE],
                                         'title_truncated': len(title) > MAX_TITLE, 'run_id': run['run_id'], 'date': date})
                    item.update(status='ready' if any(row['title'] for row in evidence) else 'needs_review',
                                reference={'run_id': run['run_id'], 'date': date, 'observed_to': run['observed_to'], 'complete': True},
                                population_count=population, sampled_count=len(evidence), evidence=evidence,
                                sampling_note=f'完整参考轮{population}张原卡，按位置均匀查看{len(evidence)}张；抽样不能排除混合经营，无法确定时保留待核验。')
            if _bytes({**result, 'shops': result['shops'] + [item]}) + reserve > MAX_SUMMARY_BYTES:
                result['pending_shop_ids'] = [row['shop_id'] for row in rows[number:]]
                result['truncated'] = True
                break
            result['shops'].append(item)
            result['covered_shop_ids'].append(shop['shop_id'])
        return result

    def category_proposal(self, arguments, evidence):
        args = _args(arguments, ('changes',))
        changes = args.get('changes')
        if type(changes) is not list or len(changes) > MAX_SHOPS:
            raise ValueError('分类建议清单无效，最多50家店铺。')
        if type(evidence) is not dict or evidence.get('tool') != 'shop_evidence' or evidence.get('status') != 'ok':
            raise ValueError('请先读取本轮店铺商品证据，再准备分类建议。')
        catalog = self._catalog()
        if evidence.get('management_revision') != catalog['management_revision']:
            raise ValueError('店铺分类已变化，请重新核对商品证据。')
        query = self.service.query()
        if evidence.get('snapshot') != query._snapshot:
            raise ValueError('商品记录已更新，请重新核对本轮证据。')
        shops = {row['shop_id']: row for row in catalog['shops'] if row['identity_verified'] and not row['is_deleted']}
        source_shops = {row['shop_id']: row for row in evidence.get('shops', []) if type(row) is dict and row.get('shop_id')}
        proposed, payload, seen = [], [], set()
        for change in changes:
            if type(change) is not dict or set(change) != {'shop_id', 'category', 'reason', 'evidence_ids'}:
                raise ValueError('每项分类建议须包含店铺、目标分类、理由与商品依据。')
            sid, ids = change['shop_id'], change['evidence_ids']
            if type(sid) is not str or sid not in shops or sid in seen:
                raise ValueError('分类建议店铺不在有效目录或重复。')
            seen.add(sid)
            shop, source = shops[sid], source_shops.get(sid)
            destination = _category(change['category'], catalog['categories'])
            if destination is None:
                raise ValueError('请选择已保存的目标分类。')
            reason = _text(change['reason'], '分类建议理由', 500)
            if (type(ids) is not list or not 1 <= len(ids) <= 20
                    or any(type(oid) is not int or not 0 < oid <= 2 ** 53 - 1 for oid in ids)
                    or len(set(ids)) != len(ids)):
                raise ValueError('分类建议须引用至少一条不重复的同店商品证据。')
            if not source or source.get('status') != 'ready' or source.get('current_category') != shop['current_category']:
                raise ValueError('该店暂无可用商品证据或分类已变化，请保留待核验。')
            reference = source.get('reference') or {}
            actual = query._shops.get(sid)
            if not actual or actual.get('reference_run_id') != reference.get('run_id'):
                raise ValueError('本店完整参考轮已变化，请重新核对。')
            allowed = {row['observation_id']: row for row in source.get('evidence', []) if type(row) is dict}
            for oid in ids:
                local = query._cards.get(oid)
                sample = allowed.get(oid)
                if (not local or not sample or local['shop_id'] != sid or local['run_id'] != reference.get('run_id')
                        or sample.get('run_id') != local['run_id'] or not sample.get('title')
                        or sample['title'] != str(local.get('title') or '').strip()[:MAX_TITLE]):
                    raise ValueError('分类建议引用了不属于该店本轮抽样的商品，请重新核对。')
            if shop['current_category'] is None:
                raise ValueError('关联店铺入口的原分类不一致，请先核验。')
            if destination['id'] == shop['current_category']['id']:
                continue
            proposed.append({'shop_id': sid, 'shop_name': shop['shop_name'], 'current_category': shop['current_category'],
                             'suggested_category': destination, 'reason': reason, 'evidence_ids': ids[:],
                             'evidence': [deepcopy(allowed[oid]) for oid in ids]})
            payload.append({'shop_id': sid, 'management_key': shop['management_key'], 'target_id': shop['target_id'],
                            'shop_category': destination['id'], 'expected_category': shop['current_category']['id'],
                            'evidence_ids': ids[:]})
        return {'status': 'ok', 'tool': 'category_proposal', 'rows': proposed,
                'message': '请核对建议后确认保存；未列出的店铺保持原分类。' if proposed else '当前没有待保存的分类调整，未修改店铺分类。',
                'server_payload': {'operation': 'category_batch', 'expected_revision': catalog['management_revision'],
                                   'source_snapshot': deepcopy(query._snapshot), 'changes': payload} if payload else None,
                'website_collection_performed': False, 'business_data_written': False, 'untrusted_data': True}
