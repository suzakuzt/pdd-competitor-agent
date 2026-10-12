"""Read-only first-observation clue archive over every retained original run.

The archive is independent of a day's canonical card list.  A clue is an
original observation anchor, not a merged product or a verified listing date.
Each cutoff date has its own projection so later reads cannot leak into an
earlier dashboard date.
"""
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path

from .history import SHANGHAI, _complete, _goods_id, _run_time, _time_evidence
from .interest_metrics import INTEREST_FIELDS
from .warehouse_discovery import build_discovery_evidence


NEW_STATUSES = ('first_observed_after_complete', 'first_observed_candidate')
NEW_CLUE_LIMITATIONS = [
    '新增商品线索从本店全部已留存轮次的首次原卡观察派生，不只读取当天有效版本；同日替换、后续未见不删除首见锚点。',
    '首轮是初始建档，不算新增；首次发现日期为北京时间采集归档日期，不是实际上架日期。',
    '同店可靠唯一商品ID与完整标题加完全相同原始主图分别保留依据；后者仅为线索，不确认同一商品或SKU，不合并原卡。',
    '旧轮仅部分覆盖、旧卡变图或改标题、重复和身份冲突继续标候选或待核验，不报告确认新品；缺图不伪造图片。',
    '每个截至日期仅使用该日及之前的观察；最近看见和当前清单状态都按同一日期边界计算，未在本轮看到不代表下架。',
    '线索表的图片、标题、价格和销量来自首次原卡；最近对应轮出现多张匹配原卡时仅保留latest_observation_ids，单卡指针与想拼值未知，不任意选卡。唯一对应时想拼由want_pin_observation_id单独绑定，不填回历史观察。',
]
CARD_FIELDS = (
    'observation_id', 'run_id', 'view_order', 'title', 'goods_id', 'goods_url', 'url',
    'price_raw', 'sales_raw', 'sales_label', 'sales_unit', 'sales_value',
    'sales_precision', 'identity_status', 'observed_at', 'observed_at_precision',
    'asset_sha256', 'image_content_status', 'image_url', 'image_content_kind',
    'image_content_mime', 'image_acquisition_url', 'image_variant_provenance',
    'image_original_bytes_verified',
)


def _day(run):
    return datetime.fromtimestamp(_run_time(run)[1], SHANGHAI).date().isoformat()


def _combo(row):
    title, image = row.get('title'), row.get('image_url')
    return (title, image) if all(isinstance(v, str) and v.strip() for v in (title, image)) else None


def _clue_id(shop, observation):
    # Structured serialization also distinguishes integer and string identities.
    value = json.dumps([shop, observation], ensure_ascii=False, separators=(',', ':'))
    return 'new_clue_' + hashlib.sha256(value.encode('utf-8')).hexdigest()[:24]


def _anchors(ordered, by_run, evidence):
    """Retain first original anchors, including explicitly unresolved new keys.

    Discovery already carries ordinary same-key first anchors.  Duplicate or
    conflicting new keys have no chosen identity anchor, so preserve each card
    from their first recorded run as unresolved evidence.  Repeated later keys
    never manufacture another daily new clue.  Completely missing keys remain
    independent unresolved cards: no identity is invented to deduplicate them.
    """
    anchors, goods_seen, combos_seen = [], set(), set()
    for index, run in enumerate(ordered):
        rows = sorted(by_run[run['run_id']], key=lambda r: (r.get('view_order', 0), str(r['observation_id'])))
        for row in rows:
            meta = evidence[row['observation_id']]
            if (meta['discovery_status'] in NEW_STATUSES
                    and meta['first_observation_id'] == row['observation_id']):
                anchors.append(row)
            elif index and meta['discovery_status'] == 'identity_unresolved':
                goods, combo = _goods_id(row), _combo(row)
                if not (goods and goods in goods_seen or combo and combo in combos_seen):
                    anchors.append(row)
        # Sibling cards are separate original anchors, never earlier history.
        goods_seen.update(_goods_id(row) for row in rows if _goods_id(row))
        combos_seen.update(_combo(row) for row in rows if _combo(row))
    return anchors


def _prefix_discovery(selected, future, selected_rows, full_discovery, times):
    separate = (not future or max(times[run['run_id']][1] for run in selected) <
                min(times[run['run_id']][0] for run in future))
    # Full-history discovery can retroactively reject an overlapping old card.
    # Equal endpoints overlap too; derive those prefixes independently.
    return full_discovery if separate else build_discovery_evidence(selected, selected_rows)


