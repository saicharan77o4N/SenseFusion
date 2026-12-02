"""Download one one-second audio segment from each of six source groups."""
import hashlib,json,wave,io
from pathlib import Path
from urllib.request import urlopen

ROOT=Path(__file__).resolve().parents[1]
REPO='imm61/itu-aris-lab-acoustic-drone-dataset'
REV='c17df31a416412b245f371f127716de3db679c0f'
BASE=f'https://huggingface.co/datasets/{REPO}/resolve/{REV}/'
def fetch(path):
    with urlopen(BASE+path,timeout=30) as r:return r.read(2_000_000)
def main():
    groups=json.loads(fetch('groups.json'));selected=[]
    for label in ('drone','background'):
        seen=set()
        for item in groups['segments']:
            if item['label']==label and item['group'] not in seen:
                selected.append(item);seen.add(item['group'])
                if len(seen)==3:break
        if len(seen)!=3:raise ValueError('Insufficient distinct source groups')
    root=ROOT/'data/audio/sources/itu_aris';root.mkdir(parents=True,exist_ok=True)
    items=[]
    for item in selected:
        data=fetch(item['file'])
        with wave.open(io.BytesIO(data),'rb') as a:
            if a.getnframes()<=0 or len(a.readframes(a.getnframes()))!=a.getnframes()*a.getnchannels()*a.getsampwidth():raise ValueError('Truncated WAV')
        dest=root/Path(item['file']).name
        if dest.exists() and dest.read_bytes()!=data:raise ValueError('Existing file differs')
        if not dest.exists():dest.write_bytes(data)
        items.append({**item,'local_path':dest.relative_to(ROOT).as_posix(),'url':BASE+item['file'],
                      'sha256':hashlib.sha256(data).hexdigest(),'license':'CC BY 4.0',
                      'attribution':'ITU ARIS Lab Acoustic Drone Dataset, İhsan Mert Muhacıroğlu and Tayfun Akgül; doi:10.1109/SIU71813.2026.11636719'})
    (root/'manifest.json').write_text(json.dumps({'revision':REV,'source':REPO,'notes':'Distinct intervals or background blocks from one continuous session; clips are not independent recording sessions.', 'samples':items},ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(items,ensure_ascii=True,indent=2))
if __name__=='__main__':main()
