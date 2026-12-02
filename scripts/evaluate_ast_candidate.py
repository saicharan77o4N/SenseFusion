"""Compare AST and YAMNet on existing five-second ESC-50 clips."""
import hashlib
import json
from pathlib import Path
import sys
import time

import numpy as np
import torch
from transformers import ASTFeatureExtractor, ASTForAudioClassification

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.acquisition.audio_sensor import AudioSelection, AudioWindow
from src.acquisition.simulate_audio import read_audio
from src.perception.audio_detector import AudioDetector

PATH=ROOT/'models/audio/ast_audioset'
HASH='79035191dbd2263b338beb72f52c963c2da578b327b6e980670ea372e732d452'
EXPECTED={'coughing':('Cough',), 'crackling_fire':('Fire','Crackle'), 'siren':('Siren','Police car (siren)','Ambulance (siren)','Fire engine, fire truck (siren)'),
          'helicopter':('Helicopter',),'engine':('Engine','Aircraft engine','Light engine (high frequency)','Medium engine (mid frequency)','Heavy engine (low frequency)'),
          'glass_breaking':('Glass','Shatter','Breaking'),
          'scream_effect':('Screaming',), 'fireworks_proxy':('Explosion','Fireworks'),
          'knock_proxy':('Knock','Bang'), 'normal_speech_control':('Screaming','Shout','Explosion'),
          'drone_rotor':('Aircraft','Aircraft engine','Propeller, airscrew','Helicopter'),
          'drone_background_control':('Aircraft','Aircraft engine','Propeller, airscrew','Helicopter')}


def source_paths(category):
    if category=='scream_effect': return sorted((ROOT/'data/audio/sources/commons').glob('Scream-*.wav'))
    if category=='normal_speech_control': return [ROOT/'data/audio/sources/commons/Speech Prosody audio example.wav']
    if category=='fireworks_proxy': return sorted((ROOT/'data/audio/sources/esc50_demo/fireworks').glob('*.wav'))
    if category=='knock_proxy': return sorted((ROOT/'data/audio/sources/esc50_demo/door_wood_knock').glob('*.wav'))
    if category=='drone_rotor': return sorted((ROOT/'data/audio/sources/itu_aris').glob('drone_*.wav'))
    if category=='drone_background_control': return sorted((ROOT/'data/audio/sources/itu_aris').glob('background_*.wav'))
    return sorted((ROOT/'data/audio/sources/esc50'/category).glob('*.wav'))


def rms(x): return float(np.sqrt(np.mean(np.asarray(x,np.float64)**2)))