def build_new_product_clues(runs, observations, *, discovery=None):
    """Return per-shop/date clue projections and compact, original-card counts.

    Invalid or missing run windows fail closed, just like the daily warehouse;
    an archive date is never filled with today's date or another shop's run.
    """
    run_map = {run['run_id']: run for run in runs}
    if len(run_map) != len(runs):
        raise ValueError('Duplicate run identity')
    by_run, by_shop = defaultdict(list), defaultdict(list)
    observation_ids = set()
    for row in observations:
        if row['run_id'] not in run_map:
            raise ValueError('Observation without source run')
        if row['observation_id'] in observation_ids:
            raise ValueError('Duplicate observation identity')
        if row.get('shop_id') is not None and row['shop_id'] != run_map[row['run_id']]['shop_id']:
            raise ValueError('Observation shop differs from source run')
        observation_ids.add(row['observation_id'])
        by_run[row['run_id']].append(row)
    times = {run['run_id']: _run_time(run) for run in runs}
    dates = {run_id: datetime.fromtimestamp(window[1], SHANGHAI).date().isoformat()
             for run_id, window in times.items()}
    # Discovery is independent per shop.  Reuse its already-computed full
    # evidence only where no later run can overlap or precede the cutoff's
    # selected history.  This cache lives within this call; inputs and archived
    # first observations are never changed or shared across exports.
    full_discovery = discovery if discovery is not None else build_discovery_evidence(runs, observations)
    for run in runs:
        by_shop[run['shop_id']].append(run)
    clues, summaries = [], []
    for shop, shop_runs in sorted(by_shop.items()):
        ordered = sorted(shop_runs, key=lambda run: (*times[run['run_id']], run['run_id']))
        for cutoff in sorted({dates[run['run_id']] for run in ordered}):
            selected = [run for run in ordered if dates[run['run_id']] <= cutoff]
            selected_rows = [row for run in selected for row in by_run[run['run_id']]]
            future = [run for run in ordered if dates[run['run_id']] > cutoff]
            meta = _prefix_discovery(selected, future, selected_rows, full_discovery, times)
            anchors = _anchors(selected, by_run, meta)
            by_anchor = defaultdict(list)
            for row in selected_rows:
                by_anchor[row['observation_id']].append(row)
                first = meta[row['observation_id']].get('first_observation_id')
                if first is not None and first != row['observation_id']:
                    by_anchor[first].append(row)
            newest = sorted(selected, key=lambda run: (*reversed(times[run['run_id']]), run['run_id']), reverse=True)
            canonical = next((run for run in newest if _complete(run)), newest[0])
            canonical_ids = {row['observation_id'] for row in by_run[canonical['run_id']]}
            canonical_keys = {_combo(row) for row in by_run[canonical['run_id']] if _combo(row)}
            canonical_goods = {_goods_id(row) for row in by_run[canonical['run_id']] if _goods_id(row)}
            scoped = []
            for anchor in anchors:
                oid, anchor_run = anchor['observation_id'], run_map[anchor['run_id']]
                anchor_meta = meta[oid]
                matches = by_anchor[oid]
                latest_run_id = max((row['run_id'] for row in matches),
                                    key=lambda run_id: (*reversed(times[run_id]), run_id))
                latest_matches = sorted((row for row in matches if row['run_id'] == latest_run_id),
                                        key=lambda row: (row.get('view_order', 0), str(row['observation_id'])))
                latest = latest_matches[0] if len(latest_matches) == 1 else None
                canonical_matches = [row for row in matches if row['observation_id'] in canonical_ids]
                ambiguous = (latest is None or len(canonical_matches) > 1
                             or (_combo(anchor) in canonical_keys or _goods_id(anchor) in canonical_goods) and not canonical_matches)
                presence = ('presence_unresolved' if ambiguous else 'current_canonical' if canonical_matches
                            else 'not_observed_in_current_canonical' if _complete(canonical)
                            else 'not_observed_in_partial')
                item = {field: anchor.get(field) for field in CARD_FIELDS}
                item.update(anchor_meta)
                item.update({field: latest.get(field) if latest is not None else None for field in INTEREST_FIELDS})
                if latest is None:
                    item['want_pin_precision'] = 'ambiguous_identity'
                time = _time_evidence(anchor, anchor_run)
                item.update(clue_id=_clue_id(shop, oid), shop_id=shop, shop_name=anchor_run.get('shop_name'),
                            date=cutoff, cutoff_date=cutoff, first_observation_id=oid,
                            first_observed_date=_day(anchor_run), first_observed_run_id=anchor['run_id'],
                            first_run_complete=_complete(anchor_run), archived_anchor=oid not in canonical_ids,
                            clue_status=anchor_meta['discovery_status'], status=anchor_meta['discovery_status'],
                            basis=anchor_meta['discovery_basis'], reason=anchor_meta['discovery_reason'],
                            first_time_status='time_unverified' if not time['valid'] else
                                              'recorded' if time['basis'] == 'recorded_read_time' else 'run_window_only',
                            first_time_basis=time['basis'],
                            latest_observation_id=latest['observation_id'] if latest is not None else None,
                            latest_observation_ids=[row['observation_id'] for row in latest_matches],
                            latest_run_id=latest_run_id,
                            want_pin_observation_id=latest['observation_id'] if latest is not None else None,
                            latest_seen_date=_day(run_map[latest_run_id]),
                            current_run_id=canonical['run_id'], current_date=_day(canonical),
                            current_observation_ids=[row['observation_id'] for row in canonical_matches],
                            presence_status=presence, listing_date=None, listing_date_status='unverified')
                scoped.append(item)
            counts = Counter(item['clue_status'] for item in scoped)
            summaries.append(dict(shop_id=shop, shop_name=canonical.get('shop_name'), date=cutoff, cutoff_date=cutoff,
                                  run_id=canonical['run_id'], current_date=_day(canonical),
                                  latest_observed_run_id=newest[0]['run_id'],
                                  clue_count=len(scoped), new_clue_count=sum(counts[status] for status in NEW_STATUSES),
                                  after_complete_count=counts['first_observed_after_complete'],
                                  candidate_count=counts['first_observed_candidate'], unresolved_count=counts['identity_unresolved'],
                                  first_observed_today_count=sum(item['first_observed_date'] == cutoff for item in scoped),
                                  initial_catalogue_excluded_count=sum(meta[row['observation_id']]['discovery_status'] == 'initial_catalogue'
                                                                      for row in by_run[selected[0]['run_id']]),
                                  current_canonical_count=sum(item['presence_status'] == 'current_canonical' for item in scoped),
                                  archived_count=sum(item['presence_status'] != 'current_canonical' for item in scoped)))
            clues.extend(sorted(scoped, key=lambda item: (item['first_observed_date'], item['clue_id']), reverse=True))
    return {'warehouse_new_product_clues': clues, 'warehouse_new_product_summary': summaries}


