"""Download only 24 small, individually requested FLAME 3 image quartets' components."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen
import hashlib
import io
import json
import threading
import zipfile

import cv2
import numpy as np
from PIL import Image, ExifTags

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data/flame3/sycan_24'
BASE = 'https://www.kaggle.com/api/v1/datasets/download/brycehopkins/flame-3-computer-vision-subset-sycan-marsh/'
PREFIX = 'FLAME 3 CV Dataset (Sycan Marsh)/'
LIMIT = 50_000_000
transfer = 0
lock = threading.Lock()
manifest_path = OUT / 'manifest.json'
expected_hashes = {}
if manifest_path.exists():
    existing = json.loads(manifest_path.read_text(encoding='utf-8'))
    for pair in existing['pairs']:
        for kind in ('rgb_corrected', 'thermal_tiff', 'thermal_jpg'):
            item = pair[kind]
            expected_hashes[item['path']] = item['sha256']

def fetch(label, idx, kind, folder, extension):
    global transfer
    src = f'{label}/{folder}/{idx:05}.{extension}'
    url = BASE + quote(PREFIX + src, safe='') + '?datasetVersionNumber=1'
    dest = OUT / label / kind / f'{idx:05}.{extension}'
    if dest.exists():
        data = dest.read_bytes()
        key = str(dest.relative_to(ROOT)).replace('\\', '/')
        if key not in expected_hashes or hashlib.sha256(data).hexdigest() != expected_hashes[key]:
            raise ValueError(f'Cannot verify existing file against manifest: {dest}')
    else:
        with urlopen(url, timeout=60) as response:
            declared = response.headers.get('Content-Length')
            if response.status != 200 or declared is None or int(declared) > 2_000_000:
                raise ValueError(f'Unexpected response for {src}')
            size = int(declared)
            with lock:
                if transfer + size > LIMIT:
                    raise ValueError('Transfer budget exceeded')
                transfer += size
            data = response.read(size + 1)
            if len(data) != size:
                raise ValueError(f'Truncated response for {src}')
    if data[:2] == b'PK':
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            entries = z.infolist()
            if len(entries) != 1 or Path(entries[0].filename).name != f'{idx:05}.{extension}' or entries[0].file_size > 2_000_000:
                raise ValueError(f'Unexpected archive for {src}')
            data = z.read(entries[0])  # verifies CRC
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.read_bytes() != data:
        raise ValueError(f'Existing file differs: {dest}')
    if not dest.exists():
        dest.write_bytes(data)
    im = Image.open(io.BytesIO(data))
    exif = im.getexif()
    try:
        exif_ifd = exif.get_ifd(34665)
    except (KeyError, TypeError, AttributeError):
        exif_ifd = {}
    times = {ExifTags.TAGS.get(k, str(k)): str(v) for k, v in list(exif.items()) + list(exif_ifd.items()) if k in (306, 36867, 36868, 36880, 36881, 36882, 37520, 37521, 37522)}
    row = {'path':str(dest.relative_to(ROOT)).replace('\\','/'), 'source_url':url, 'sha256':hashlib.sha256(data).hexdigest(), 'size_bytes':len(data), 'mode':im.mode, 'dimensions':list(im.size), 'exif_time_fields':times}
    if kind == 'thermal_tiff':
        a=np.asarray(im)
        cv=cv2.imdecode(np.frombuffer(data,dtype=np.uint8),cv2.IMREAD_UNCHANGED)
        if cv is None or a.shape != cv.shape or not np.array_equal(a,cv,equal_nan=True):
            raise ValueError(f'Pillow/OpenCV disagreement for {src}')
        valid = np.isfinite(a)
        row.update(dtype=str(a.dtype), finite_pixels=int(valid.sum()), invalid_pixels=int((~valid).sum()), min_c=float(a[valid].min()) if valid.any() else None, max_c=float(a[valid].max()) if valid.any() else None, pillow_opencv_exact=True)
    return label, idx, kind, row

specs = [('rgb_corrected','RGB/Corrected FOV','JPG'),('thermal_tiff','Thermal/Celsius TIFF','TIFF'),('thermal_jpg','Thermal/Raw JPG','JPG')]
jobs = [(label,idx,*spec) for label in ('Fire','No Fire') for idx in range(1,13) for spec in specs]
rows = {}
with ThreadPoolExecutor(max_workers=4) as pool:
    futures = [pool.submit(fetch,*job) for job in jobs]
    for future in as_completed(futures):
        label, idx, kind, item = future.result()
        rows.setdefault((label,idx),{})[kind] = item
        print('validated',label,idx,kind,flush=True)
manifest = {'dataset':'FLAME 3 CV subset, Sycan Marsh', 'distribution':'Kaggle version 1, MIT as listed', 'citation':'Hopkins et al., FLAME 3, IEEE DataPort (2024), doi:10.21227/w0mz-aq48', 'purpose':'Independent recorded dataset, not synchronized with the FLAME 2 mission.', 'selection':'First 12 numbered IDs per class; temporal consecutiveness is not assumed.', 'transfer_bytes_this_run':transfer, 'pairs':[{'class':label,'id':f'{idx:05}',**rows[(label,idx)]} for label in ('Fire','No Fire') for idx in range(1,13)]}
OUT.mkdir(parents=True,exist_ok=True)
if not manifest_path.exists():
    manifest_path.write_text(json.dumps(manifest,indent=2),encoding='utf-8')
print('transfer',transfer,'pairs',len(manifest['pairs']))
