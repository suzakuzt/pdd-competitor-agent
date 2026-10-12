"""Existing-shop evidence inside the original Agent confirmation envelope."""
from copy import deepcopy


def duplicate_confirmation(collection, targets):
    check = getattr(collection, 'check_duplicate', None)
    # Older execution adapters have no preflight capability. Do not invent
    # an existing-shop assertion for such adapters.
    if not callable(check):
        return {}
    if not 1 <= len(targets) <= 50:
        raise ValueError('请核对本次采集店铺清单。')
    matches = []
    seen = set()
    for target in targets:
        sid = target['shop_id']
        if sid in seen:
            raise ValueError('采集清单包含重复店铺，请重新核对。')
        seen.add(sid)
        code, result = check({'shop_id': sid})
        if code != 200 or result.get('status') != 'ok':
            raise ValueError('已有店铺记录暂未核对，先查看进度再准备采集。')
        if result.get('result') == 'identity_conflict':
            raise ValueError('店铺身份存在冲突，请先核对已有记录。')
        for row in result.get('matches', []):
            if row.get('shop_id') != sid:
                raise ValueError('已有记录与本次店铺不一致，请重新核对。')
            if row.get('deleted'):
                raise ValueError('这家店已移除，请先核对恢复操作。')
            if row.get('active_job'):
                raise ValueError(f'「{target["shop_name"]}」已有采集或核验任务，请先查看原任务进度；没有重复发起采集。')
            if any(item['shop_id'] == sid for item in matches):
                continue
            matches.append(deepcopy(row))
    if not matches:
        return {}
    history = sum(bool(row.get('history_count')) for row in matches)
    note = f'其中 {history} 家已有采集数据，本次更新会保留历史。' if history else '这些店铺已有登记，本次继续采集，不会重复新增店铺。'
    return {'duplicate_checks': matches, 'duplicate_notice': note,
            'confirmation_label': '确认更新' if history else '确认采集'}
