"""Fetch indexed ZIP members by validated byte ranges, never full archives."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
import zlib

ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from scripts.prepare_newer_college import BASE,SHORT,SIZES,REVISION,Budget,fetch,atomic_write

DATA=ROOT/'data/lidar/newer_college_extended'
INDEX=ROOT/'docs/NAVIGATION_CANDIDATE_ARCHIVE_INDEX.json'

def prepare(entry,budget):
    name=entry['filename']; match=re.fullmatch(r'ouster_scan/cloud_(\d+)_(\d+)\.pcd',name)
    if not match or int(match[1])*1_000_000_000+int(match[2])!=entry['timestamp_ns']: raise ValueError('Invalid member timestamp')
    size=entry['uncompressed_bytes']; crc=int(entry['crc32'],16); path=DATA/Path(name).name
    if path.exists(): raw=path.read_bytes()
    else:
        n=entry['archive']; start=entry['local_header_offset']; end=entry['fetch_end_inclusive_with_1024_margin']; total=SIZES[n-1]
        if not 1<=n<=10 or not 0<=start<=end<total or end-start+1>=total: raise ValueError('Invalid byte range')
        remote=SHORT+f'raw_format/ouster_zip_files/ouster_scan-{n:03d}.zip'
        block=fetch(BASE+remote+'?download=true',budget,end-start+1,start,total)
        sig,_,flags,method,_,_,_,_,_,namelen,extralen=struct.unpack('<IHHHHHIIIHH',block[:30])
        if sig!=0x04034b50 or flags&1 or method!=8 or block[30:30+namelen].decode()!=name: raise ValueError('Invalid ZIP member')
        offset=30+namelen+extralen; compressed=entry['compressed_bytes']
        if offset+compressed>len(block): raise ValueError('Incomplete ZIP range')
        decoder=zlib.decompressobj(-15); raw=decoder.decompress(block[offset:offset+compressed],size+1)
        if not decoder.eof or decoder.unused_data: raise ValueError('Invalid deflate stream')
    if len(raw)!=size or zlib.crc32(raw)!=crc or not raw.startswith(b'# .PCD') or b'DATA binary\n' not in raw[:2048]: raise ValueError('PCD integrity failed')
    if not path.exists(): atomic_write(path,raw)
    return {'path':path.relative_to(ROOT).as_posix(),'seconds':int(match[1]),'nanoseconds':int(match[2]),
            'bytes':size,'sha256':hashlib.sha256(raw).hexdigest(),'zip_crc32':entry['crc32'],'point_count':65536,
            'source_archive':BASE+SHORT+f"raw_format/ouster_zip_files/ouster_scan-{entry['archive']:03d}.zip",
            'archive_header_offset':entry['local_header_offset']}

def main():
    idx=json.loads(INDEX.read_text(encoding='utf-8')); entries=idx['scans']
    stamps=[e['timestamp_ns'] for e in entries]
    if len(entries)!=109 or len(set(stamps))!=109 or stamps!=sorted(stamps) or any(not idx['start_ns']<=t<idx['end_exclusive_ns'] for t in stamps): raise ValueError('Unexpected archive index')
    DATA.mkdir(parents=True,exist_ok=True); budget=Budget()
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        scans=list(pool.map(lambda e:prepare(e,budget),entries))
    manifest={'dataset':'Newer College 2020 short experiment, extended 12–23 s','revision':REVISION,
              'repository':'ori-drs/newer_college_dataset','provenance':'Pinned original PCD archive members; CRC and SHA-256 verified.',
              'coordinate_frame_notes':'os1_lidar strongly supported by beam geometry; original header remains unverified.',
              'first_timestamp_ns':stamps[0],'last_timestamp_ns':stamps[-1],'scans':scans}
    out=ROOT/'data/trajectories/newer_college/manifest_extended_12_23.json'
    out.write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    print('verified scans',len(scans),'received bytes',budget.received,'manifest',out,flush=True)

if __name__=='__main__':main()
