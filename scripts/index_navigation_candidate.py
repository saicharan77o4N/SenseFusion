"""Read ZIP tails for directory indexing, without requesting scan members.

The fixed-size tails may contain compressed member bytes before the directory.
"""
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.prepare_newer_college import archive_index, Budget, SIZES, TAIL

def main():
    budget=Budget(); entries=[]; tails=[]
    for number,size in enumerate(SIZES,1):
        items=archive_index(number,size,budget)
        entries.extend(e for e in items if 1583836603182590976<=e[0]<1583836614182590976)
        tails.append({'archive':number,'start_byte':size-TAIL,'end_byte_inclusive':size-1,'total_bytes':size})
    entries.sort()
    out={'start_ns':1583836603182590976,'end_exclusive_ns':1583836614182590976,
         'tail_ranges':tails,'metadata_bytes_received':budget.received,
         'scans':[{'timestamp_ns':e[0],'archive':e[3],'filename':e[4],'compressed_bytes':e[5],
                   'uncompressed_bytes':e[6],'crc32':format(e[7],'08x'),'local_header_offset':e[8],
                   'fetch_end_inclusive_with_1024_margin':min(e[8]+e[5]+1024,SIZES[e[3]-1])-1} for e in entries]}
    out['estimated_member_bytes_with_margin']=sum(e['fetch_end_inclusive_with_1024_margin']-e['local_header_offset']+1 for e in out['scans'])
    (ROOT/'docs/NAVIGATION_CANDIDATE_ARCHIVE_INDEX.json').write_text(json.dumps(out,indent=2),encoding='utf-8')
    print('scans',len(entries),'archives',sorted(set(e[3] for e in entries)),'member_bytes',out['estimated_member_bytes_with_margin'],'metadata_bytes',budget.received)

if __name__=='__main__':main()
