"""Fetch pinned CTranslate2 Whisper Base files, checking published identities."""
from pathlib import Path
from urllib.request import urlopen
import hashlib

ROOT=Path(__file__).resolve().parents[1]
REVISION='ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66'
BASE=f'https://huggingface.co/Systran/faster-whisper-base/resolve/{REVISION}/'
FILES={'config.json':(2309,'git','867cf1a0fece1394e01d55e287ba2f09a577c046'),
       'model.bin':(145217532,'sha256','d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9'),
       'tokenizer.json':(2203239,'git','7818adb6de9fa3064d3ff81226fdd675be1f6344'),
       'vocabulary.txt':(459861,'git','c9074644d9d1205686f16d411564729461324b75')}


def main():
    root=ROOT/'models/audio/whisper_base_ct2';root.mkdir(parents=True,exist_ok=True)
    for name,(size,kind,expected) in FILES.items():
        path=root/name
        if path.exists():data=path.read_bytes()
        else:
            with urlopen(BASE+name,timeout=120) as response:data=response.read(size+1)
        actual=hashlib.sha256(data).hexdigest() if kind=='sha256' else hashlib.sha1(f'blob {len(data)}\0'.encode()+data).hexdigest()
        if len(data)!=size or actual!=expected:raise ValueError(f'Published identity mismatch: {name}')
        if not path.exists():path.write_bytes(data)
        print(name,len(data),'sha256',hashlib.sha256(data).hexdigest(),flush=True)
if __name__=='__main__':main()
