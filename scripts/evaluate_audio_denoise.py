"""Compare causal context and stationary spectral suppression experimentally."""
import json
from pathlib import Path
import sys
import time
import wave

import numpy as np

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.acquisition.audio_sensor import AudioSensor,AudioWindow,AudioSelection
from src.perception.audio_detector import AudioDetector
from src.perception.ast_audio_detector import ASTAudioDetector

LABELS={'cough':('Cough',),'fire':('Fire','Crackle'),'machinery':('Engine','Heavy engine (low frequency)','Medium engine (mid frequency)'),
        'speech':('Speech','Shout'),'scream':('Screaming',),'siren':('Siren','Police car (siren)','Ambulance (siren)'),
        'glass':('Glass','Shatter'),'explosion':('Explosion','Fireworks')}
EVENTS={'coughing':'cough','crackling_fire':'fire','engine':'machinery','siren':'siren','glass_breaking':'glass',
        'engine_background':'machinery','pitched_scream_effect':'scream','fireworks_explosion_like_proxy':'explosion'}
N=512; H=128; WINDOW=np.hanning(N).astype(np.float32)


def spectrum_profile(samples):
    """Noise floor from the first two seconds, available before analysis."""
    frames=np.stack([samples[i:i+N]*WINDOW for i in range(0,len(samples)-N+1,H)])
    return np.median(np.abs(np.fft.rfft(frames,axis=1)),axis=0)


def suppress(samples,noise):
    """Experimental STFT spectral subtraction, using no future input."""
    x=np.pad(samples,(N,N));out=np.zeros(len(x)+N,np.float64);weights=np.zeros_like(out)
    for i in range(0,len(x)-N+1,H):
        spec=np.fft.rfft(x[i:i+N]*WINDOW)
        gain=np.maximum(.15,1-1.0*noise/(np.abs(spec)+1e-8))
        out[i:i+N]+=np.fft.irfft(spec*gain,n=N)*WINDOW
        weights[i:i+N]+=WINDOW**2
    clean=out[N:N+len(samples)]/np.maximum(weights[N:N+len(samples)],1e-8)
    return np.clip(clean,-1,1).astype(np.float32)


def selection(original,samples,identity):
    w=original.window
    new=AudioWindow(identity,identity+'|'+w.window_id,w.start_timestamp,w.end_timestamp,w.sample_rate,samples,w.provenance,w.timeline_offset)
    return AudioSelection(new,original.age_seconds,original.state,original.is_new)


def scores(detector,result):
    if result.status!='success':raise RuntimeError(f'{result.status}: {result.error}')
    return {k:max((result.raw_scores[detector.labels.index(label)] for label in labels if label in detector.labels),default=0.) for k,labels in LABELS.items()}


def main():
    yam=AudioDetector();ast=ASTAudioDetector();records=[]
    for filename in ('fire_scene_01.wav','acoustic_demo.wav'):
        audio=ROOT/'data/audio'/filename
        with wave.open(str(audio),'rb') as f:
            if f.getframerate()!=16000 or f.getnchannels()!=1 or f.getsampwidth()!=2:raise ValueError('Expected 16 kHz mono PCM16')
            noise=np.frombuffer(f.readframes(32000),dtype='<i2').astype(np.float32)/32768
            duration=f.getnframes()/16000
        profile=spectrum_profile(noise); rows=[]
        with AudioSensor(audio,'yam',window_duration=1,hop_duration=1) as y, AudioSensor(audio,'ast3',window_duration=3,hop_duration=1) as a3, AudioSensor(audio,'ast5',window_duration=5,hop_duration=1) as a5:
            for tick in range(2,int(duration)+1):
                row={'time':tick,'scores':{}}
                for model,sensor,tag in ((yam,y,'yam_1'),(ast,a3,'ast_3'),(ast,a5,'ast_5')):
                    selected=sensor.read_at(tick)
                    if selected.window is None:continue
                    for kind in ('raw','filtered'):
                        data=selected.window.samples if kind=='raw' else suppress(selected.window.samples,profile)
                        r=model.process(selection(selected,data,filename+'/'+tag+'/'+kind))
                        row['scores'][tag+'_'+kind]=scores(model,r)
                rows.append(row)
                if tick%30==0:print(filename,tick,flush=True)
        records.append({'file':filename,'rows':rows})
    # Read event annotations only after all inference is complete.
    for item,filename in zip(records,('fire_scene_01_events.json','acoustic_demo_events.json')):
        truth=json.loads((ROOT/'data/audio'/filename).read_text(encoding='utf-8'))['events'];summaries=[]
        for e in truth:
            category=EVENTS.get(e['label'])
            if not category:continue
            vals={}
            for tag,duration in (('yam_1_raw',1),('yam_1_filtered',1),('ast_3_raw',3),('ast_3_filtered',3),('ast_5_raw',5),('ast_5_filtered',5)):
                overlaps=[r['scores'][tag][category] for r in item['rows'] if tag in r['scores'] and r['time']>e['start_seconds'] and r['time']-duration<e['end_seconds']]
                vals[tag]={'max':max(overlaps,default=None),'count_ge_0.1':sum(x>=.1 for x in overlaps),'count_ge_0.2':sum(x>=.2 for x in overlaps),'windows':len(overlaps)}
            summaries.append({'event':e['label'],'category':category,'start':e['start_seconds'],'end':e['end_seconds'],'variants':vals})
        item['events']=summaries
    dest=ROOT/'outputs/audio_enhancements';dest.mkdir(parents=True,exist_ok=True)
    (dest/'denoise_results.json').write_text(json.dumps({'notes':'Experimental stationary spectral subtraction; noise profile from first 2 seconds, one-second decision hop; annotations read after inference.', 'recordings':records},indent=2),encoding='utf-8')
    print('Wrote',dest/'denoise_results.json')
if __name__=='__main__':main()