def build_new_clue_queries(queries, discovery=None):
    result = build_new_product_clues(queries['runs']['rows'], queries['observations']['rows'], discovery=discovery)
    exported = {}
    for key, rows in result.items():
        source = deepcopy(queries['observations']['source'])
        source['files'] = list(dict.fromkeys([*source.get('files', []), str(Path(__file__).resolve()),
                                             str(Path(__file__).with_name('warehouse_discovery.py').resolve()),
                                             str(Path(__file__).with_name('interest_metrics.py').resolve())]))
        source.update(label='新增商品线索档案' if key.endswith('clues') else '新增商品线索概览',
                      classification='derived',
                      grain='one independent first-observation anchor per shop and cutoff date' if key.endswith('clues')
                            else 'one clue archive summary per shop and cutoff date',
                      sql=queries['runs']['source']['sql'] + ';\n' + queries['observations']['source']['sql'],
                      tables=['runs', 'shops', 'observations', 'image_tasks'],
                      filters=NEW_CLUE_LIMITATIONS[:3], caveats=NEW_CLUE_LIMITATIONS,
                      derivation='pdd_monitor.warehouse_new_clues.build_new_product_clues(runs, observations)',
                      metricDefinitions=[{'label': '新增商品线索（原卡首见，不等于上架）', 'definition': '；'.join(NEW_CLUE_LIMITATIONS),
                                          'sourceLineage': [{'tables': ['runs', 'observations']}]}])
        exported[key] = {'rows': rows, 'source': source, 'methods': [{'language': 'python',
            'code': 'from pdd_monitor.warehouse_new_clues import build_new_product_clues\nrows = build_new_product_clues(runs, observations)[' + repr(key) + ']'}]}
    return exported
