"""Compare Transformers AST features with official TorchAudio Kaldi Python code.

The reference wheel is inspected but not installed. Its hash is pinned; no
native TorchAudio extension is loaded. This script requires existing PyTorch.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import types
import warnings
import zipfile
from unittest.mock import patch

import numpy as np
import torch
from transformers import ASTFeatureExtractor, ASTForAudioClassification

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.acquisition.simulate_audio import read_audio

WHEEL_HASH='c3a9228e74828810bc7afcf6cc3df5bd8f6557ba07fc73d14d66c981b221b3ab'
CODE_HASH='6d2eea2604b793c14ad5190c88d1283f7ab4c618de57f57844743d8e8feba8e3'


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--wheel',type=Path,default=ROOT/'outputs/ast_frontend_reference/torchaudio-2.11.1+cu132-py3-none-win_amd64.whl')
    args=p.parse_args()
    if hashlib.sha256(args.wheel.read_bytes()).hexdigest()!=WHEEL_HASH:raise ValueError('Reference wheel checksum mismatch')
    with zipfile.ZipFile(args.wheel) as z: code=z.read('torchaudio/compliance/kaldi.py')
    if hashlib.sha256(code).hexdigest()!=CODE_HASH:raise ValueError('Reference source checksum mismatch')
    # Only fbank is called; this module's torchaudio.functional dependency is
    # used solely by MFCC, not by fbank. No binary extension is imported.
    module=types.ModuleType('kaldi_reference')
    with patch.dict(sys.modules,{'torchaudio':types.ModuleType('torchaudio')}):
        exec(compile(code,'official_torchaudio_kaldi.py','exec'),module.__dict__)
    path=ROOT/'models/audio/ast_audioset'
    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter('always')
        extractor=ASTFeatureExtractor.from_pretrained(path,local_files_only=True,trust_remote_code=False)
    model=ASTForAudioClassification.from_pretrained(path,local_files_only=True,use_safetensors=True,trust_remote_code=False).eval().to('cuda')
    sources=[ROOT/'data/audio/sources/esc50/coughing/1-19111-A-24.wav',
             ROOT/'data/audio/sources/esc50/crackling_fire/1-17742-A-12.wav',
             ROOT/'data/audio/sources/esc50/glass_breaking/1-84536-A-39.wav']
    inputs=[(p.name,read_audio(str(p),16000)) for p in sources]
    inputs += [('silence',np.zeros(16000,np.float32)),('seeded_noise',np.random.default_rng(42).normal(0,.1,16000).astype(np.float32))]
    results=[]
    for name,samples in inputs:
        samples=np.clip(samples,-1,1).astype(np.float32)
        # Original AST loader removes global DC before Kaldi fbank.
        centered=samples-samples.mean()
        ref=module.fbank(torch.from_numpy(centered).unsqueeze(0),htk_compat=True,sample_frequency=16000,
                         use_energy=False,window_type='hanning',num_mel_bins=128,dither=0.0,frame_shift=10)
        frames=ref.shape[0]
        ref=torch.nn.functional.pad(ref[:1024],(0,0,0,max(0,1024-frames)))
        ref=(ref-extractor.mean)/(extractor.std*2)
        x=extractor(centered,sampling_rate=16000,return_tensors='pt').input_values[0]
        delta=(x-ref).abs()
        with torch.inference_mode():
            scores=torch.sigmoid(model(input_values=torch.stack((x,ref)).to('cuda')).logits).cpu()
        diff=(scores[0]-scores[1]).abs()
        results.append({'sample':name,'frames':frames,'feature_max_abs':float(delta.max()),
                        'feature_mean_abs':float(delta.mean()),'score_max_abs':float(diff.max()),
                        'score_mean_abs':float(diff.mean())})
    mel=extractor.mel_filters
    reference_mel,_=module.get_mel_banks(128,512,16000,20,0,100,-500,1)
    result={'reference':'PyTorch TorchAudio 2.11.1 official wheel, Python Kaldi fbank',
            'wheel_sha256':WHEEL_HASH,'kaldi_source_sha256':CODE_HASH,'reference_centering':'waveform minus global mean',
            'numpy_zero_mel_filters':np.flatnonzero(np.max(mel,axis=0)==0).tolist(),
            'reference_zero_mel_filters':torch.nonzero(reference_mel.max(dim=1).values==0).flatten().tolist(),
            'warning_messages':[str(w.message) for w in captured], 'comparisons':results}
    out=ROOT/'outputs/ast_frontend_reference';out.mkdir(parents=True,exist_ok=True)
    (out/'comparison.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,indent=2))


if __name__=='__main__': main()
