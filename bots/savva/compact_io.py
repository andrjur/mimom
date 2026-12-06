"""Small, factual per-stage token reports shared by both bots."""
LABELS = {'skills':'чтение инструкций', 'generate':'генерация изображений',
          'view':'открытие изображений', 'after_view':'ответ после изображений',
          'wait':'ожидание', 'web':'поиск источников', 'edit':'изменение файлов',
          'mixed':'несколько действий', 'answer':'ответ', 'child':'подагент',
          'image_child':'подагент проверки изображений', 'api':'ответ модели',
          'helper_analyst':'аналитик Gonka','helper_reviewer':'проверяющий Gonka'}


def amount(value):
    if type(value) is not int or value < 0: return '?'
    if value < 1000: return str(value)
    divisor, unit = (1000000,'M') if value>=1000000 else (1000,'k')
    precision=3 if unit=='M' else 1
    return (f'{value/divisor:.{precision}f}'.rstrip('0').rstrip('.'))+unit


def inventory_line(items, limit=None):
    groups = {}
    for row in items:
        if row.get('shared_with'):continue
        label = LABELS.get(row.get('stage')) or row.get('tool','инструмент')
        if row.get('shared_members'):
            label=' + '.join(LABELS.get(member,member) for member in row['shared_members'])+' (общий шаг)'
        key=(label,row.get('tool',''))
        count, incoming, outgoing = groups.get(key,(0,0,0))
        def add(old,value):
            return old+value if type(old) is int and type(value) is int and value>=0 else None
        groups[key]=(count+1,add(incoming,row.get('input_tokens')),add(outgoing,row.get('output_tokens')))
    # Rank by the sum of confirmed input and output, without a token threshold.
    # Unknown values remain unknown; shared response costs were grouped above.
    ordered=sorted(groups.items(),key=lambda pair: (
        -sum(v for v in pair[1][1:] if type(v) is int),pair[0]))
    selected=ordered if limit is None else ordered[:limit]
    parts=[]
    for (label,tool),(count,incoming,outgoing) in selected:
        parts.append(label+(' ×'+str(count) if count>1 else '')+' I/O '+amount(incoming)+'/'+amount(outgoing))
    hidden=len(ordered)-len(selected)
    heading=str(len(items))+' toolcalling'+(', топ-'+str(limit) if hidden else '')+': '
    return heading+'; '.join(parts)+('; ещё групп: '+str(hidden) if hidden else '') if parts else ''


def lines(rows):
    groups = {}
    for row in rows:
        label = LABELS.get(row.get('stage'))
        if not label: continue
        source = row.get('source', 'main')
        key = (label, source)
        item = groups.setdefault(key, {'input_tokens':0,'output_tokens':0,'known_in':True,'known_out':True,'count':0})
        item['count']+=1
        for field, flag in (('input_tokens','known_in'),('output_tokens','known_out')):
            value = row.get(field)
            if type(value) is int and value >= 0: item[field] += value
            else: item[flag] = False
    large = any(max(v['input_tokens'],v['output_tokens']) >= 40000 for v in groups.values())
    threshold = 40000 if large else 3000
    result = []
    for (label, source), item in groups.items():
        # A verified child is shown even at zero; unknown is never changed to zero.
        if source != 'subagent' and max(item['input_tokens'],item['output_tokens']) < threshold: continue
        incoming = item['input_tokens'] if item['known_in'] else None
        outgoing = item['output_tokens'] if item['known_out'] else None
        result.append(label+(' ×'+str(item['count']) if item['count']>1 else '')+' I/O '+amount(incoming)+'/'+amount(outgoing))
    return result
