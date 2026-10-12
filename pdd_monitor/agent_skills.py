"""Small, locally maintained workflow skills for the deployed business Agent.

Only the named text bundles below can be loaded. They extend instructions, not
tool permissions. No external plugin discovery, Python import or shell execution.
"""
from pathlib import Path
import hashlib
import re


ROOT = Path(__file__).resolve().parents[1] / 'agent_skills'
SKILLS = {
    'selection-follow': {'label': '选品与跟品', 'action': 'query'},
    'growth-review': {'label': '增长核对', 'action': 'query'},
    'data-quality': {'label': '数据核验', 'action': 'query'},
    'shop-directory': {'label': '店铺目录', 'action': 'directory'},
}


def load_skill(name):
    if type(name) is not str or name not in SKILLS:
        raise ValueError('这项分析能力尚未接入。')
    path = ROOT / name / 'SKILL.md'
    if path.resolve().parent != ROOT.resolve() / name:
        raise ValueError('分析能力文件位置不匹配。')
    try:
        raw = path.read_bytes()
        if len(raw) > 12000:
            raise ValueError('分析能力说明超出长度。')
        source = raw.decode('utf-8')
    except (OSError, UnicodeError) as error:
        raise ValueError('分析能力文件暂时不可用。') from error
    match = re.fullmatch(r'---\r?\nname: ([a-z0-9-]+)\r?\ndescription: ([^\r\n]+)\r?\n---\r?\n([\s\S]+)', source)
    if not match or match[1] != name or not match[2].strip() or len(match[2]) > 240:
        raise ValueError('分析能力说明格式无效。')
    return dict(id=name, **SKILLS[name], description=match[2].strip(),
                instructions=match[3].strip(), sha256=hashlib.sha256(raw).hexdigest())


def skill_catalog():
    """Discovery metadata only; never includes local business data."""
    return [{key: value for key, value in load_skill(name).items()
             if key in ('id', 'label', 'action', 'description')} for name in SKILLS]


def skills_for_observations(observations):
    # Callers must first validate observation rows through safe_observations.
    tools = {row['tool'] for row in observations}
    signals = {signal for row in observations for signal in row['signals']}
    primary = 'growth-review' if tools & {'compare_growth', 'trends', 'card'} else 'selection-follow'
    names = [primary]
    if tools & {'context'} or signals & {'missing_days', 'incomplete_reference', 'stale_data', 'identity_unverified',
                                      'provisional_identity', 'no_history', 'no_products', 'source_unavailable'}:
        names.append('data-quality')
    return [load_skill(name) for name in names]


def skill_instructions(observations):
    return '\n\n'.join(f"当前工作方法：{row['label']}\n{row['instructions']}"
                         for row in skills_for_observations(observations))
