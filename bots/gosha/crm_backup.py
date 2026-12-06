"""Private local CRM snapshots with pagination. No bot tokens in the backup."""
import datetime as dt
import json
from pathlib import Path
from urllib.parse import quote
import deploy_crm as d


def backup():
    config=d.config()
    result={'version':1,'created_at':dt.datetime.now(dt.timezone.utc).isoformat(),'tables':{}}
    for name,table in config['tables'].items():
        if name=='snapshots':continue
        rows=[];cursor=None
        while True:
            response=d.api('GET','/data-tables/'+table+'/rows?limit=250'+('&cursor='+quote(cursor,safe='') if cursor else ''))
            rows.extend(response['data']);cursor=response.get('nextCursor')
            if not cursor:break
        result['tables'][name]={'schema':d.SCHEMAS[name],'rows':rows}
    folder=d.ROOT/'private/crm-backups';folder.mkdir(parents=True,exist_ok=True)
    path=folder/(dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d')+'.json')
    path.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    loaded=json.loads(path.read_text(encoding='utf-8'))
    assert loaded==result
    return {k:len(v['rows']) for k,v in loaded['tables'].items()}


if __name__=='__main__':
    try:print(json.dumps(backup(),ensure_ascii=False))
    except Exception as exc:raise SystemExit('CRM backup failed: '+type(exc).__name__)
