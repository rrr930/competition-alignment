"""Local writing observations and evidence queues for a host-led modeling review.

No AI detector, authorship classifier, award predictor, network call or code execution.
Counts describe extracted text; the host must judge context and applicable rules.
"""
from __future__ import annotations

import math
import re
from collections import Counter

from benchmarks import document_hashes


PHRASES = ('值得注意的是', '综上所述', '由此可见', '在此基础上', '进一步分析表明',
           '有效地', '显著地', '极大地', '本文提出', '本文采用', '综合以上分析', '结果表明')

# The user-provided prompts supply review topics, not official requirements or
# empirically validated cutoffs. Every queue remains pending until reviewed.
STYLE = [
    ('词汇重复', '综上所述|由此可见|本文采用|结果表明', '重复套话是否影响信息密度'),
    ('句式与可读性', '。|！|？', '拆开难读长句，保留条件与逻辑'),
    ('段落组织', '首先|其次|最后|然后', '段落是否各自表达具体内容'),
    ('逻辑与边界', '因此|因而|所以|局限|可能', '因果解释、适用条件与局限是否有依据'),
    ('选型与取舍', '选择|对比|参数|权衡|试验', '方法和参数选择能否由记录解释'),
    ('数值表述', r'\d|误差|置信|显著', '精度、误差范围和改进幅度是否有支撑'),
    ('图表解释', r'图\s*\d|表\s*\d', '图表说明是否与实际数据对应'),
    ('结构与结论', '摘要|结论|总结|附录', '摘要、正文和结论是否一致'),
    ('引用针对性', r'参考文献|文献|\[\d+\]', '引文是否支持对应观点'),
    ('摘要信息', '摘要|关键词', '是否说明问题、方法、结果与适用边界'),
    ('论证支撑', '检验|基线|创新|灵敏|稳健', '补充适合本题的证据而非凑数量'),
    ('赛题适配', '目标|约束|预测|优化|分类|评价', '依据赛题内容判断方法适配，不按题号猜类型'),
]
COMPLIANCE = [
    ('AI使用声明', r'人工智能|AI|ChatGPT|DeepSeek|大模型', '核对本届声明要求及实际使用范围'),
    ('最终表述与核验', r'AI|生成|改写|核验|审核', '核对输出如何审核与使用，文风不能证明作者身份'),
    ('模型与公式来源', r'模型|公式|推导|引用', '逐个核对核心公式的推导或可靠来源'),
    ('AI工具引用信息', r'AI|版本|型号|机构|发布', '按适用条款核对工具信息，不能统一套四项强制规则'),
    ('数据分析标注', r'AI|数据分析|注释|图表', '确认确有AI辅助分析，再核对适用标注要求'),
    ('代码辅助声明', r'AI|代码|程序|编程', '只读核对原代码及声明，不执行代码；位置要求以通知为准'),
    ('输入与输出处理记录', r'提示词|prompt|输入|输出|框架|超参数', '仅在赛题要求时检查必交记录，保留触发条件'),
    ('独立思考与过程证据', r'选型|选择|推导|参数|尝试|取舍', '核对过程记录，缺少表述不能证明AI主导'),
    ('数据与文献可追溯', r'数据|来源|参考文献|图表|doi', '核对数据来源、真实文献与图表，不把搜索失败当虚构'),
]
QUALITY = [
    ('摘要与结构', '摘要|关键词|结论', '问题、方法、关键结果、结论是否完整对应'),
    ('假设与符号', '假设|符号|单位', '假设有依据并与模型对应，符号及单位统一'),
    ('建模与推导', '模型|公式|推导|约束', '模型适配赛题，目标与约束完整，关键推导可复核'),
    ('创新与对比', '创新|改进|对比|基线', '相对已有方法的差异及改进效果有证据'),
    ('模型检验', '灵敏|敏感|稳健|鲁棒|误差|验证|消融', '选用适合任务的检验，不强制每题使用相同指标'),
    ('结果与图表', r'结果|图\s*\d|表\s*\d', '各问结果齐全，图表、正文、附录数据一致'),
    ('参考文献与工具引用', '参考文献|文献|AI|版本', '核对引用与来源，数量不当作质量阈值'),
    ('AI使用与原创过程', 'AI|人工智能|选择|参数|试验', '按本届规则核对AI使用和过程证据'),
    ('优秀作品差距', '基线|创新|检验|伪代码|技术路线', '有真实全文和获奖来源时对比，不存在通用国一标配'),
    ('版式与格式', '摘要|正文|附录', '仅检查本届通知或模板实际要求'),
    ('公式编号', r'式\s*[（(]?\d|公式', '逐项核对编号和交叉引用'),
    ('图表引用', r'图\s*\d|表\s*\d', '核对编号、引用顺序、标题、单位与数据'),
    ('目录对应', '目录|第[一二三四五六七八九十]章', '有目录时核对结构；无目录要求不能判缺件'),
    ('页码与范围', '页码|正文|附录', '区分物理页、正文、附录及适用例外'),
    ('文内引注对应', r'参考文献|\[\d+\]', '文内引注与文后条目逐一对应'),
    ('附录与复现材料', r'附录|代码|源程序|\.py|\.m|\.xlsx|数据', '核对附件列表、原文件、依赖与运行说明'),
]


