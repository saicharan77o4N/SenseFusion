"""Select small attributed ESC-50 fireworks and knock proxies for evaluation."""
import csv,hashlib,io,json,re,sys,wave
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from prepare_esc50 import fetch, REVISION


def main():
    base=f'https://raw.githubusercontent.com/karolpiczak/ESC-50/{REVISION}'
    meta=fetch(base+'/meta/esc50.csv').decode('utf-8-sig')
    license_text=fetch(base+'/LICENSE').decode('utf-8')
    attribution={}
    for line in license_text.splitlines():
        m=re.match(r'- \[([^]]+)\.ogg\]:\s*(.*)',line)
        if m: attribution[m.group(1)]=m.group(2)
    chosen={c:[] for c in ('fireworks','door_wood_knock')}
    ids={c:set() for c in chosen}
    for row in csv.DictReader(io.StringIO(meta)):
        c=row['category']; key=row['filename'].rsplit('-',1)[0]
        if c in chosen and len(chosen[c])<3 and row['src_file'] not in ids[c] and key in attribution:
            chosen[c].append((row,attribution[key])); ids[c].add(row['src_file'])
    if any(len(v)!=3 for v in chosen.values()): raise RuntimeError('Attribution or distinct sources missing')
    root=ROOT/'data/audio/sources/esc50_demo'; result=[]
    total=0
    for category,items in chosen.items():
        for row,credit in items:
            filename=row['filename'];url=base+'/audio/'+filename;data=fetch(url);total+=len(data)
            if total>50_000_000: raise ValueError('Audio download budget exceeded')
            with wave.open(io.BytesIO(data),'rb') as a:
                count=a.getnframes(); rate=a.getframerate(); channels=a.getnchannels(); width=a.getsampwidth()
                if count<=0 or len(a.readframes(count))!=count*channels*width: raise ValueError('Invalid WAV')
            path=root/category/filename;path.parent.mkdir(parents=True,exist_ok=True)
            if path.exists() and path.read_bytes()!=data: raise ValueError('Existing audio differs')
            if not path.exists(): path.write_bytes(data)
            result.append({'path':path.relative_to(ROOT).as_posix(),'label':category,'source_url':url,
                           'source_recording_id':row['src_file'],'sha256':hashlib.sha256(data).hexdigest(),
                           'attribution':credit,'dataset_license':'CC BY-NC 3.0 (ESC-50)',
                           'note':'Fireworks are explosion-like proxy sounds; knocks are impact proxies, not structural failures.'})
    manifest={'repository_revision':REVISION,'metadata_url':base+'/meta/esc50.csv','license_url':base+'/LICENSE',
              'samples':result,'downloaded_audio_bytes':total}
    root.mkdir(parents=True,exist_ok=True)
    (root/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    print(json.dumps(manifest,indent=2))


if __name__=='__main__': main()
