"""Local source intake: provided transcript, YouTube captions/cache, or local ASR."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'bot-runtime-deps'))
sys.path.append(str(ROOT/'bot-asr-deps'))
from transcript_context import archive
import youtube_sources


def main():
    p=argparse.ArgumentParser();p.add_argument('--source',required=True);p.add_argument('--transcript');p.add_argument('--transcript-type',choices=['user_supplied_transcript','browser_export'],default='user_supplied_transcript');p.add_argument('--user',required=True);p.add_argument('--query',default='')
    args=p.parse_args()
    if not args.user.isdigit():p.error('Numeric user ID required')
    ids=youtube_sources.video_ids(args.source)
    local=Path(args.source) if not ids else None
    if local and (not local.is_absolute() or not local.is_file()):p.error('Existing absolute source path required')
    fingerprint=ids[0] if ids else hashlib.sha256(local.read_bytes()).hexdigest()
    folder=ROOT/'private/source-packets'/args.user/fingerprint
    folder.mkdir(parents=True,exist_ok=True)
    def asr(source,target):
        from long_audio import transcribe
        return transcribe(source,target)
    if args.transcript:
        supplied=Path(args.transcript)
        if not supplied.is_absolute() or not supplied.is_file():p.error('Existing absolute transcript path required')
        text=supplied.read_text(encoding='utf-8-sig');method=args.transcript_type
        if ids:
            from reliable_delivery import atomic_json
            cache=ROOT/'youtube-cache'/args.user/(ids[0]+'.json');cache.parent.mkdir(parents=True,exist_ok=True)
            atomic_json(cache,{'video_id':ids[0],'source':method,'text':text,'source_path':str(supplied)})
    elif ids:
        saved=youtube_sources.fetch(ids[0],args.user,folder,asr)
        text=saved.get('text','');method=saved['source']
        if not text:raise SystemExit('Transcript unavailable; inspect saved browser-request.json. No content invented.')
    elif local.suffix.lower() in ('.txt','.md','.srt','.vtt'):
        text=local.read_text(encoding='utf-8-sig');method='local_text'
    else:text=asr(local,folder/'asr');method='local_asr'
    packet=archive(text,folder,args.query)
    (folder/'context.txt').write_text(packet,encoding='utf-8')
    report={'source':args.source,'method':method,'full_bytes':len(text.encode()),'context_bytes':len(packet.encode()),
            'transcript_sha256':hashlib.sha256(text.encode()).hexdigest(),'context':str(folder/'context.txt'),
            'full_text':str(folder/'prepared-transcript.txt'),'asr_needed':method in ('local_asr','local_whisper')}
    (folder/'manifest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False))

if __name__=='__main__':main()
