# Experimental speech cues and acoustic follow-up

`AcousticSpeechPerception` optionally composes the existing YAMNet/AST classifier with `SpeechDetector`. Supply separate causal 16 kHz mono `AudioSelection` windows; five-second windows are used in the demonstration. VAD precedes English transcription. Speech hints can trigger checks, but independent periodic checks run every five seconds; a three-second minimum interval limits load. Missing, stale, repeated, invalid, uncertain, partial and failed inputs remain distinct. Whisper segments outside the input window are rejected. Event annotations are not inference inputs.

The output is a provisional phrase cue, not a confirmed rescue call. Positive and negative phrases and confidence filters in `config/speech_perception.json` were chosen for this staged demonstration, not calibrated on independent rescue recordings. Negation, sarcasm, partial windows, noise, hallucinations and missing speech can defeat these checks. A bare occurrence of “help” is insufficient. Only English phrase rules are supplied; the multilingual model does not establish Hindi or Telugu performance. No speech identity, location or emergency severity is inferred.

## Artifacts and reproduction

The multilingual [Whisper Base CTranslate2 conversion](https://huggingface.co/Systran/faster-whisper-base) uses revision `ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66`, MIT license. Its `model.bin` SHA-256 is `d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9`; the script and runtime also verify the pinned configuration, vocabulary and tokenizer hashes. The [faster-whisper runtime](https://github.com/SYSTRAN/faster-whisper) uses CTranslate2 CPU INT8 and its bundled Silero VAD. No remote model code is executed. `faster-whisper==1.2.1` adds CTranslate2, ONNX Runtime and PyAV; the existing PyTorch and NumPy were retained. The bundled `silero_vad_v6.onnx` SHA-256 is `4cbf549b8326f60f80f2536d9eefeb450a9abe83365a098031c89719f1be17d2`.

```cmd
.conda-env\python.exe -B scripts\prepare_whisper_base.py
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\generate_staged_speech.ps1
.conda-env\python.exe -B scripts\generate_staged_speech_demo.py
.conda-env\python.exe -B scripts\evaluate_speech_perception.py
.conda-env\python.exe -B scripts\benchmark_acoustic_speech.py
```

The first command downloads the pinned model; the speech generator uses locally installed Windows voices. Its output is synthetic, not a real rescue recording. The separate 55-second demonstration contains staged utterances and ESC-50 cough and engine recordings, the latter subject to CC BY-NC 3.0. Evaluation-only annotations remain separate. Outputs are in `outputs/speech_perception/`; the input mission recording is unchanged.

## Observations

On seven isolated Windows TTS examples, all three staged positive phrases produced cues and all four normal, negated or drill controls did not. Three isolated cough clips, three engines and silence produced no distress cues; one cough generated low-confidence “ha” text, rejected as uncertain. In 37 complete five-second original-mission windows VAD reported no speech and there were no distress cues; the last one-second remainder was not evaluated. In the staged mix all three positive events had a cue, with no cues on the four controls. One segment extended beyond its five-second window and was rejected with partial status; another low-confidence cough hallucination was marked uncertain. This tiny staged test does not measure real-world accuracy or false alarm rates.

The original integrated baseline missed both mixed cough events and fire crackling; YAMNet's engine score peaked at 0.148 while the broader Vehicle label frequently dominated. Vehicle evidence must not be relabeled as verified engine recognition. In a one-second-hop comparison, stationary spectral subtraction did not recover the coughs or fire, and reduced YAMNet glass from 0.262 to 0.199 and explosion proxy from 0.414 to 0.109. It is rejected. Three- and five-second AST contexts missed both cough events at 0.10; retaining the existing five-second setting is preferable given the demonstration scream and explosion proxy. Scores are model outputs, not calibrated probabilities.

Earlier threshold tests recovered 3/3 clean fire clips at 0.10 versus 1/3 at 0.15–0.30, but only 1/3 cough clips at all thresholds. Additional controls comprised three short, related ITU background excerpts, three ESC-50 engine clips and one speech clip; none triggered cough or fire/crackle at 0.10. These are too few and dependent to establish false-alarm rates; original mixed fire remained below 0.10. Production thresholds remain unchanged. Reproduce the experimental comparisons with `scripts\evaluate_audio_denoise.py` and `scripts\evaluate_audio_threshold_controls.py`; outputs are under `outputs/audio_enhancements/`.

On this machine, isolated Whisper loading took 997 ms, first inference 867 ms and warm median 727 ms for one 2.90-second staged clip. In a 51-observation synchronous combined run, median time was 72.6 ms overall and 825.0 ms on nine speech attempts; one attempt produced an out-of-range segment error. Process working set was approximately 974 MB after loading all models and 1,375 MB after inference; this is process-wide, not model-only, and includes all libraries. The isolated process grew from 32.8 MB to 223.4 MB after inference. This synchronous load can delay live playback; these timings are not performance guarantees.