def _segments(documents, role):
    for doc in documents:
        if doc.get('role') != role:
            continue
        for segment in doc.get('segments', []):
            text = segment.get('text', '')
            if isinstance(text, str) and text.strip():
                yield {'document_id': doc['id'], 'segment_id': segment['id'],
                       'location': segment.get('location', ''), 'text': text}


def _refs(segments, pattern, limit=4):
    refs = []
    expression = re.compile(pattern, re.I)
    for segment in segments:
        match = expression.search(segment['text'])
        if not match:
            continue
        start = max(0, match.start() - 70)
        refs.append({key: segment[key] for key in ('document_id', 'segment_id', 'location')} |
                    {'quote': segment['text'][start:start + 240]})
        if len(refs) == limit:
            break
    return refs


def _queue(definitions, submissions, rules=None):
    items = []
    for title, pattern, focus in definitions:
        item = {'title': title, 'status': 'pending_review', 'focus': focus,
                'candidate_refs': _refs(submissions, pattern)}
        if rules is not None:
            item['rule_candidates'] = _refs(rules, pattern)
            item['applicability'] = 'unconfirmed'
        items.append(item)
    return items


def _observations(doc):
    text = doc.get('text') or '\n'.join(segment.get('text', '') for segment in doc.get('segments', []))
    characters = len(re.sub(r'\s', '', text))
    sentences = [re.sub(r'\s', '', part) for part in re.split(r'[。！？!?\n]+', text) if re.sub(r'\s', '', part)]
    paragraphs = [re.sub(r'\s', '', part) for part in text.splitlines() if re.sub(r'\s', '', part)]
    lengths = [len(part) for part in paragraphs]
    mean = sum(lengths) / len(lengths) if lengths else 0
    deviation = math.sqrt(sum((value - mean) ** 2 for value in lengths) / len(lengths)) if lengths else None
    counts = {phrase: text.count(phrase) for phrase in PHRASES}
    repeated = Counter(paragraphs)
    return {'document_id': doc['id'], 'name': doc.get('name', doc['id']),
            'scope': '仅当前提取文字（可能含代码、附录或节选），不是全文完整性证明',
            'readable': bool(characters), 'character_count': characters, 'sentence_count': len(sentences),
            'mean_sentence_length': round(sum(map(len, sentences)) / len(sentences), 2) if sentences else None,
            'long_sentence_count': sum(len(part) > 40 for part in sentences), 'long_sentence_definition': '超过40个非空白字符，仅作可读性统计',
            'de_count': text.count('的'), 'de_ratio': round(text.count('的') / characters, 4) if characters else None,
            'paragraph_count': len(paragraphs), 'paragraph_length_std': round(deviation, 2) if deviation is not None else None,
            'paragraph_length_cv': round(deviation / mean, 4) if mean else None,
            'phrase_counts': {phrase: count for phrase, count in counts.items() if count},
            'repeated_paragraph_count': sum(count - 1 for count in repeated.values() if count > 1),
            'warnings': list(doc.get('warnings', []))}


def build_math_audit(documents):
    submissions = list(_segments(documents, 'submission'))
    rules = list(_segments(documents, 'rules'))
    observations = [_observations(doc) for doc in documents if doc.get('role') == 'submission']
    return {'schema_version': 1, 'profile': 'math-modeling', 'document_hashes': document_hashes(documents),
            'status': 'pending_host_review', 'observations': observations,
            'style': _queue(STYLE, submissions), 'ai_compliance': _queue(COMPLIANCE, submissions, rules),
            'quality': _queue(QUALITY, submissions),
            'award_reference': {'status': 'not_estimated', 'message': '由宿主阅读论文后给出明确的主观获奖等级、简短依据及首要短板，填写 review.award_prediction；全文或关键结果不足时说明待补材料。这里的统计不自动判奖。'},
            'notice': '这些是写作统计与待核查线索，不是AI率、违规结论或质量分。关键词出现和缺失均不能代替阅读原文。'}