def main():
    if hashlib.sha256((PATH/'model.safetensors').read_bytes()).hexdigest()!=HASH:
        raise ValueError('AST model checksum mismatch')
    if not torch.cuda.is_available(): raise RuntimeError('CUDA is unavailable')
    started=time.perf_counter()
    extractor=ASTFeatureExtractor.from_pretrained(PATH,local_files_only=True,trust_remote_code=False)
    model=ASTForAudioClassification.from_pretrained(PATH,local_files_only=True,use_safetensors=True,trust_remote_code=False).eval().to('cuda')
    torch.cuda.synchronize()
    load_ms=(time.perf_counter()-started)*1000
    labels=[model.config.id2label[i] for i in range(len(model.config.id2label))]
    yam=AudioDetector()
    background=read_audio(str(ROOT/'data/audio/sources/esc50/engine/1-18527-A-44.wav'),16000)
    np.clip(background,-1,1,out=background)
    rows=[]
    for category, expected in EXPECTED.items():
        for path in source_paths(category):
            event=read_audio(str(path),16000); np.clip(event,-1,1,out=event)
            # Pad short standalone sound effects with trailing silence; never use future audio.
            if len(event)<16000: event=np.pad(event,(0,16000-len(event)))
            noise=np.resize(background,len(event))
            for condition in ('clean','0dB_engine'):
                component=np.zeros_like(event) if condition=='clean' else noise*(rms(event)/rms(noise))
                mixed=event+component
                gain=max(1.,float(np.max(np.abs(mixed))),float(np.max(np.abs(component))))
                mixed=np.asarray(mixed/gain,np.float32)
                # Model sees only the causal prefix at clip end. Full five-second
                # context is right padded by the official extractor, not future audio.
                features_start=time.perf_counter()
                features=extractor(mixed,sampling_rate=16000,return_tensors='pt').input_values
                preprocessing_ms=(time.perf_counter()-features_start)*1000
                torch.cuda.reset_peak_memory_stats()
                start=time.perf_counter()
                with torch.inference_mode():
                    logits=model(input_values=features.to('cuda')).logits
                    scores=torch.sigmoid(logits).detach().cpu().numpy()[0]
                torch.cuda.synchronize()
                inference_ms=(time.perf_counter()-start)*1000
                astscores={label:float(scores[labels.index(label)]) for label in expected if label in labels}
                top=np.argsort(scores)[-5:][::-1]
                identity=f'{category}/{path.name}/{condition}'
                windows=[]
                for i in range(0,len(mixed)-16000+1,8000):
                    audio=mixed[i:i+16000]
                    w=AudioWindow(identity,f'{identity}|{i}',i/16000,(i+16000)/16000,16000,audio,{'source':'ESC-50 evaluation'},0)
                    e=yam.process(AudioSelection(w,0,'new',True))
                    if e.status!='success': raise RuntimeError(e.error)
                    windows.append(e)
                yscores={label:max(float(w.raw_scores[yam.labels.index(label)]) for w in windows) for label in expected if label in yam.labels}
                control_ast,control_yam={},{}
                if condition=='0dB_engine':
                    control=np.asarray(component/gain,np.float32)
                    ctrl_features=extractor(control,sampling_rate=16000,return_tensors='pt').input_values
                    with torch.inference_mode():
                        ctrl_scores=torch.sigmoid(model(input_values=ctrl_features.to('cuda')).logits).cpu().numpy()[0]
                    control_ast={label:float(ctrl_scores[labels.index(label)]) for label in expected if label in labels}
                    ctrl_windows=[]
                    for i in range(0,len(control)-16000+1,8000):
                        w=AudioWindow(identity+'/control',f'{identity}|control|{i}',i/16000,(i+16000)/16000,16000,control[i:i+16000],{'source':'engine background control'},0)
                        e=yam.process(AudioSelection(w,0,'new',True))
                        if e.status!='success': raise RuntimeError(e.error)
                        ctrl_windows.append(e)
                    control_yam={label:max(float(w.raw_scores[yam.labels.index(label)]) for w in ctrl_windows) for label in expected if label in yam.labels}
                rows.append({'source':str(path.relative_to(ROOT)),'category':category,'condition':condition,
                             'ast_scores':astscores,'ast_top5':[(labels[i],float(scores[i])) for i in top],
                             'yamnet_max_window_scores':yscores,'ast_background_scores':control_ast,'yamnet_background_scores':control_yam,'ast_preprocessing_ms':preprocessing_ms,
                             'ast_inference_ms':inference_ms,'ast_gpu_peak_allocated_bytes':torch.cuda.max_memory_allocated(),
                             'yamnet_median_ms':float(np.median([w.latency_ms for w in windows]))})
    summary={}
    for category in EXPECTED:
        summary[category]={}
        for condition in ('clean','0dB_engine'):
            subset=[r for r in rows if r['category']==category and r['condition']==condition]
            summary[category][condition]={modelname:{str(t):sum(max(r[field].values(),default=0)>=t for r in subset) for t in (.1,.2,.3)}
                for modelname,field in (('ast','ast_scores'),('yamnet','yamnet_max_window_scores'))}
    result={'model_sha256':HASH,'cuda_device':torch.cuda.get_device_name(), 'model_load_ms':load_ms,
            'ast_median_preprocessing_ms':float(np.median([r['ast_preprocessing_ms'] for r in rows])),
            'ast_median_inference_ms':float(np.median([r['ast_inference_ms'] for r in rows])),
            'ast_max_gpu_peak_allocated_bytes':max(r['ast_gpu_peak_allocated_bytes'] for r in rows),
            'method':'AST uses each complete clip padded to model length; YAMNet uses maximum over overlapping one-second windows. Short effects are zero padded to one second. Models have different context and opportunity counts. Scream pitch variants share one source; fireworks and knocks are proxies, not actual explosion or structural-failure data.',
            'summary':summary,'samples':rows}
    out=ROOT/'outputs/ast_perception';out.mkdir(parents=True,exist_ok=True)
    (out/'esc50_results.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k!='samples'},indent=2))


if __name__=='__main__': main()
